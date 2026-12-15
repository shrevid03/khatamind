"""UPI payment links and payment confirmation, with two clearly separate paths.

SIMULATED (default, labelled everywhere): the pay page shows a UPI deep link + QR and a "Simulate payment (no money
moves)" button. The button produces a webhook in **Razorpay's `payment_link.paid` format** signed with
PAYMENT_WEBHOOK_SECRET and marked `"simulated": true`. It goes to /webhooks/payment, never to the Razorpay endpoint.
Ledger source and payments.provider are `simulated`.

RAZORPAY TEST MODE (only when rzp_test_ keys are set; live keys are refused): links are created with
POST https://api.razorpay.com/v1/payment_links/ (amount in paise, unique reference_id = our ref, Basic auth), and the
customer pays on Razorpay's hosted page. Razorpay calls /webhooks/razorpay; the X-Razorpay-Signature header is the
HMAC-SHA256 hex digest of the raw body with RAZORPAY_WEBHOOK_SECRET; duplicates are dropped by x-razorpay-event-id.
Ledger source is `razorpay_test`. Docs: razorpay.com/docs/api/payments/payment-links/create-standard,
razorpay.com/docs/webhooks/payment-links, razorpay.com/docs/webhooks/validate-test.

A screenshot never confirms a payment: only a verified webhook does.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from urllib.parse import quote, urlencode

import httpx

from .config import Settings
from .db import DB

log = logging.getLogger("khatamind.payments")

SIGNATURE_HEADER = "X-KhataMind-Signature"          # simulated webhooks
RAZORPAY_SIGNATURE_HEADER = "X-Razorpay-Signature"  # real Razorpay webhooks
RAZORPAY_EVENT_HEADER = "x-razorpay-event-id"
RAZORPAY_API = "https://api.razorpay.com"


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(body: bytes, signature: str | None, secret: str) -> bool:
    return bool(signature) and bool(secret) and hmac.compare_digest(sign(body, secret), signature)


def upi_uri(vpa: str, payee: str, amount: float, ref: str, note: str) -> str:
    return "upi://pay?" + urlencode({"pa": vpa, "pn": payee, "am": f"{amount:.2f}", "cu": "INR",
                                     "tr": ref, "tn": note}, quote_via=quote)


def parse_payment_link_paid(body: bytes) -> dict | None:
    """Extract {ref, amount, txn, event} from a Razorpay `payment_link.paid` webhook body (real or simulated)."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("event") != "payment_link.paid":
        return {"event": data.get("event"), "ref": "", "amount": 0.0, "txn": "", "simulated": bool(data.get("simulated"))}
    pl = (((data.get("payload") or {}).get("payment_link") or {}).get("entity") or {})
    pay = (((data.get("payload") or {}).get("payment") or {}).get("entity") or {})
    rrn = ((pay.get("acquirer_data") or {}).get("rrn")) or ""
    paise = pay.get("amount", pl.get("amount_paid", 0)) or 0
    return {"event": "payment_link.paid", "ref": pl.get("reference_id", ""), "amount": round(paise / 100, 2),
            "txn": rrn or pay.get("id", ""), "payment_id": pay.get("id", ""), "method": pay.get("method", ""),
            "simulated": bool(data.get("simulated"))}


class Payments:
    def __init__(self, s: Settings, db: DB, transport: httpx.BaseTransport | None = None):
        self.s, self.db = s, db
        self.mode = self._mode()
        self._http = None
        if self.mode == "razorpay_test":
            self._http = httpx.Client(base_url=RAZORPAY_API, auth=(s.razorpay_key_id, s.razorpay_key_secret),
                                      timeout=10, transport=transport)

    def _mode(self) -> str:
        key = self.s.razorpay_key_id or ""
        if key.startswith("rzp_live_"):
            log.error("Razorpay LIVE keys refused: KhataMind only uses Razorpay test mode. Falling back to simulated.")
            return "simulated"
        if key.startswith("rzp_test_") and self.s.razorpay_key_secret:
            return "razorpay_test"
        return "simulated"

    def describe(self) -> dict:
        return {"mode": self.mode,
                "label": "Razorpay TEST MODE (real API, test money)" if self.mode == "razorpay_test"
                else "SIMULATED payments (Razorpay-format webhook, no money moves)",
                "razorpay_webhook_ready": bool(self.mode == "razorpay_test" and self.s.razorpay_webhook_secret)}

    def create_link(self, phone: str, amount: float, order_id: int | None = None, note: str = "") -> dict:
        ref = "KM" + secrets.token_hex(4).upper()
        uri = upi_uri(self.s.shop_upi_vpa, self.s.shop_name, amount, ref, note or f"KhataMind {ref}")
        page = f"{self.s.public_base_url}/pay/{ref}"
        provider, link_id, short_url = "simulated", None, None
        if self.mode == "razorpay_test" and round(amount * 100) >= 100:      # Razorpay minimum is ₹1
            try:
                link_id, short_url = self._razorpay_link(phone, amount, ref, note)
                provider, page = "razorpay_test", short_url
            except Exception as e:   # never lose the order because the gateway is down: fall back, but say so
                log.warning("Razorpay link failed (%s); using simulated link for %s", e, ref)
                self.db.log(phone, "payments", "razorpay:error", str(e)[:300])
        self.db.x("INSERT INTO payments(ref, phone, order_id, amount, status, link, created_at, provider, "
                  "provider_link_id, short_url) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (ref, phone, order_id, round(amount, 2), "pending", uri, time.time(), provider, link_id, short_url))
        return {"ref": ref, "upi": uri, "page": page, "amount": amount, "provider": provider}

    def _razorpay_link(self, phone: str, amount: float, ref: str, note: str) -> tuple[str, str]:
        body = {"amount": int(round(amount * 100)), "currency": "INR", "accept_partial": False,
                "reference_id": ref, "description": (note or f"{self.s.shop_name} order {ref}")[:2048],
                "customer": {"contact": phone},
                "notify": {"sms": False, "email": False},       # KhataMind sends the link on WhatsApp itself
                "reminder_enable": False,                       # no gateway-side payment reminders
                "notes": {"khatamind_ref": ref},
                "callback_url": f"{self.s.public_base_url}/pay/{ref}", "callback_method": "get"}
        r = self._http.post("/v1/payment_links/", json=body)
        r.raise_for_status()
        j = r.json()
        self.db.log(phone, "payments", "razorpay:link", f"{j.get('id')} {ref} ₹{amount:.2f} (test mode)")
        return j["id"], j["short_url"]

    def first_time_event(self, event_id: str | None, provider: str) -> bool:
        """Razorpay may deliver the same event more than once; process each x-razorpay-event-id once."""
        if not event_id:
            return True
        with self.db.lock:
            if self.db.one("SELECT 1 x FROM webhook_events WHERE id=?", (event_id,)):
                return False
            self.db.x("INSERT INTO webhook_events(id, provider, ts) VALUES (?,?,?)", (event_id, provider, time.time()))
            return True

    def sandbox_webhook_body(self, ref: str, txn: str | None = None, amount: float | None = None) -> tuple[bytes, str]:
        """A SIMULATED `payment_link.paid` webhook in Razorpay's shape, marked simulated, signed with the local secret."""
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,)) or {}
        amt = amount if amount is not None else link.get("amount", 0)
        paise = int(round(amt * 100))
        rrn = txn or "SIM" + secrets.token_hex(5).upper()
        body = json.dumps({
            "entity": "event", "event": "payment_link.paid", "simulated": True,
            "contains": ["payment_link", "payment"], "created_at": int(time.time()),
            "payload": {
                "payment_link": {"entity": {"id": "plink_SIMULATED", "reference_id": ref, "amount": paise,
                                            "amount_paid": paise, "currency": "INR", "status": "paid"}},
                "payment": {"entity": {"id": "pay_SIM" + secrets.token_hex(5), "amount": paise, "currency": "INR",
                                       "status": "captured", "method": "upi", "acquirer_data": {"rrn": rrn}}}},
        }).encode()
        return body, sign(body, self.s.payment_webhook_secret)
