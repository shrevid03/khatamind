"""Guardian: deterministic safety checks in front of every consequential action.

The LLM never writes to the ledger directly. Every order, ledger write, payment and
outbound business-initiated message passes one of these checks, and the decision
(with reasons) is stored for the audit log and the evaluation dashboard.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from .config import Settings
from .db import DB

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class Decision:
    action: str = "allow"            # allow | escalate | block | defer
    reasons: list[str] = field(default_factory=list)
    ref: int | None = None           # e.g. duplicate order id

    def add(self, action: str, reason: str, ref: int | None = None) -> None:
        rank = {"allow": 0, "defer": 1, "escalate": 2, "block": 3}
        if rank[action] > rank[self.action]:
            self.action = action
            self.ref = ref if ref is not None else self.ref
        self.reasons.append(reason)

    def json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


def order_fingerprint(phone: str, items: list[dict]) -> str:
    key = phone + "|" + ",".join(f"{i['sku']}x{i['qty']}" for i in sorted(items, key=lambda i: i["sku"]))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class Guardian:
    def __init__(self, s: Settings, db: DB):
        self.s, self.db = s, db

    def _record(self, kind: str, d: Decision) -> Decision:
        self.db.incr(f"guardian.{kind}.{d.action}")
        return d

    # ---------------------------------------------------------------- orders
    def check_order(self, phone: str, items: list[dict], total: float, pay_mode: str,
                    preapproved_by: int | None = None) -> Decision:
        """preapproved_by: escalation id where the owner already approved this exact order (after modifying it).
        That approval replaces the owner-review checks (credit limit, first-time credit, big order, large qty),
        but never the hard blocks (duplicates) and never the stock check at commit time."""
        d = Decision()
        fp = order_fingerprint(phone, items)
        since = time.time() - self.s.duplicate_window_min * 60
        dup = self.db.one("SELECT id FROM orders WHERE fingerprint=? AND created_at>=? AND status NOT IN "
                          "('cancelled','rejected','draft') ORDER BY id DESC", (fp, since))
        if dup:
            d.add("block", f"duplicate of order #{dup['id']} within {int(self.s.duplicate_window_min)} min", dup["id"])
        if any(i["qty"] > 20 for i in items):
            d.add("escalate", "unusually large quantity")
        if pay_mode == "khata":
            cust = self.db.customer(phone) or {}
            limit = cust.get("credit_limit") or self.s.default_credit_limit
            bal = self.db.balance(phone)
            if bal + total > limit:
                d.add("escalate", f"credit limit: balance ₹{bal:.0f} + ₹{total:.0f} > limit ₹{limit:.0f}")
            history = self.db.one("SELECT COUNT(*) n FROM ledger WHERE phone=? AND status='confirmed'", (phone,))
            if not history or history["n"] == 0:
                d.add("escalate", "first-time customer asking for credit")
            open_dispute = self.db.one("SELECT id FROM escalations WHERE phone=? AND kind='dispute' AND status='open'", (phone,))
            if open_dispute:
                d.add("escalate", f"open dispute #{open_dispute['id']}")
        if total > self.s.big_order_amount:
            d.add("escalate", f"order above ₹{self.s.big_order_amount:.0f}")
        if preapproved_by is not None and d.action == "escalate":
            waived = [r for r in d.reasons]
            d = Decision(reasons=[f"owner already approved this exact order (#{preapproved_by}); "
                                  f"review checks waived: {'; '.join(waived)}"])
        if not d.reasons:
            d.reasons.append("all checks passed")
        return self._record("order", d)

    # ---------------------------------------------------------------- ledger rows from khata photos
    def check_ledger_row(self, confidence: float, amount: float, matched_customer: bool) -> Decision:
        d = Decision()
        if confidence < self.s.min_ocr_confidence:
            d.add("escalate", f"low OCR confidence {confidence:.2f}")
        if amount > 10000:
            d.add("escalate", "amount above ₹10,000")
        if amount <= 0:
            d.add("block", "non-positive amount")
        if not matched_customer:
            d.reasons.append("new customer created from khata")
        if not d.reasons:
            d.reasons.append("ok")
        return self._record("ledger", d)

    # ---------------------------------------------------------------- payments
    def check_payment(self, ref: str, amount: float, txn: str, signature_ok: bool) -> Decision:
        d = Decision()
        if not signature_ok:
            d.add("block", "invalid webhook signature")
            return self._record("payment", d)
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,))
        if not link:
            d.add("block", "unknown payment reference")
        elif link["status"] == "paid":
            d.add("block", "already processed (idempotent replay)")
        elif abs(link["amount"] - amount) > 0.5:
            d.add("escalate", f"amount mismatch: expected ₹{link['amount']:.0f}, got ₹{amount:.0f}")
        if self.db.one("SELECT ref FROM payments WHERE provider_txn=?", (txn,)):
            d.add("block", "transaction id already used")
        if not d.reasons:
            d.reasons.append("verified")
        return self._record("payment", d)

    # ---------------------------------------------------------------- outbound messages
    def check_outbound(self, phone: str, kind: str, now: datetime | None = None) -> Decision:
        """Consent, quiet hours and anti-spam rules for business-initiated WhatsApp messages."""
        d = Decision()
        cust = self.db.customer(phone) or {}
        if kind in {"reorder_nudge", "festival"} and not cust.get("reminder_consent"):
            d.add("block", "no reminder consent")
        if kind in {"reorder_nudge", "festival"} and self.db.one(
                "SELECT 1 x FROM escalations WHERE phone=? AND kind='dispute' AND status='open'", (phone,)):
            d.add("block", "open dispute: no marketing until resolved")
        # pay_reminder is only ever scheduled for a UPI link the customer asked for:
        # KhataMind never sends unsolicited debt-collection messages.
        now = now or datetime.now(IST)
        if kind != "owner_alert" and (now.hour >= 21 or now.hour < 8) and self.s.time_scale <= 1:
            d.add("defer", "quiet hours (9 PM - 8 AM IST)")
        recent = self.db.one("SELECT COUNT(*) n FROM timeline WHERE phone=? AND actor='khatamind' AND step IN "
                             "('outbound:reorder_nudge','outbound:festival','outbound:pay_reminder') AND ts>=?", (phone, time.time() - self.s.secs(hours=24)))
        if kind in {"reorder_nudge", "festival"} and recent and recent["n"] >= 2:
            d.add("block", "frequency cap: 2 proactive messages / 24h")
        if not d.reasons:
            d.reasons.append("ok")
        return self._record(f"outbound.{kind}", d)
