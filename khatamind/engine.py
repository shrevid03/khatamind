"""KhataMind workflow engine: every automated step lives here.

    SAVE      -> Kipps Contact upserted with tags + custom fields (balance, stage, segment, ...)
    ACTION    -> AI understands the WhatsApp message; Guardian validates; ledger/order/payment updated
    FOLLOW-UP -> scheduled jobs: payment reminder, reorder nudge, escalation SLA, daily digest,
                 missed-call voice fallback
    ESCALATE  -> owner gets a structured summary on WhatsApp and approves/rejects by replying
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

from .brain import Brain, KhataPage
from .config import Settings
from .db import DB
from .guardian import IST, Guardian, order_fingerprint
from .intelligence import all_profiles, digest, profile, recommend, sales_today, usual_order
from .kipps import KippsClient, normalize_phone
from .lang import detect_language, rupees, t
from .payments import Payments, verify

log = logging.getLogger("khatamind.engine")

PENDING_TTL_S = 2 * 3600


class KhataMind:
    def __init__(self, s: Settings, db: DB, kipps: KippsClient, brain: Brain):
        self.s, self.db, self.kipps, self.brain = s, db, kipps, brain
        self.guardian = Guardian(s, db)
        self.payments = Payments(s, db)

    # ================================================================== helpers
    def _say(self, phone: str, text: str, kind: str = "reply") -> str:
        """Deliver a message to a customer/owner through the Kipps WhatsApp agent."""
        try:
            self.kipps.notify(phone, kind, text)
        except Exception as e:  # delivery failure must not lose the ledger write
            log.warning("WhatsApp delivery failed for %s: %s", phone, e)
            self.db.incr("delivery.failed")
        self.db.log(phone, "khatamind", f"outbound:{kind}", text)
        return text

    def _owner(self, text: str, kind: str = "owner_alert") -> None:
        self._say(self.s.owner_whatsapp, text, kind)

    def _name(self, phone: str) -> str:
        c = self.db.customer(phone) or {}
        return (c.get("name") or "").split(" ")[0] or "ji"

    def _lang(self, phone: str) -> str:
        return (self.db.customer(phone) or {}).get("language") or "hinglish"

    def _product_label(self, sku: str, lang: str) -> str:
        p = self.db.product(sku)
        if not p:
            return sku
        return p["name_hi"] if lang in {"hi", "mr"} else p["name"]

    # ================================================================== SAVE: Kipps contact
    def sync_contact(self, phone: str, *, tags: list[str] | None = None, stage: str | None = None,
                     summary: str | None = None, source: str = "WHATSAPP") -> None:
        c = self.db.customer(phone)
        if not c or not phone.startswith("+"):
            return
        p = profile(self.db, phone)
        next_due = None
        if p.next_due_in_days is not None:
            next_due = (datetime.now(IST) + timedelta(days=p.next_due_in_days)).date().isoformat()
        fields = {
            "udhaar_balance": p.balance,
            "credit_limit": c.get("credit_limit") or self.s.default_credit_limit,
            "language": c.get("language") or "hinglish",
            "reminder_consent": bool(c.get("reminder_consent")),
            "favourite_items": ", ".join(self._product_label(s, "en") for s in p.favourites),
            "reorder_cycle_days": round(p.cycle_days, 1) if p.cycle_days else None,
            "next_reorder_date": next_due,
            "lifetime_value": p.ltv,
            "customer_segment": p.segment,
        }
        if stage:
            fields["khata_stage"] = stage
            self.db.upsert_customer(phone, stage=stage)
        if summary:
            fields["last_ai_summary"] = summary[:250]
        fields = {k: v for k, v in fields.items() if v is not None}
        auto_tags = ["khatamind"]
        if p.balance > 0:
            auto_tags.append("udhaar")
        auto_tags.append("consent-yes" if c.get("reminder_consent") else "consent-no")
        if p.segment in {"at_risk", "dormant"}:
            auto_tags.append("at-risk")
        try:
            contact = self.kipps.upsert_contact(phone, tags=sorted(set(auto_tags + (tags or []))),
                                                custom_fields=fields, source=source, first_name=c.get("name"))
            if contact.get("id") and contact["id"] != c.get("contact_id"):
                self.db.upsert_customer(phone, contact_id=contact["id"])
            self.db.log(phone, "kipps", "save:contact", json.dumps({"stage": stage, "tags": tags or [], **fields},
                                                                    ensure_ascii=False, default=str))
            self.db.incr("kipps.contact_sync")
        except Exception as e:
            log.warning("Kipps contact sync failed for %s: %s", phone, e)
            self.db.incr("kipps.contact_sync_failed")

    def ensure_customer(self, phone: str, text: str = "", name: str | None = None, source: str = "whatsapp") -> dict:
        c = self.db.customer(phone)
        if c:
            self.db.upsert_customer(phone, last_seen_at=time.time())
            return c
        lang = detect_language(text) if text else "hinglish"
        c = self.db.upsert_customer(phone, name=name or "Customer", language=lang, stage="new",
                                    credit_limit=self.s.default_credit_limit, source=source)
        self.db.log(phone, "khatamind", "new_customer", f"source={source} lang={lang}")
        self.db.incr("customers.new")
        self.sync_contact(phone, stage="new", source="PHONE_CALL" if source == "missed_call" else "WHATSAPP")
        return c

    # ================================================================== missed call
    def missed_call(self, raw_phone: str, call_id: str | None = None) -> dict:
        phone = normalize_phone(raw_phone)
        existed = self.db.customer(phone) is not None
        if call_id:
            try:
                self.kipps.contact_from_call(phone, call_id)
            except Exception as e:
                log.info("from-call failed (%s); continuing with upsert", e)
        self.ensure_customer(phone, source="missed_call")
        self.sync_contact(phone, tags=["missed-call"], stage="active" if existed else "new", source="PHONE_CALL")
        self.db.log(phone, "customer", "missed_call", call_id or "")
        lang = self._lang(phone)
        offers = ", ".join(f"{self._product_label(p['sku'], lang)} {rupees(p['price'])}"
                           for p in sorted(self.db.products(), key=lambda p: -p["stock"])[:3])
        self._say(phone, t("welcome_missed_call", lang, shop=self.s.shop_name, offers=offers), "welcome")
        self.db.schedule(phone, "missed_call_followup", self.s.secs(hours=self.s.voice_after_h),
                         {"since": time.time()})
        self.db.incr("missed_calls")
        return {"phone": phone, "returning_customer": existed}

    # ================================================================== customer messages
    def pending_order(self, phone: str) -> dict | None:
        o = self.db.one("SELECT * FROM orders WHERE phone=? AND status='draft' AND created_at>=? ORDER BY id DESC",
                        (phone, time.time() - PENDING_TTL_S))
        if o:
            o["items"] = json.loads(o["items"])
        return o

    def handle_customer_message(self, raw_phone: str, text: str = "", *, media_type: str | None = None,
                                name: str | None = None, deliver: bool = True) -> dict:
        phone = normalize_phone(raw_phone)
        if phone == normalize_phone(self.s.owner_whatsapp):
            return self.handle_owner_message(text, deliver=deliver)
        self.ensure_customer(phone, text, name)
        self.db.log(phone, "customer", "inbound", text or f"<{media_type}>")
        self.db.incr("messages.inbound")

        if media_type and media_type.startswith("image/"):
            return self._finish(phone, t("screenshot", self._lang(phone)), "screenshot", "rules", deliver)

        pend = self.pending_order(phone)
        u = self.brain.understand(text, self.db.products(), {"pending_order": pend, "language": self._lang(phone)})
        if u.language and u.language != self._lang(phone):
            self.db.upsert_customer(phone, language=u.language)
        lang = self._lang(phone)
        self.db.log(phone, "ai", f"understand:{u.intent}", u.model_dump_json())
        handler = getattr(self, f"_on_{u.intent}", self._on_unknown)
        reply = handler(phone, lang, u, pend)
        self.db.incr(f"intent.{u.intent}")
        return self._finish(phone, reply, u.intent, u.engine, deliver)

    def _finish(self, phone, reply, intent, engine, deliver) -> dict:
        if deliver:
            self._say(phone, reply)
        else:
            self.db.log(phone, "khatamind", "outbound:reply", reply)
        return {"phone": phone, "intent": intent, "engine": engine, "reply": reply,
                "balance": self.db.balance(phone)}

    # --- intents -------------------------------------------------------------------
    def _on_balance(self, phone, lang, u, pend):
        bal = self.db.balance(phone)
        if bal <= 0:
            return t("balance_zero", lang, name=self._name(phone))
        last = self.db.statement(phone, 1)
        when = datetime.fromtimestamp(last[0]["ts"], IST).strftime("%d %b") if last else "-"
        lastdesc = f"{when} {rupees(abs(last[0]['amount']))}" if last else "-"
        self.db.incr("tasks.completed")
        return t("balance", lang, name=self._name(phone), amount=rupees(bal), last=lastdesc)

    def _on_statement(self, phone, lang, u, pend):
        rows = self.db.statement(phone, 6)
        lines = [t("statement_header", lang, n=len(rows))]
        for r in rows:
            d = datetime.fromtimestamp(r["ts"], IST).strftime("%d %b")
            what = ", ".join(f"{self._product_label(i['sku'], lang)}×{i['qty']:g}" for i in r["items"]) or r["kind"]
            sign = "+" if r["amount"] > 0 else "−" if r["amount"] < 0 else "•"
            flag = " ⚠️" if r["status"] != "confirmed" else ""
            lines.append(f"{d}  {sign}{rupees(abs(r['amount']))}  {what}{flag}")
        lines.append(t("statement_footer", lang, amount=rupees(self.db.balance(phone))))
        self.db.incr("tasks.completed")
        return "\n".join(lines)

    def _price(self, items: list[dict], lang: str) -> tuple[list[dict], list[str], float]:
        ok, missing = [], []
        for it in items:
            p = self.db.product(it["sku"])
            if not p:
                continue
            if p["stock"] < it["qty"]:
                missing.append(it["sku"])
                continue
            ok.append({"sku": p["sku"], "qty": it["qty"], "price": p["price"]})
        total = round(sum(i["qty"] * i["price"] for i in ok), 2)
        return ok, missing, total

    def _alternative(self, sku: str, exclude: set[str]) -> str | None:
        p = self.db.product(sku)
        alts = [a for a in self.db.products() if a["category"] == p["category"] and a["sku"] != sku
                and a["sku"] not in exclude and a["stock"] > 0]
        alts.sort(key=lambda a: abs(a["price"] - p["price"]))
        return alts[0]["sku"] if alts else None

    def _draft_order(self, phone: str, lang: str, items: list[dict], prefix: str = "") -> str:
        self.db.x("UPDATE orders SET status='cancelled' WHERE phone=? AND status='draft'", (phone,))
        ok, missing, total = self._price(items, lang)
        parts = [prefix] if prefix else []
        if missing:
            parts.append(t("out_of_stock", lang, items=", ".join(self._product_label(s, lang) for s in missing)))
            alt = self._alternative(missing[0], {i["sku"] for i in items})
            if alt:
                parts.append(t("suggest_alt", lang, alt=self._product_label(alt, lang)))
        if not ok:
            return "\n".join(parts) or t("not_understood", lang)
        oid = self.db.x("INSERT INTO orders(phone, items, total, pay_mode, status, fingerprint, created_at) "
                        "VALUES (?,?,?,?,?,?,?)", (phone, json.dumps(ok), total, None, "draft",
                                                   order_fingerprint(phone, ok), time.time()))
        lines = "\n".join(f"• {self._product_label(i['sku'], lang)} × {i['qty']:g} = {rupees(i['qty'] * i['price'])}" for i in ok)
        parts.append(t("order_summary", lang, lines=lines, total=rupees(total)))
        recs = recommend(self.db, phone, {i["sku"] for i in ok})
        if recs:
            parts.append(t("recommend", lang, items=", ".join(self._product_label(s, lang) for s in recs)))
            self.db.incr("recommendations.shown")
        self.db.log(phone, "khatamind", "order:draft", f"#{oid} {rupees(total)} recs={recs}")
        return "\n".join(parts)

    def _on_order(self, phone, lang, u, pend):
        items = [{"sku": i.sku, "qty": i.qty} for i in u.items]
        if pend:  # "aur 2 maggi" while a draft exists -> merge
            merged = {i["sku"]: i["qty"] for i in pend["items"]}
            for i in items:
                merged[i["sku"]] = merged.get(i["sku"], 0) + i["qty"]
            if pend and any(i["sku"] in recommend(self.db, phone, {x["sku"] for x in pend["items"]}) for i in items):
                self.db.incr("recommendations.accepted")
            items = [{"sku": s, "qty": q} for s, q in merged.items()]
        return self._draft_order(phone, lang, items)

    def _on_confirm_khata(self, phone, lang, u, pend):
        if not pend:
            return self._on_balance(phone, lang, u, pend)
        return self._finalize(phone, lang, pend, "khata")

    def _on_pay_upi(self, phone, lang, u, pend):
        if pend:
            return self._finalize(phone, lang, pend, "upi")
        bal = self.db.balance(phone)
        if bal <= 0:
            return t("balance_zero", lang, name=self._name(phone))
        link = self.payments.create_link(phone, bal, note="Khata settlement")
        self.db.schedule(phone, "pay_reminder", self.s.secs(hours=self.s.pay_reminder_after_h), {"ref": link["ref"]})
        self.sync_contact(phone, stage="awaiting_payment")
        self.db.incr("tasks.completed")
        return t("pay_link", lang, amount=rupees(bal), link=link["page"])

    def _on_yes(self, phone, lang, u, pend):
        if pend:
            return self._finalize(phone, lang, pend, "khata")
        nudged = self.db.one("SELECT ts FROM timeline WHERE phone=? AND step='outbound:reorder_nudge' AND ts>=? "
                             "ORDER BY id DESC", (phone, time.time() - self.s.secs(days=2)))
        if nudged:
            self.db.incr("reorder.nudge_converted")
            return self._draft_order(phone, lang, usual_order(self.db, phone))
        return t("not_understood", lang)

    def _on_cancel(self, phone, lang, u, pend):
        if not pend:
            return t("nothing_pending", lang)
        self.db.x("UPDATE orders SET status='cancelled' WHERE id=?", (pend["id"],))
        return t("cancelled", lang)

    _on_no = _on_cancel

    def _on_dispute(self, phone, lang, u, pend):
        last = None
        amt = re.search(r"(\d{2,6})", (u.dispute_reason or "").translate(str.maketrans("०१२३४५६७८९", "0123456789")))
        if amt:  # "405 wala saaman maine nahi liya" -> the entry with that amount
            last = self.db.one("SELECT * FROM ledger WHERE phone=? AND kind IN ('credit_sale','opening') AND status='confirmed' "
                               "AND ABS(amount-?)<1 ORDER BY ts DESC", (phone, float(amt.group(1))))
        last = last or self.db.one("SELECT * FROM ledger WHERE phone=? AND kind IN ('credit_sale','opening') "
                                   "AND status='confirmed' ORDER BY ts DESC", (phone,))
        summary = {"customer": (self.db.customer(phone) or {}).get("name"), "phone": phone,
                   "message": u.dispute_reason or "", "entry_id": last["id"] if last else None,
                   "entry_amount": last["amount"] if last else None, "balance": self.db.balance(phone)}
        eid = self._escalate(phone, "dispute",
                             f"Dispute from {summary['customer']}: \"{summary['message']}\". Latest entry "
                             f"{rupees(summary['entry_amount'] or 0)}. Balance {rupees(summary['balance'])}. "
                             f"approve {{id}} = remove that entry, reject {{id}} = keep it.", summary)
        self.sync_contact(phone, tags=["dispute", "needs-owner"], stage="dispute", summary=u.dispute_reason)
        return t("dispute_ack", lang, id=eid)

    def _on_human(self, phone, lang, u, pend):
        c = self.db.customer(phone) or {}
        p = profile(self.db, phone)
        recent = [r["detail"] for r in self.db.q("SELECT detail FROM timeline WHERE phone=? AND step='inbound' "
                                                   "ORDER BY id DESC LIMIT 3", (phone,))]
        self._escalate(phone, "human", f"{c.get('name')} wants to talk. Balance {rupees(p.balance)}, segment "
                                      f"{p.segment}. Last messages: {' | '.join(reversed(recent))}",
                       {"phone": phone})
        self.sync_contact(phone, tags=["needs-owner"])
        return t("human", lang)

    def _on_consent_on(self, phone, lang, u, pend):
        self.db.upsert_customer(phone, reminder_consent=1)
        self.sync_contact(phone, tags=["consent-yes"])
        self.db.log(phone, "customer", "consent", "reminders=on")
        return t("consent_on", lang)

    def _on_consent_off(self, phone, lang, u, pend):
        self.db.upsert_customer(phone, reminder_consent=0)
        self.db.cancel_jobs(phone, ("reorder_nudge",))
        self.sync_contact(phone, tags=["consent-no"])
        self.db.log(phone, "customer", "consent", "reminders=off")
        return t("consent_off", lang)

    def _on_greeting(self, phone, lang, u, pend):
        return t("not_understood", lang)

    def _on_unknown(self, phone, lang, u, pend):
        self.db.incr("intent.fallback")
        return t("not_understood", lang)

    # --- order completion ----------------------------------------------------------------
    def _finalize(self, phone: str, lang: str, order: dict, mode: str) -> str:
        d = self.guardian.check_order(phone, order["items"], order["total"], mode)
        self.db.x("UPDATE orders SET pay_mode=?, guardian=? WHERE id=?", (mode, d.json(), order["id"]))
        self.db.log(phone, "guardian", f"order:{d.action}", "; ".join(d.reasons))
        if d.action == "block":
            self.db.x("UPDATE orders SET status='rejected' WHERE id=?", (order["id"],))
            return t("guardian_block", lang, id=d.ref)
        if d.action == "escalate":
            self.db.x("UPDATE orders SET status='pending_approval' WHERE id=?", (order["id"],))
            c = self.db.customer(phone) or {}
            items = ", ".join(f"{self._product_label(i['sku'], 'en')}×{i['qty']:g}" for i in order["items"])
            self._escalate(phone, "order_approval",
                           f"Order #{order['id']} from {c.get('name')} ({phone}): {items} = {rupees(order['total'])} "
                           f"on {mode}. Why: {'; '.join(d.reasons)}. Balance {rupees(self.db.balance(phone))}. "
                           f"Reply approve {{id}} / reject {{id}}.", {"order_id": order["id"], "mode": mode})
            return t("guardian_hold", lang, reason=d.reasons[0])
        return self._commit_order(phone, lang, order, mode)

    def _commit_order(self, phone: str, lang: str, order: dict, mode: str) -> str:
        for i in order["items"]:
            self.db.x("UPDATE products SET stock=stock-? WHERE sku=?", (i["qty"], i["sku"]))
        low = [p for p in self.db.products() if p["sku"] in {i["sku"] for i in order["items"]} and p["stock"] <= 3]
        if low:
            self._owner("📦 Stock kam: " + ", ".join(f"{p['name']} ({p['stock']:g} left)" for p in low))
        self.db.incr("orders.completed")
        self.db.incr("tasks.completed")
        self.db.incr("revenue.orders", order["total"])
        if mode == "khata":
            self.db.add_entry(phone, "credit_sale", order["total"], items=order["items"], ref=f"ORD{order['id']}")
            self.db.x("UPDATE orders SET status='confirmed' WHERE id=?", (order["id"],))
            self.sync_contact(phone, stage="order_placed", summary=f"Order #{order['id']} {rupees(order['total'])} on khata")
            self._schedule_reorder(phone)
            return t("order_confirmed_khata", lang, id=order["id"], total=rupees(order["total"]),
                     balance=rupees(self.db.balance(phone)))
        link = self.payments.create_link(phone, order["total"], order["id"], note=f"Order {order['id']}")
        self.db.x("UPDATE orders SET status='awaiting_payment' WHERE id=?", (order["id"],))
        self.db.schedule(phone, "pay_reminder", self.s.secs(hours=self.s.pay_reminder_after_h), {"ref": link["ref"]})
        self.sync_contact(phone, stage="awaiting_payment", summary=f"Order #{order['id']} awaiting UPI {rupees(order['total'])}")
        self._schedule_reorder(phone)
        return t("pay_link", lang, amount=rupees(order["total"]), link=link["page"])

    def _schedule_reorder(self, phone: str) -> None:
        p = profile(self.db, phone)
        if p.cycle_days:
            self.db.cancel_jobs(phone, ("reorder_nudge",))
            self.db.schedule(phone, "reorder_nudge", self.s.secs(days=max(p.cycle_days - 0.5, 0.5)))

    # ================================================================== escalation (handoff)
    def _escalate(self, phone: str, kind: str, summary: str, payload: dict) -> int:
        eid = self.db.x("INSERT INTO escalations(phone, kind, summary, payload, created_at) VALUES (?,?,?,?,?)",
                        (phone, kind, summary, json.dumps(payload, default=str), time.time()))
        summary = summary.replace("{id}", str(eid))
        self.db.x("UPDATE escalations SET summary=? WHERE id=?", (summary, eid))
        self._owner(f"🛡️ #{eid} [{kind}] {summary}")
        self.db.schedule(phone, "escalation_sla", self.s.secs(minutes=self.s.escalation_sla_min), {"id": eid})
        self.db.log(phone, "guardian", f"escalate:{kind}", f"#{eid} {summary}")
        self.db.incr("escalations.opened")
        self.db.incr(f"escalations.{kind}")
        return eid

    def resolve_escalation(self, eid: int, approve: bool, by: str = "owner") -> str:
        e = self.db.one("SELECT * FROM escalations WHERE id=?", (eid,))
        if not e:
            return f"#{eid} nahi mila."
        if e["status"] != "open":
            return f"#{eid} pehle hi {e['status']} hai."
        payload = json.loads(e["payload"] or "{}")
        phone, lang = e["phone"], self._lang(e["phone"])
        status = "approved" if approve else "rejected"
        self.db.x("UPDATE escalations SET status=?, resolved_at=?, resolution=? WHERE id=?",
                  (status, time.time(), by, eid))
        self.db.cancel_jobs(phone, ("escalation_sla",))
        self.db.log(phone, by, f"resolve:{e['kind']}", f"#{eid} {status}")
        self.db.incr(f"escalations.{status}")
        result = f"✅ #{eid} {status}."
        if e["kind"] == "order_approval":
            order = self.db.one("SELECT * FROM orders WHERE id=?", (payload["order_id"],))
            order["items"] = json.loads(order["items"])
            if approve:
                self._say(phone, self._commit_order(phone, lang, order, payload.get("mode", "khata")))
            else:
                self.db.x("UPDATE orders SET status='rejected' WHERE id=?", (order["id"],))
                self.db.x("INSERT INTO orders(phone, items, total, pay_mode, status, fingerprint, created_at) "
                          "VALUES (?,?,?,?,?,?,?)", (phone, json.dumps(order["items"]), order["total"], None,
                                                     "draft", order["fingerprint"] + "r", time.time()))
                self._say(phone, t("owner_rejected", lang))
        elif e["kind"] == "dispute":
            if approve and payload.get("entry_id"):
                self.db.x("UPDATE ledger SET status='rejected', note='removed after dispute' WHERE id=?", (payload["entry_id"],))
                self._say(phone, t("balance", lang, name=self._name(phone), amount=rupees(self.db.balance(phone)),
                                   last="entry removed ✔"))
            else:
                self._say(phone, t("statement_footer", lang, amount=rupees(self.db.balance(phone))))
            self.sync_contact(phone, stage="active")
        elif e["kind"] == "khata_row":
            self.db.x("UPDATE ledger SET status=? WHERE id=?", ("confirmed" if approve else "rejected", payload["entry_id"]))
            self.sync_contact(phone, tags=["khata-digitized"], stage="active")
        elif e["kind"] == "payment_mismatch" and approve:
            self._apply_payment(payload["ref"], payload["amount"], payload["txn"])
        return result

    # ================================================================== owner on WhatsApp
    def handle_owner_message(self, text: str, deliver: bool = True) -> dict:
        owner = normalize_phone(self.s.owner_whatsapp)
        self.db.log(owner, "owner", "inbound", text)
        q = self.brain.owner_query(text)
        if q.query in {"approve", "reject"}:
            reply = self.resolve_escalation(q.ref_id, q.query == "approve")
        elif q.query == "sales_today":
            s = sales_today(self.db)
            reply = (f"📈 Aaj: {rupees(s['total'])} ki bikri, {s['orders']} orders. Udhaar mein {rupees(s['on_credit'])}, "
                     f"wapas aaya {rupees(s['collected'])}.")
        elif q.query in {"top_udhaar", "total_udhaar"}:
            owed = sorted([p for p in all_profiles(self.db) if p.balance > 0], key=lambda p: -p.balance)
            reply = (f"💰 Kul udhaar {rupees(sum(p.balance for p in owed))} ({len(owed)} log).\n" +
                     "\n".join(f"{i + 1}. {p.name}: {rupees(p.balance)}" for i, p in enumerate(owed[:5])))
        elif q.query == "low_stock":
            low = [p for p in self.db.products() if p["stock"] <= 5]
            reply = "📦 " + (", ".join(f"{p['name']}: {p['stock']:g}" for p in low) or "Sab stock theek hai.")
        elif q.query == "reorder_due":
            due = sorted([p for p in all_profiles(self.db) if p.next_due_in_days is not None and p.next_due_in_days <= 1
                          and p.segment != "dormant"], key=lambda p: -p.reorder_score)
            reply = "🛒 " + (", ".join(f"{p.name} ({int(p.reorder_score * 100)}%)" for p in due[:8]) or "Koi nahi.")
        elif q.query == "at_risk":
            risk = [p for p in all_profiles(self.db) if p.segment in {"at_risk", "dormant"}]
            reply = "⚠️ " + (", ".join(f"{p.name} ({int(p.days_since_last or 0)} din se nahi aaye)" for p in risk) or "Koi nahi.")
        elif q.query == "pending_approvals":
            rows = self.db.q("SELECT * FROM escalations WHERE status='open' ORDER BY id")
            reply = "🛡️ " + ("\n".join(f"#{r['id']} {r['summary']}" for r in rows) or "Kuch pending nahi.")
        elif q.query == "digest":
            reply = digest(self.db)
        else:
            reply = ("Main bata sakta hoon: \"aaj kitna becha\", \"sabse zyada udhaar\", \"stock\", \"reorder\", "
                     "\"risk\", \"pending\", \"report\", ya \"approve 12\" / \"reject 12\".")
        if deliver:
            self._say(owner, reply, "reply")
        return {"phone": owner, "intent": f"owner:{q.query}", "engine": q.engine, "reply": reply}

    # ================================================================== khata digitisation
    def ingest_khata(self, data: bytes, media_type: str) -> dict:
        page: KhataPage = self.brain.read_khata(data, media_type)
        created = confirmed = held = 0
        held_lines = []
        for row in page.rows:
            phone = normalize_phone(row.phone) if row.phone else None
            cust = self.db.customer(phone) if phone else self.db.find_customer_by_name(row.customer_name)
            matched = cust is not None
            if not cust:
                phone = phone or "name:" + row.customer_name.strip().lower().replace(" ", "-")
                cust = self.db.upsert_customer(phone, name=row.customer_name.strip(), language="hinglish", stage="active",
                                               credit_limit=self.s.default_credit_limit, source="khata_photo")
                created += 1
            phone = cust["phone"]
            d = self.guardian.check_ledger_row(row.confidence, row.amount, matched)
            if d.action == "block":
                continue
            kind, amount = ("payment", -row.amount) if row.entry_type == "payment" else ("opening", row.amount)
            status = "confirmed" if d.action == "allow" else "pending_confirm"
            entry = self.db.add_entry(phone, kind, amount, source="khata_photo", status=status,
                                      confidence=row.confidence, note=f"{row.date} {row.description}".strip())
            if status == "confirmed":
                confirmed += 1
            else:
                held += 1
                eid = self.db.x("INSERT INTO escalations(phone, kind, summary, payload, created_at) VALUES (?,?,?,?,?)",
                                (phone, "khata_row", f"{row.customer_name} {rupees(row.amount)} {row.entry_type} "
                                 f"({row.date} {row.description}) conf {row.confidence:.2f}",
                                 json.dumps({"entry_id": entry}), time.time()))
                held_lines.append(f"#{eid} {row.customer_name} {rupees(row.amount)} ({row.confidence:.0%})")
                self.db.incr("escalations.opened")
                self.db.incr("escalations.khata_row")
            self.db.log(phone, "ai", "khata:row", f"{row.model_dump_json()} -> {status}")
            self.sync_contact(phone, tags=["khata-digitized"], stage="active", source="CSV")
        self.db.x("INSERT INTO khata_uploads(ts, engine, rows, low_conf, raw) VALUES (?,?,?,?,?)",
                  (time.time(), page.engine, len(page.rows), held, page.model_dump_json()))
        self.db.incr("khata.rows", len(page.rows))
        msg = f"📒 Khata page padh liya ({page.engine}): {len(page.rows)} entries, {confirmed} jod di, {created} naye customer."
        if held_lines:
            msg += "\n⚠️ Ye entries saaf nahi dikhi, confirm karein (approve/reject <id>):\n" + "\n".join(held_lines)
        self._owner(msg, "reply")
        return {"engine": page.engine, "rows": [r.model_dump() for r in page.rows], "confirmed": confirmed,
                "held_for_owner": held, "new_customers": created, "owner_message": msg}

    # ================================================================== payments
    def payment_webhook(self, body: bytes, signature: str | None) -> dict:
        ok = verify(body, signature, self.s.payment_webhook_secret)
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        ref, amount, txn = data.get("ref", ""), float(data.get("amount", 0) or 0), data.get("txn_id", "")
        d = self.guardian.check_payment(ref, amount, txn, ok)
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,)) or {}
        phone = link.get("phone", "unknown")
        self.db.log(phone, "guardian", f"payment:{d.action}", f"{ref} {amount} {txn}: {'; '.join(d.reasons)}")
        if d.action == "block":
            return {"status": "rejected", "reasons": d.reasons}
        if d.action == "escalate":
            self._escalate(phone, "payment_mismatch", f"Payment {ref}: {'; '.join(d.reasons)} (txn {txn}). "
                           f"approve {{id}} to accept ₹{amount:.0f}.", {"ref": ref, "amount": amount, "txn": txn})
            return {"status": "held", "reasons": d.reasons}
        self._apply_payment(ref, amount, txn)
        return {"status": "ok", "balance": self.db.balance(phone)}

    def _apply_payment(self, ref: str, amount: float, txn: str) -> None:
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,))
        phone, lang = link["phone"], self._lang(link["phone"])
        self.db.x("UPDATE payments SET status='paid', paid_at=?, provider_txn=? WHERE ref=?", (time.time(), txn, ref))
        if link["order_id"]:
            order = self.db.one("SELECT * FROM orders WHERE id=?", (link["order_id"],))
            self.db.add_entry(phone, "upi_sale", 0, items=json.loads(order["items"]), ref=txn, source="upi",
                              note=f"paid {rupees(amount)}")
            self.db.x("UPDATE orders SET status='paid' WHERE id=?", (order["id"],))
        else:
            self.db.add_entry(phone, "payment", -amount, ref=txn, source="upi")
        self.db.cancel_jobs(phone, ("pay_reminder",))
        self.db.incr("payments.verified")
        self.db.incr("revenue.collected", amount)
        self.sync_contact(phone, tags=["upi-payer"], stage="paid", summary=f"Paid {rupees(amount)} via UPI ({txn})")
        self._say(phone, t("receipt", lang, amount=rupees(amount), txn=txn, balance=rupees(self.db.balance(phone))), "receipt")

    # ================================================================== FOLLOW-UPS (scheduler)
    def run_due_jobs(self, now: float | None = None) -> list[dict]:
        done = []
        for job in self.db.due_jobs(now):
            fn = getattr(self, f"_job_{job['kind']}", None)
            try:
                outcome = fn(job) if fn else "unknown job"
                self.db.finish_job(job["id"], "done")
            except Exception as e:  # keep the scheduler alive
                log.exception("job %s failed", job["kind"])
                outcome = f"error: {e}"
                self.db.finish_job(job["id"], "error")
            self.db.log(job["phone"], "scheduler", f"job:{job['kind']}", str(outcome))
            done.append({"id": job["id"], "kind": job["kind"], "phone": job["phone"], "outcome": outcome})
        return done

    def _outbound_ok(self, phone: str, kind: str, job: dict) -> bool:
        d = self.guardian.check_outbound(phone, kind)
        if d.action == "defer":
            self.db.schedule(phone, kind, self.s.secs(hours=11), job.get("payload"))
        if d.action != "allow":
            self.db.log(phone, "guardian", f"outbound:{kind}:{d.action}", "; ".join(d.reasons))
            return False
        return True

    def _job_pay_reminder(self, job):
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (job["payload"]["ref"],))
        if not link or link["status"] != "pending" or link["reminded"]:
            return "skipped (paid or already reminded)"
        if not self._outbound_ok(job["phone"], "pay_reminder", job):
            return "guardian held"
        self.db.x("UPDATE payments SET reminded=1 WHERE ref=?", (link["ref"],))
        lang = self._lang(job["phone"])
        self._say(job["phone"], t("pay_reminder", lang, name=self._name(job["phone"]), amount=rupees(link["amount"]),
                                  link=f"{self.s.public_base_url}/pay/{link['ref']}"), "pay_reminder")
        self.db.incr("followups.pay_reminder")
        return "sent"

    def _job_reorder_nudge(self, job):
        phone = job["phone"]
        p = profile(self.db, phone)
        window = self.s.secs(days=max((p.cycle_days or 4) * 0.5, 2))
        if self.db.one("SELECT 1 x FROM timeline WHERE phone=? AND step='outbound:reorder_nudge' AND ts>=?",
                       (phone, time.time() - window)):
            return "skipped (already nudged this cycle)"
        if not self._outbound_ok(phone, "reorder_nudge", job):
            return "guardian blocked"
        basket = usual_order(self.db, phone, 3)
        if not basket:
            return "no history"
        lang = self._lang(phone)
        items = ", ".join(self._product_label(i["sku"], lang) for i in basket)
        self._say(phone, t("reorder_nudge", lang, name=self._name(phone), items=items), "reorder_nudge")
        self.sync_contact(phone, tags=["reorder-due"])
        self.db.incr("followups.reorder_nudge")
        return "sent"

    def _job_escalation_sla(self, job):
        e = self.db.one("SELECT * FROM escalations WHERE id=?", (job["payload"]["id"],))
        if not e or e["status"] != "open":
            return "resolved in time"
        self.db.incr("escalations.sla_breached")
        self._owner(f"⏰ REMINDER #{e['id']} abhi bhi pending hai: {e['summary']}")
        return "owner reminded"

    def _job_missed_call_followup(self, job):
        phone = job["phone"]
        replied = self.db.one("SELECT 1 x FROM timeline WHERE phone=? AND step='inbound' AND ts>=?",
                              (phone, job["payload"].get("since", 0)))
        if replied:
            return "customer engaged on WhatsApp"
        c = self.db.customer(phone) or {}
        self.kipps.trigger_voice_callback(phone, c.get("name") or "Customer",
                                          {"language": c.get("language"), "reason": "missed_call_no_whatsapp_reply",
                                           "shop": self.s.shop_name})
        self.sync_contact(phone, tags=["voice-callback"])
        self.db.incr("followups.voice_callback")
        return "voice callback started"

    def _job_daily_digest(self, job):
        self._owner(digest(self.db), "owner_digest")
        self.db.schedule("owner", "daily_digest", self.s.secs(days=1))
        self.db.incr("followups.digest")
        return "sent"

    def _job_customer_scan(self, job):
        """Daily: refresh segments on Kipps contacts and queue reorder nudges for due customers."""
        queued = 0
        for p in all_profiles(self.db):
            c = self.db.customer(p.phone)
            if not c["phone"].startswith("+"):
                continue
            if c.get("segment") != p.segment:
                self.db.upsert_customer(p.phone, segment=p.segment)
                self.sync_contact(p.phone, stage="at_risk" if p.segment == "at_risk" else
                                  "dormant" if p.segment == "dormant" else None)
            if (c.get("reminder_consent") and p.next_due_in_days is not None and p.next_due_in_days <= 0.5
                    and p.segment != "dormant"
                    and not self.db.one("SELECT 1 x FROM jobs WHERE phone=? AND kind='reorder_nudge' AND status='pending'", (p.phone,))):
                self.db.schedule(p.phone, "reorder_nudge", 0)
                queued += 1
        self.db.schedule("owner", "customer_scan", self.s.secs(days=1))
        return f"{queued} nudges queued"

    # ================================================================== campaigns (stretch)
    def festival_campaign(self, title: str, offer: str) -> dict:
        sent = blocked = 0
        for c in self.db.customers():
            if not c["phone"].startswith("+"):
                continue
            d = self.guardian.check_outbound(c["phone"], "festival")
            if d.action != "allow":
                blocked += 1
                continue
            self._say(c["phone"], f"🪔 {title}! {self.s.shop_name}: {offer}", "festival")
            self.sync_contact(c["phone"], tags=["festival-2026"])
            sent += 1
        return {"sent": sent, "skipped_by_guardian": blocked}

    def bootstrap_schedules(self) -> None:
        for kind in ("daily_digest", "customer_scan"):
            if not self.db.one("SELECT 1 x FROM jobs WHERE kind=? AND status='pending'", (kind,)):
                self.db.schedule("owner", kind, self.s.secs(hours=1))
