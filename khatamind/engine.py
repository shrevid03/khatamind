"""KhataMind workflow engine: every automated step lives here.

    SAVE      -> Kipps Contact upserted with tags + custom fields (balance, stage, segment, ...)
    ACTION    -> AI understands the WhatsApp message; Guardian validates; ledger/order/payment updated
    FOLLOW-UP -> scheduled jobs: payment reminder, reorder nudge, escalation SLA, daily digest,
                 missed-call voice fallback
    ESCALATE  -> owner gets a structured summary on WhatsApp and approves/rejects by replying
"""
from __future__ import annotations

import json
import os
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from .basket import plan_basket
from .brain import Brain, KhataPage, parse_items
from .config import Settings
from .db import DB, current_trace, set_trace
from .guardian import IST, Guardian, order_fingerprint
from .ml import replenish
from .intelligence import all_profiles, digest, profile, recommend, sales_today, usual_order
from .kipps import KippsClient, normalize_phone
from .lang import TTS_LOCALE, detect_language, rupees, speakable, t
from .payments import Payments, parse_payment_link_paid, verify

log = logging.getLogger("khatamind.engine")

PENDING_TTL_S = 24 * 3600


def _followup_outcome(r: dict) -> str:
    """A follow-up only counts as sent when Kipps accepted it."""
    st = r.get("status")
    if r.get("duplicate"):
        return f"skipped (duplicate of message #{r.get('id')}, {st})"
    return {"accepted": "sent", "retrying": "not sent yet (will retry)", "failed": "failed",
            "cancelled": f"not sent ({r.get('last_error') or 'cancelled'})"}.get(st, st or "unknown")


class KhataMind:
    def __init__(self, s: Settings, db: DB, kipps: KippsClient, brain: Brain):
        self.s, self.db, self.kipps, self.brain = s, db, kipps, brain
        self.guardian = Guardian(s, db)
        self.payments = Payments(s, db)
        self.recs = None
        self.recs_wait = True   # the live app sets False: never train the recommender inside a request
        if os.getenv("RECS_DISABLED", "false").lower() != "true":
            from .ml.service import RecService
            self.recs = RecService(db)

    # ================================================================== helpers
    # ================================================================== delivery (outbox)
    MAX_ATTEMPTS = 4

    def _say(self, phone: str, text: str, kind: str = "reply", dedupe_key: str | None = None,
             meta: dict | None = None) -> str:
        """Deliver a message through the Kipps WhatsApp agent. Returns the text; the delivery state is in the outbox."""
        self._send(phone, text, kind, dedupe_key, meta)
        return text

    def _send(self, phone: str, text: str, kind: str = "reply", dedupe_key: str | None = None,
              meta: dict | None = None) -> dict:
        """Queue + attempt one business message. States: queued → attempted → accepted | retrying → … | failed,
        or cancelled (credit guard / duplicate). Only `accepted` counts as sent: it means Kipps returned 2xx.
        The public Kipps API exposes no delivery receipts, so `delivered` is never claimed."""
        now = time.time()
        channel = "mock" if getattr(self.kipps, "fake", None) is not None else "kipps"
        with self.db.lock:
            if dedupe_key:
                old = self.db.one("SELECT * FROM outbox WHERE dedupe_key=?", (dedupe_key,))
                if old:
                    self.db.incr("delivery.duplicate_prevented")
                    return {**old, "duplicate": True}
            oid = self.db.x("INSERT INTO outbox(phone, kind, text, dedupe_key, status, channel, meta, created_at, updated_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", (phone, kind, text, dedupe_key, "queued", channel,
                                                           json.dumps(meta or {}), now, now))
        return self._attempt(oid)

    def _attempt(self, oid: int) -> dict:
        row = self.db.one("SELECT * FROM outbox WHERE id=?", (oid,))
        if not row or row["status"] in ("accepted", "failed", "cancelled"):
            return row or {}
        attempts = row["attempts"] + 1
        self.db.x("UPDATE outbox SET status='attempted', attempts=?, updated_at=? WHERE id=?", (attempts, time.time(), oid))
        try:
            res = self.kipps.notify(row["phone"], row["kind"], row["text"], {"name": self._name(row["phone"])})
        except Exception as e:  # never lose the ledger write; never pretend it was sent
            err = str(e)[:300]
            if attempts >= self.MAX_ATTEMPTS:
                status, nxt = "failed", None
                self.db.incr("delivery.failed")
                self.db.log(row["phone"], "khatamind", f"undelivered:{row['kind']}",
                            f"failed after {attempts} attempts: {err}")
            else:
                status, nxt = "retrying", time.time() + self.s.secs(minutes=2 ** attempts)  # 2, 4, 8 min backoff
                self.db.incr("delivery.retrying")
            log.warning("WhatsApp delivery %s for %s (attempt %s): %s", status, row["phone"], attempts, err)
            self.db.x("UPDATE outbox SET status=?, next_attempt_at=?, last_error=?, updated_at=? WHERE id=?",
                      (status, nxt, err, time.time(), oid))
            return {**row, "status": status, "attempts": attempts, "last_error": err}
        if isinstance(res, dict) and res.get("skipped"):
            self.db.x("UPDATE outbox SET status='cancelled', last_error=?, updated_at=? WHERE id=?",
                      (str(res["skipped"]), time.time(), oid))
            self.db.incr("delivery.cancelled")
            self.db.log(row["phone"], "khatamind", f"undelivered:{row['kind']}", f"not sent: {res['skipped']}")
            return {**row, "status": "cancelled", "last_error": res["skipped"]}
        self.db.x("UPDATE outbox SET status='accepted', last_error=NULL, updated_at=? WHERE id=?", (time.time(), oid))
        self.db.incr("delivery.accepted")
        self.db.log(row["phone"], "khatamind", f"outbound:{row['kind']}", row["text"])
        self._on_accepted(row)
        return {**row, "status": "accepted", "attempts": attempts}

    def _on_accepted(self, row: dict) -> None:
        """Side effects that may only happen once a message really went out (also after a later retry)."""
        meta = json.loads(row.get("meta") or "{}")
        if meta.get("followup"):
            self.db.incr(f"followups.{row['kind']}")
        if meta.get("pay_ref"):
            self.db.x("UPDATE payments SET reminded=1 WHERE ref=?", (meta["pay_ref"],))

    def retry_outbox(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        return [self._attempt(r["id"]) for r in
                self.db.q("SELECT id FROM outbox WHERE status='retrying' AND next_attempt_at<=? ORDER BY id", (now,))]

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

    # ================================================================== execution traces
    def traced(self, channel: str, phone: str, text: str, fn):
        """Run fn() with a trace id: every timeline row it writes (context, AI, tools, Guardian,
        Kipps updates, outbound, scheduled follow-ups) becomes one step of a visual execution trace."""
        if current_trace():  # nested call: already inside a trace
            return fn()
        tid = uuid.uuid4().hex[:12]
        set_trace(tid)
        t0 = time.time()
        err = None
        try:
            res = fn()
            return res
        except Exception as e:
            err = e
            self.db.log(phone, "khatamind", "error", repr(e))
            raise
        finally:
            set_trace(None)
            ms = (time.time() - t0) * 1000
            res_d = locals().get("res") if err is None else {}
            steps = [{"actor": r["actor"], "step": r["step"], "detail": r["detail"],
                      "t_ms": round((r["ts"] - t0) * 1000, 1)} for r in
                     self.db.q("SELECT * FROM timeline WHERE trace=? ORDER BY id", (tid,))]
            self.db.x("INSERT INTO traces(id, phone, ts, channel, input, intent, engine, reply, total_ms, steps) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (tid, phone, t0, channel, text[:500], (res_d or {}).get("intent", "error" if err else ""),
                       (res_d or {}).get("engine", ""), ((res_d or {}).get("reply") or "")[:2000], round(ms, 1),
                       json.dumps(steps, ensure_ascii=False)))
            if isinstance(res_d, dict):
                res_d["trace_id"] = tid
                res_d["latency_ms"] = round(ms, 1)

    def handle_customer_message(self, raw_phone: str, text: str = "", *, media_type: str | None = None,
                                name: str | None = None, deliver: bool = True) -> dict:
        phone = normalize_phone(raw_phone)
        if phone == normalize_phone(self.s.owner_whatsapp):
            return self.handle_owner_message(text, deliver=deliver)
        channel = "whatsapp-voice" if media_type and media_type.startswith("audio/") else "whatsapp"
        return self.traced(channel, phone, text or f"<{media_type}>",
                           lambda: self._handle_customer(phone, text, media_type, name, deliver))

    def _context(self, phone: str) -> dict:
        p = profile(self.db, phone)
        c = self.db.customer(phone) or {}
        fb = self.db.one("SELECT 1 x FROM timeline WHERE phone=? AND step='outbound:feedback_request' AND ts>=? "
                         "AND NOT EXISTS (SELECT 1 FROM feedback f WHERE f.phone=? AND f.ts>timeline.ts)",
                         (phone, time.time() - self.s.secs(days=3), phone))
        return {"pending_order": self.pending_order(phone), "language": c.get("language") or "hinglish",
                "feedback_pending": bool(fb), "segment": p.segment, "balance": p.balance,
                "favourites": p.favourites, "cycle_days": round(p.cycle_days, 1) if p.cycle_days else None,
                "consent": bool(c.get("reminder_consent"))}

    def _handle_customer(self, phone, text, media_type, name, deliver) -> dict:
        self.ensure_customer(phone, text, name)
        self.db.log(phone, "customer", "inbound", text or f"<{media_type}>")
        self.db.incr("messages.inbound")

        if media_type and media_type.startswith("image/"):
            return self._finish(phone, t("screenshot", self._lang(phone)), "screenshot", "rules", deliver)

        ctx = self._context(phone)
        pend = ctx["pending_order"]
        self.db.log(phone, "memory", "context", json.dumps(
            {k: (v if k != "pending_order" else (v or {}).get("id")) for k, v in ctx.items()}, ensure_ascii=False, default=str))
        t_ai = time.time()
        u = self.brain.understand(text, self.db.products(), ctx)
        u_ms = (time.time() - t_ai) * 1000
        if u.engine == "rules-fallback":
            self.db.incr("ai.fallback")
            self.db.log(phone, "ai", "fallback", self.brain.status().get("why") or self.brain.last_error or "Claude unavailable")
        if u.language and u.language != self._lang(phone):
            self.db.upsert_customer(phone, language=u.language)
        lang = self._lang(phone)
        self.db.log(phone, "ai", f"understand:{u.intent}", json.dumps({**u.model_dump(), "latency_ms": round(u_ms, 1)}, ensure_ascii=False))
        self.db.log(phone, "orchestrator", f"tool:_on_{u.intent}", "")
        handler = getattr(self, f"_on_{u.intent}", self._on_unknown)
        reply = handler(phone, lang, u, pend)
        self.db.incr(f"intent.{u.intent}")
        voice_in = bool(media_type and media_type.startswith("audio/"))
        return self._finish(phone, reply, u.intent, u.engine, deliver, voice=voice_in or u.intent == "hear_receipt")

    def _finish(self, phone, reply, intent, engine, deliver, voice: bool = False) -> dict:
        if deliver:
            self._say(phone, reply)
        else:
            self.db.log(phone, "khatamind", "outbound:reply", reply)
        lang = self._lang(phone)
        out = {"phone": phone, "intent": intent, "engine": engine, "reply": reply, "balance": self.db.balance(phone),
               # for the Kipps agent's TTS voice replies: plain text without emoji, links or ids
               "voice_text": speakable(reply, lang), "reply_as_voice": voice, "tts_locale": TTS_LOCALE.get(lang, "hi-IN")}
        if voice:
            self.db.log(phone, "khatamind", "voice:reply", f"{out['tts_locale']} · {out['voice_text'][:200]}")
        return out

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

    def _on_hear_receipt(self, phone, lang, u, pend):
        """Customer asked to hear the last receipt. In a live chat the Kipps agent speaks it with TTS
        (templates cannot carry audio, so the receipt template invites this reply)."""
        bal = rupees(max(self.db.balance(phone), 0))
        last = self.db.one("SELECT * FROM ledger WHERE phone=? AND kind='payment' AND status='confirmed' "
                           "ORDER BY ts DESC LIMIT 1", (phone,))
        if not last:
            return t("no_receipt", lang, balance=bal)
        when = datetime.fromtimestamp(last["ts"], IST).strftime("%d %B")
        self.db.incr("voice.receipts_requested")
        return t("receipt_spoken", lang, name=self._name(phone), when=when, amount=rupees(-last["amount"]), balance=bal)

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

    def _draft_order(self, phone: str, lang: str, items: list[dict], prefix: str = "",
                     recommend_extra: bool = True) -> str:
        self.db.x("UPDATE orders SET status='cancelled' WHERE phone=? AND status='draft'", (phone,))
        ok, missing, total = self._price(items, lang)
        parts = [prefix] if prefix else []
        if missing:
            parts.append(t("out_of_stock", lang, items=", ".join(self._product_label(s, lang) for s in missing)))
            alt = self._alternative(missing[0], {i["sku"] for i in items})
            if alt:
                parts.append(t("suggest_alt", lang, alt=self._product_label(alt, lang)))
            for sku in missing:  # customer asked for it -> waitlist (permission-based restock alert)
                if not self.db.one("SELECT 1 x FROM waitlist WHERE phone=? AND sku=? AND status='waiting'", (phone, sku)):
                    qty = next(i["qty"] for i in items if i["sku"] == sku)
                    self.db.x("INSERT INTO waitlist(phone, sku, qty, created_at) VALUES (?,?,?,?)", (phone, sku, qty, time.time()))
                    self.db.log(phone, "inventory", "waitlist:add", f"{sku} x{qty:g}")
                    self.db.incr("waitlist.added")
            parts.append(t("waitlisted", lang, items=", ".join(self._product_label(s, lang) for s in missing)))
        if not ok:
            return "\n".join(parts) or t("not_understood", lang)
        oid = self.db.x("INSERT INTO orders(phone, items, total, pay_mode, status, fingerprint, created_at) "
                        "VALUES (?,?,?,?,?,?,?)", (phone, json.dumps(ok), total, None, "draft",
                                                   order_fingerprint(phone, ok), time.time()))
        lines = "\n".join(f"• {self._product_label(i['sku'], lang)} × {i['qty']:g} = {rupees(i['qty'] * i['price'])}" for i in ok)
        parts.append(t("order_summary", lang, lines=lines, total=rupees(total)))
        recs = recommend(self.db, phone, {i["sku"] for i in ok}) if recommend_extra else []
        if recs:
            parts.append(t("recommend", lang, items=", ".join(self._product_label(s, lang) for s in recs)))
            self.db.incr("recommendations.shown")
        disc = self._discover(phone, {i["sku"] for i in ok} | set(recs)) if recommend_extra else None
        if disc:
            because = self._product_label(disc["reason_sku"], lang) if disc.get("reason_sku") else None
            parts.append(t("discover" if because else "discover_plain", lang,
                           item=self._product_label(disc["sku"], lang), because=because or ""))
        self.db.log(phone, "khatamind", "order:draft", f"#{oid} {rupees(total)} recs={recs}")
        self.db.cancel_jobs(phone, ("cart_reminder",))
        self.db.schedule(phone, "cart_reminder", self.s.secs(hours=2), {"order_id": oid})
        return "\n".join(parts)

    def _discover(self, phone: str, exclude: set[str]) -> dict | None:
        """One never-bought, in-stock product from the validated discovery model (evals/RECSYS.md)."""
        if not self.recs:
            return None
        try:
            stock = {p["sku"] for p in self.db.products() if p["stock"] > 0}
            d = self.recs.discover(phone, exclude, stock, wait=self.recs_wait)
        except Exception as e:  # a recommender problem must never block an order
            log.warning("discovery recommendation failed: %s", e)
            return None
        if d:
            self.db.log(phone, "ai", "rec:discover", json.dumps(d, ensure_ascii=False))
            self.db.incr("recommendations.discovery_shown")
        return d

    def _on_order(self, phone, lang, u, pend):
        items = [{"sku": i.sku, "qty": i.qty} for i in u.items]
        if pend:  # the customer is changing the open bill, not starting a new one
            merged = {i["sku"]: i["qty"] for i in pend["items"]}
            edit = getattr(u, "edit", "none")
            # "do doodh aur ek bread" said again: the "aur" joins two items, it does not double the bill
            if edit == "add" and len(items) > 1 and {i["sku"]: i["qty"] for i in items} == merged:
                edit = "none"
            if edit == "remove":
                for i in items:
                    merged.pop(i["sku"], None)
                if not merged:
                    return self._on_cancel(phone, lang, u, pend)
            elif edit == "set" and not items:
                if len(merged) != 1:   # "make it 3" with several items: ask which one instead of guessing
                    return t("which_item", lang, items=", ".join(self._product_label(k, lang) for k in merged))
                merged = {k: u.edit_qty for k in merged}
            else:
                for i in items:   # "aur 2 maggi" adds; naming an item already on the bill sets its quantity
                    add = edit == "add" or i["sku"] not in merged
                    merged[i["sku"]] = (merged.get(i["sku"], 0) + i["qty"]) if add else (u.edit_qty or i["qty"])
            self.db.log(phone, "khatamind", "order:edit", json.dumps({"edit": edit, "items": items}, ensure_ascii=False))
            if pend and any(i["sku"] in recommend(self.db, phone, {x["sku"] for x in pend["items"]}) for i in items):
                self.db.incr("recommendations.accepted")
            last = self.db.one("SELECT detail FROM timeline WHERE phone=? AND step='rec:discover' ORDER BY id DESC", (phone,))
            if last and any(i["sku"] == json.loads(last["detail"]).get("sku") for i in items):
                self.db.incr("recommendations.discovery_accepted")
            items = [{"sku": s, "qty": q} for s, q in merged.items()]
        return self._draft_order(phone, lang, items)

    def _on_repeat_order(self, phone, lang, u, pend):
        """Flagship: rebuild a past basket, apply exclusions, stock and budget deterministically, explain."""
        plan = plan_basket(self.db, phone, period=u.repeat_period if u.repeat_period != "none" else "last_order",
                           exclude=set(u.exclude), budget=u.budget or None)
        if not plan.source_ts:
            return t("repeat_none", lang)
        L = lambda sku: self._product_label(sku, lang)  # noqa: E731
        date = datetime.fromtimestamp(plan.source_ts, IST).strftime("%d %b")
        n_orig = len(plan.items) + sum(1 for c in plan.changes if c.kind in {"removed", "dropped", "unavailable"}) \
            - sum(1 for c in plan.changes if c.kind == "substituted") * 0
        lines = [t("repeat_header", lang, date=date, n=n_orig, total=rupees(plan.original_total))]
        for c in plan.changes:
            d = c.detail
            if c.kind == "removed":
                lines.append(t("chg_removed", lang, item=L(c.sku)))
            elif c.kind == "substituted":
                lines.append(t("chg_substituted", lang, item=L(c.sku), to=L(d["to"])))
            elif c.kind == "unavailable":
                lines.append(t("chg_unavailable", lang, item=L(c.sku)))
            elif c.kind == "partial":
                lines.append(t("chg_partial", lang, item=L(c.sku), got=f"{d['got']:g}", wanted=f"{d['wanted']:g}"))
            elif c.kind == "cheaper":
                lines.append(t("chg_cheaper", lang, item=L(c.sku), to=L(d["to"]), saving=rupees(d["saving"])))
            elif c.kind == "reduced":
                lines.append(t("chg_reduced", lang, item=L(c.sku), a=f"{d['from']:g}", b=f"{d['to']:g}"))
            elif c.kind == "dropped":
                lines.append(t("chg_dropped", lang, item=L(c.sku)))
        if plan.budget:
            lines.append(t("budget_ok" if plan.within_budget else "budget_impossible", lang,
                           total=rupees(plan.total), budget=rupees(plan.budget)))
        self.db.log(phone, "ai", "basket:plan", json.dumps({
            "period": u.repeat_period, "exclude": u.exclude, "budget": u.budget, "original_total": plan.original_total,
            "total": plan.total, "changes": [{"kind": c.kind, "sku": c.sku, **c.detail} for c in plan.changes]},
            ensure_ascii=False))
        self.db.incr("basket.repeat_planned")
        return self._draft_order(phone, lang, [{"sku": i["sku"], "qty": i["qty"]} for i in plan.items],
                                 prefix="\n".join(lines), recommend_extra=False)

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
            mode = self._owner_preapproval(pend).get("mode")
            if mode:
                return self._finalize(phone, lang, pend, mode)
            # a bare "haan" does not answer "khata or UPI?": ask, never pick udhaar for the customer
            self.db.log(phone, "ai", "clarify:payment_mode", f"order #{pend['id']}")
            return t("which_payment", lang, amount=rupees(pend["total"]))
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
        self.db.x("UPDATE waitlist SET status='declined' WHERE order_id=? AND status='offered'", (pend["id"],))
        self.db.cancel_jobs(phone, ("cart_reminder",))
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
        self.db.cancel_jobs(phone, ("reorder_nudge", "restock_offer"))
        self.db.x("UPDATE waitlist SET status='cancelled', note='customer turned reminders off' "
                  "WHERE phone=? AND status='waiting'", (phone,))
        self.sync_contact(phone, tags=["consent-no"])
        self.db.log(phone, "customer", "consent", "reminders=off")
        return t("consent_off", lang)

    def _on_rating(self, phone, lang, u, pend):
        last = self.db.one("SELECT id FROM orders WHERE phone=? AND status IN ('confirmed','paid') ORDER BY id DESC", (phone,))
        self.db.x("INSERT INTO feedback(phone, order_id, rating, comment, ts) VALUES (?,?,?,?,?)",
                  (phone, last["id"] if last else None, u.rating, u.dispute_reason, time.time()))
        self.db.incr("feedback.received")
        self.db.incr("feedback.rating_sum", u.rating)
        if u.rating <= 2:
            self._escalate(phone, "issue", f"{(self.db.customer(phone) or {}).get('name')} rated order "
                           f"#{last['id'] if last else '-'} {u.rating}/5. \"{u.dispute_reason}\". Please call them. "
                           f"Reply approve {{id}} once resolved.", {"rating": u.rating})
            self.sync_contact(phone, tags=["needs-owner"], summary=f"Rated {u.rating}/5: {u.dispute_reason}")
            return t("feedback_issue", lang)
        self.sync_contact(phone, summary=f"Rated {u.rating}/5")
        return t("feedback_thanks", lang)

    def _on_greeting(self, phone, lang, u, pend):
        return t("not_understood", lang)

    def _on_unknown(self, phone, lang, u, pend):
        self.db.incr("intent.fallback")
        return t("not_understood", lang)

    # --- order completion ----------------------------------------------------------------
    @staticmethod
    def _owner_preapproval(order: dict) -> dict:
        """The owner's approval of a modified order, if this draft carries one (see resolve_escalation)."""
        try:
            g = json.loads(order.get("guardian") or "{}")
        except (TypeError, ValueError):
            return {}
        return g if isinstance(g, dict) and g.get("owner_modified") else {}

    def _finalize(self, phone: str, lang: str, order: dict, mode: str) -> str:
        self.db.cancel_jobs(phone, ("cart_reminder",))
        pre = self._owner_preapproval(order)
        # the owner's approval covers exactly the order they saw: same total, same payment mode
        preapproved = (pre["owner_modified"] if pre and mode == pre.get("mode")
                       and abs(float(pre.get("approved_total", -1)) - order["total"]) < 0.01 else None)
        d = self.guardian.check_order(phone, order["items"], order["total"], mode, preapproved_by=preapproved)
        self.db.x("UPDATE orders SET pay_mode=?, guardian=? WHERE id=?", (mode, d.json(), order["id"]))
        self.db.log(phone, "guardian", f"order:{d.action}", "; ".join(d.reasons))
        if d.action == "block":
            self.db.n("UPDATE orders SET status='rejected' WHERE id=? AND status='draft'", (order["id"],))
            return t("guardian_block", lang, id=d.ref)
        if d.action == "escalate":
            # atomic claim: two "haan" messages processed at once must not open two approvals
            if not self.db.n("UPDATE orders SET status='pending_approval' WHERE id=? AND status='draft'", (order["id"],)):
                self.db.incr("orders.duplicate_confirm")
                return t("order_already_done", lang)
            c = self.db.customer(phone) or {}
            items = ", ".join(f"{self._product_label(i['sku'], 'en')}×{i['qty']:g}" for i in order["items"])
            self._escalate(phone, "order_approval",
                           f"Order #{order['id']} from {c.get('name')} ({phone}): {items} = {rupees(order['total'])} "
                           f"on {mode}. Why: {'; '.join(d.reasons)}. Balance {rupees(self.db.balance(phone))}. "
                           f"Reply approve {{id}} / reject {{id}}.", {"order_id": order["id"], "mode": mode})
            return t("guardian_hold", lang, reason=d.reasons[0])
        return self._commit_order(phone, lang, order, mode)

    class _StockShort(Exception):
        def __init__(self, skus: list[str]):
            super().__init__(", ".join(skus))
            self.skus = skus

    def _commit_order(self, phone: str, lang: str, order: dict, mode: str) -> str:
        """Order, stock, ledger and payment link change together or not at all.

        1. Claim the order atomically (draft/pending_approval -> committing). A second confirmation, a stale
           approval or a cancelled order loses the claim and changes nothing.
        2. Deduct each item only if enough stock is left (no overselling, never negative).
        3. Write the khata entry (once per order) or create the payment link.
        Any failure rolls the whole block back."""
        oid = order["id"]
        link = None
        try:
            with self.db.tx():
                if not self.db.n("UPDATE orders SET status='committing', pay_mode=? WHERE id=? "
                                 "AND status IN ('draft','pending_approval')", (mode, oid)):
                    raise LookupError(oid)
                short = [i["sku"] for i in order["items"]
                         if not self.db.n("UPDATE products SET stock=stock-? WHERE sku=? AND stock>=?",
                                          (i["qty"], i["sku"], i["qty"]))]
                if short:
                    raise self._StockShort(short)
                if mode == "khata":
                    if self.db.one("SELECT id FROM ledger WHERE ref=? AND kind='credit_sale' AND status!='rejected'",
                                   (f"ORD{oid}",)):
                        raise LookupError(oid)  # already on the khata: never charge twice
                    self.db.add_entry(phone, "credit_sale", order["total"], items=order["items"], ref=f"ORD{oid}")
                    self.db.x("UPDATE orders SET status='confirmed' WHERE id=?", (oid,))
                else:
                    link = self.payments.create_link(phone, order["total"], oid, note=f"Order {oid}")
                    self.db.x("UPDATE orders SET status='awaiting_payment' WHERE id=?", (oid,))
        except LookupError:
            self.db.incr("orders.duplicate_confirm")
            self.db.log(phone, "guardian", "order:stale", f"#{oid} was no longer waiting; nothing changed")
            return t("order_already_done", lang)
        except self._StockShort as e:
            self.db.n("UPDATE orders SET status='stock_short' WHERE id=? AND status IN ('draft','pending_approval')", (oid,))
            self.db.incr("orders.stock_short")
            self.db.log(phone, "inventory", "order:stock_short", f"#{oid} not enough stock for {', '.join(e.skus)}; nothing deducted")
            return t("stock_changed", lang, items=", ".join(self._product_label(k, lang) for k in e.skus))
        # committed: side effects that are safe to repeat or retry
        self.db.x("UPDATE waitlist SET status='converted' WHERE order_id=? AND status='offered'", (oid,))
        low = [p for p in self.db.products() if p["sku"] in {i["sku"] for i in order["items"]} and p["stock"] <= 3]
        if low:
            self._owner("📦 Stock kam: " + ", ".join(f"{p['name']} ({p['stock']:g} left)" for p in low))
        self.db.incr("orders.completed")
        self.db.incr("tasks.completed")
        self.db.incr("revenue.orders", order["total"])
        if mode == "khata":
            self.db.log(phone, "khatamind", "ledger:credit_sale", f"ORD{oid} {rupees(order['total'])} "
                        f"new balance {rupees(self.db.balance(phone))}")
            self.sync_contact(phone, stage="order_placed", summary=f"Order #{oid} {rupees(order['total'])} on khata")
            self._schedule_reorder(phone)
            self.db.schedule(phone, "feedback_request", self.s.secs(hours=24), {"order_id": oid})
            return t("order_confirmed_khata", lang, id=oid, total=rupees(order["total"]),
                     balance=rupees(self.db.balance(phone)))
        self.db.schedule(phone, "pay_reminder", self.s.secs(hours=self.s.pay_reminder_after_h), {"ref": link["ref"]})
        self.sync_contact(phone, stage="awaiting_payment", summary=f"Order #{oid} awaiting UPI {rupees(order['total'])}")
        self._schedule_reorder(phone)
        return t("pay_link", lang, amount=rupees(order["total"]), link=link["page"])

    def outreach_strategy(self) -> str:
        """Owner-approved reorder-reminder strategy (Twin Lab → approval). Default: khatamind (forecast based)."""
        return self.db.setting("outreach_strategy", "khatamind")

    def reminder_gap_days(self) -> float:
        """Days between KhataMind reorder reminders: owner-approved value (Business × Trust check) or config."""
        try:
            return float(self.db.setting("remind_gap_days", None) or self.s.remind_gap_days)
        except ValueError:
            return self.s.remind_gap_days

    def _last_nudge_ts(self, phone: str) -> float:
        r = self.db.one("SELECT MAX(ts) m FROM timeline WHERE phone=? AND step='outbound:reorder_nudge'", (phone,))
        return (r or {}).get("m") or 0.0

    def _schedule_reorder(self, phone: str) -> None:
        """Schedule the next reorder reminder with the owner-approved strategy (default: forecasts, evals/FORECAST.md)."""
        strategy = self.outreach_strategy()
        self.db.cancel_jobs(phone, ("reorder_nudge",))
        if strategy == "none":
            self.db.log(phone, "scheduler", "reorder:off", "owner chose no reorder reminders")
            return
        if strategy == "fixed_weekly":
            self.db.schedule(phone, "reorder_nudge", self.s.secs(days=7), {"strategy": strategy})
            return
        if strategy == "khatamind":
            fc = [f for f in replenish.forecasts(self.db, phone)
                  if f["due_in_days"] > -3 and f["predicted_gap_days"] >= self.s.remind_min_cycle_days]
            if fc:
                first = fc[0]["due_in_days"]
                items = [f["sku"] for f in fc if f["due_in_days"] <= first + 1][:3]
                not_before = self._last_nudge_ts(phone) + self.s.secs(days=self.reminder_gap_days()) - time.time()
                delay = max(self.s.secs(days=max(first - 0.5, 0.5)), not_before)
                self.db.schedule(phone, "reorder_nudge", delay, {"items": items, "model": fc[0]["model"], "strategy": strategy})
                self.db.log(phone, "ai", "forecast:reorder", json.dumps(fc[:3], ensure_ascii=False))
                return
        p = profile(self.db, phone)            # history_cycle, or khatamind without enough history
        if p.cycle_days:
            self.db.schedule(phone, "reorder_nudge", self.s.secs(days=max(p.cycle_days - 0.5, 0.5)),
                             {"strategy": "history_cycle"})

    def propose_strategy(self, strategy: str, conditions: dict, evidence: dict, params: dict | None = None) -> int:
        """Twin Lab → owner approval. Nothing changes until the owner approves (dashboard or "approve N")."""
        from .twin import APPLICABLE
        if strategy not in APPLICABLE:
            raise ValueError(f"{strategy} cannot be applied by the app")
        owner = normalize_phone(self.s.owner_whatsapp)
        current = self.outreach_strategy()
        def inr(x: float) -> str:
            return f"{'−' if x < 0 else ''}₹{abs(x):,.0f}"
        summary = (f"Change reorder reminders: {current} → {strategy}. Twin Lab (SIMULATION) net profit vs no "
                   f"reminders: {inr(evidence.get('net_vs_none', 0))} (90% interval {inr(evidence.get('p5', 0))} to "
                   f"{inr(evidence.get('p95', 0))})")
        if evidence.get("protections"):
            summary += f". Customer protections: {evidence['protections']}"
        payload = {"strategy": strategy, "previous": current, "conditions": conditions, "evidence": evidence,
                   "params": params or {}}
        eid = self.db.x("INSERT INTO escalations(phone, kind, summary, payload, created_at) VALUES (?,?,?,?,?)",
                        (owner, "strategy_change", summary, json.dumps(payload, default=str), time.time()))
        self.db.log(owner, "owner", "propose:strategy_change", f"#{eid} {current} → {strategy}")
        options = self.PROPOSALS["strategy_change"].replace("{id}", str(eid))
        self._owner(f"🧪 #{eid} [strategy_change] {summary}\n👉 {options}")
        return eid

    # ================================================================== escalation (handoff)
    PROPOSALS = {
        "order_approval": "approve {id} = allow once · reject {id} = offer UPI instead · modify {id} <items> = change qty, e.g. \"modify {id} ghee 2\"",
        "dispute": "approve {id} = remove the entry · reject {id} = keep it (customer is told the balance stands)",
        "khata_row": "approve {id} = add to khata · reject {id} = discard",
        "payment_mismatch": "approve {id} = accept the amount received · reject {id} = leave unpaid",
        "human": "call the customer, then approve {id} to close",
        "issue": "call the customer, then approve {id} to close",
        "strategy_change": "approve {id} = use this reminder strategy for all customers · reject {id} = keep the current one",
    }

    def _escalate(self, phone: str, kind: str, summary: str, payload: dict) -> int:
        last_in = self.db.q("SELECT detail FROM timeline WHERE phone=? AND step='inbound' ORDER BY id DESC LIMIT 2", (phone,))
        payload = {**payload, "customer_said": " → ".join(r["detail"] for r in reversed(last_in))}
        eid = self.db.x("INSERT INTO escalations(phone, kind, summary, payload, created_at) VALUES (?,?,?,?,?)",
                        (phone, kind, summary, json.dumps(payload, default=str), time.time()))
        summary = summary.replace("{id}", str(eid))
        self.db.x("UPDATE escalations SET summary=? WHERE id=?", (summary, eid))
        said = f"\n💬 Customer: \"{payload['customer_said'][:240]}\"" if payload["customer_said"] else ""
        options = self.PROPOSALS.get(kind, "approve {id} / reject {id}").replace("{id}", str(eid))
        self._owner(f"🛡️ #{eid} [{kind}] {summary}{said}\n👉 {options}")
        try:  # native Kipps handoff: tag + make the owner the contact's assignee
            self.sync_contact(phone, tags=["needs-owner"])
            if self.kipps.assign_to_owner(phone):
                self.db.log(phone, "kipps", "assign:owner", f"#{eid} assigned to owner in Kipps")
        except Exception as e:
            log.warning("Kipps handoff tagging failed: %s", e)
        self.db.schedule(phone, "escalation_sla", self.s.secs(minutes=self.s.escalation_sla_min), {"id": eid})
        self.db.log(phone, "guardian", f"escalate:{kind}", f"#{eid} {summary}")
        self.db.incr("escalations.opened")
        self.db.incr(f"escalations.{kind}")
        return eid

    def resolve_escalation(self, eid: int, approve: bool, by: str = "owner", modify_text: str | None = None) -> str:
        e = self.db.one("SELECT * FROM escalations WHERE id=?", (eid,))
        if not e:
            return f"#{eid} nahi mila."
        if e["status"] != "open":
            self.db.incr("escalations.duplicate_decision")
            return f"#{eid} pehle hi {e['status']} hai."
        if modify_text is not None and e["kind"] != "order_approval":
            return f"#{eid} ({e['kind']}) mein modify nahi hota: approve/reject."
        payload = json.loads(e["payload"] or "{}")
        phone, lang = e["phone"], self._lang(e["phone"])
        order = new_items = None
        if e["kind"] == "order_approval":
            # validate BEFORE claiming the decision, so a bad modify or a stale order leaves a clear state
            order = self.db.one("SELECT * FROM orders WHERE id=?", (payload.get("order_id"),))
            stale = None
            if not order:
                stale = "the order no longer exists"
            elif order["status"] != "pending_approval":
                stale = f"the order is now '{order['status']}' (the customer may have cancelled or re-ordered)"
            elif time.time() - order["created_at"] > PENDING_TTL_S:
                stale = "the order is more than a day old; the customer should order again"
            if stale:
                self.db.n("UPDATE escalations SET status='expired', resolved_at=?, resolution=? WHERE id=? AND status='open'",
                          (time.time(), by, eid))
                if order and order["status"] == "pending_approval":
                    self.db.n("UPDATE orders SET status='expired' WHERE id=? AND status='pending_approval'", (order["id"],))
                self.db.cancel_jobs(phone, ("escalation_sla",))
                self.db.incr("escalations.stale_decision")
                self.db.log(phone, by, "resolve:order_approval", f"#{eid} not applied: {stale}")
                return f"⚠️ #{eid} not applied: {stale}. Nothing was charged."
            if order:
                order["items"] = json.loads(order["items"])
            if modify_text is not None and order:
                changes = {i.sku: i.qty for i in parse_items(modify_text, self.db.products())}
                if not changes:
                    return f"#{eid}: I couldn't find any product in \"{modify_text}\". Still waiting for your decision."
                if re.search(r"\b(hata\w*|remove|nikal\w*|hatao)\b", modify_text):
                    changes = {k: 0 for k in changes}
                items = [{**i, "qty": changes.get(i["sku"], i["qty"])} for i in order["items"]]
                items += [{"sku": k, "qty": v} for k, v in changes.items()
                          if k not in {i["sku"] for i in order["items"]} and v > 0]
                # re-price every line from today's price list and re-check stock
                items = [{**i, "price": self.db.product(i["sku"])["price"]} for i in items if i["qty"] > 0]
                if not items:
                    return f"#{eid}: that would leave the order empty. Use reject {eid} instead."
                short = [f"{self._product_label(i['sku'], 'en')} (have {self.db.product(i['sku'])['stock']:g})"
                         for i in items if self.db.product(i["sku"])["stock"] < i["qty"]]
                if short:
                    return f"#{eid}: not enough stock for {', '.join(short)}. Still waiting for your decision."
                new_items = items
        status = "modified" if modify_text is not None else "approved" if approve else "rejected"
        # atomic claim: only one decision can win (duplicate events / two owners tapping at once)
        won = self.db.x("UPDATE escalations SET status=?, resolved_at=?, resolution=? WHERE id=? AND status='open'",
                        (status, time.time(), by, eid))
        if not won:
            self.db.incr("escalations.duplicate_decision")
            return f"#{eid} pehle hi decide ho chuka hai."
        self.db.cancel_jobs(phone, ("escalation_sla",))
        self.db.log(phone, by, f"resolve:{e['kind']}", f"#{eid} {status}")
        self.db.incr(f"escalations.{status}")
        result = f"✅ #{eid} {status}."
        if e["kind"] == "order_approval":
            mode = payload.get("mode", "khata")
            if new_items is not None:
                # the owner changed the order: the customer must agree to the new version before anything happens
                total = round(sum(i["qty"] * i["price"] for i in new_items), 2)
                pre = {"owner_modified": eid, "approved_total": total, "mode": mode}
                if not self.db.n("UPDATE orders SET items=?, total=?, status='draft', fingerprint=?, created_at=?, "
                                 "guardian=? WHERE id=? AND status='pending_approval'",
                                 (json.dumps(new_items), total, order_fingerprint(phone, new_items), time.time(),
                                  json.dumps(pre), order["id"])):
                    return f"⚠️ #{eid}: the order changed while you were deciding. Nothing was charged."
                lines = "\n".join(f"• {self._product_label(i['sku'], lang)} × {i['qty']:g} = {rupees(i['qty'] * i['price'])}"
                                  for i in new_items)
                self.db.log(phone, by, "order:modified", f"#{order['id']} now {rupees(total)}; waiting for the customer")
                self.db.incr("orders.reconfirm_requested")
                self._say(phone, t("owner_modified", lang, lines=lines, total=rupees(total)), "reconfirm",
                          dedupe_key=f"reconfirm:{order['id']}:{eid}")
                result = f"✏️ #{eid} modified → {rupees(total)}. Sent to the customer to confirm; nothing is charged until they say yes."
            elif approve:
                self._say(phone, self._commit_order(phone, lang, order, mode))
            else:
                self.db.n("UPDATE orders SET status='rejected' WHERE id=? AND status='pending_approval'", (order["id"],))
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
        elif e["kind"] == "strategy_change" and approve:
            self.db.set_setting("outreach_strategy", payload["strategy"], by=by)
            if payload.get("params", {}).get("remind_gap_days") is not None:
                self.db.set_setting("remind_gap_days", str(float(payload["params"]["remind_gap_days"])), by=by)
            self.db.log(phone, by, "settings:outreach_strategy", f"{payload['previous']} → {payload['strategy']}"
                        + (f" (reminders ≥{payload['params']['remind_gap_days']:g} days apart)" if payload.get("params", {}).get("remind_gap_days") is not None else ""))
            result = f"✅ #{eid} approved: reorder reminders now use '{payload['strategy']}' (applies from each customer's next order)."
        elif e["kind"] == "payment_mismatch" and approve:
            self._apply_payment(payload["ref"], payload["amount"], payload["txn"])
        return result

    # ================================================================== owner on WhatsApp
    def handle_owner_message(self, text: str, deliver: bool = True) -> dict:
        return self.traced("owner-whatsapp", normalize_phone(self.s.owner_whatsapp), text,
                           lambda: self._handle_owner(text, deliver))

    def _handle_owner(self, text: str, deliver: bool = True) -> dict:
        owner = normalize_phone(self.s.owner_whatsapp)
        self.db.log(owner, "owner", "inbound", text)
        q = self.brain.owner_query(text)
        self.db.log(owner, "ai", f"owner_query:{q.query}", q.model_dump_json())
        if q.query in {"approve", "reject"}:
            reply = self.resolve_escalation(q.ref_id, q.query == "approve")
        elif q.query == "modify":
            reply = self.resolve_escalation(q.ref_id, True, modify_text=q.text)
        elif q.query == "restock":
            items = parse_items(q.text, self.db.products())
            if not items:
                reply = f"'{q.text}' product nahi mila."
            else:
                r = self.restock(items[0].sku, q.ref_id)
                reply = (f"📦 {self.db.product(r['sku'])['name']} stock ab {r['stock']:g}. "
                         f"{r['waitlist_notified']} waiting customers ko bata diya.")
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
            lines = []
            for c in self.db.customers():
                due = [f for f in replenish.forecasts(self.db, c["phone"]) if -2 <= f["due_in_days"] <= 1.5]
                if due:
                    lines.append(f"{c['name']}: " + ", ".join(self._product_label(f["sku"], "en") for f in due[:3]))
            model = replenish.status()["model"]
            reply = ("🛒 Kal tak inko zaroorat hogi (forecast: " + model + "):\n" + "\n".join(lines[:10])) if lines else "Koi nahi."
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
    def ingest_khata(self, data: bytes, media_type: str, deliver: bool = True) -> dict:
        return self.traced("khata-photo", normalize_phone(self.s.owner_whatsapp), f"<{media_type} {len(data)} bytes>",
                           lambda: self._ingest_khata(data, media_type, deliver))

    def _ingest_khata(self, data: bytes, media_type: str, deliver: bool = True) -> dict:
        t0 = time.time()
        page: KhataPage = self.brain.read_khata(data, media_type)
        self.db.log("owner", "ai", "khata:extract", f"{page.engine}: {len(page.rows)} rows in {(time.time() - t0) * 1000:.0f} ms")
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
        if deliver:
            self._owner(msg, "reply")
        return {"intent": "khata_ingest", "reply": msg, "engine": page.engine, "rows": [r.model_dump() for r in page.rows], "confirmed": confirmed,
                "held_for_owner": held, "new_customers": created, "owner_message": msg}

    # ================================================================== payments
    def payment_webhook(self, body: bytes, signature: str | None, provider: str = "simulated",
                        event_id: str | None = None) -> dict:
        """provider='simulated' (Razorpay-format body from the Simulate button) or 'razorpay_test' (real Razorpay)."""
        return self.traced(f"payment-webhook:{provider}", "gateway", body.decode("utf-8", "replace")[:300],
                           lambda: self._payment_webhook(body, signature, provider, event_id))

    def _payment_webhook(self, body: bytes, signature: str | None, provider: str, event_id: str | None) -> dict:
        secret = self.s.razorpay_webhook_secret if provider == "razorpay_test" else self.s.payment_webhook_secret
        ok = verify(body, signature, secret)
        ev = parse_payment_link_paid(body) or {"event": None, "ref": "", "amount": 0.0, "txn": "", "simulated": False}
        if ok and provider == "razorpay_test":
            if ev.get("simulated"):
                ok = False                                     # a simulated body can never confirm a real payment
            elif not self.payments.first_time_event(event_id, provider):
                return {"status": "duplicate", "event_id": event_id}
        if ok and ev["event"] != "payment_link.paid":
            return {"status": "ignored", "event": ev["event"]}
        ref, amount, txn = ev["ref"], float(ev["amount"]), ev["txn"]
        d = self.guardian.check_payment(ref, amount, txn, ok)
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,)) or {}
        if link and d.action != "block" and (link.get("provider") or "simulated") != provider:
            d.add("block", f"link is {link.get('provider')}; a {provider} webhook cannot confirm it")
        phone = link.get("phone", "unknown")
        self.db.log(phone, "guardian", f"payment:{d.action}", f"[{provider}] {ref} {amount} {txn}: {'; '.join(d.reasons)}")
        if d.action == "block":
            return {"status": "rejected", "reasons": d.reasons}
        if d.action == "escalate":
            self._escalate(phone, "payment_mismatch", f"Payment {ref} [{provider}]: {'; '.join(d.reasons)} (txn {txn}). "
                           f"approve {{id}} to accept ₹{amount:.0f}.", {"ref": ref, "amount": amount, "txn": txn})
            return {"status": "held", "reasons": d.reasons}
        self._apply_payment(ref, amount, txn)
        return {"status": "ok", "provider": provider, "balance": self.db.balance(phone)}

    def _apply_payment(self, ref: str, amount: float, txn: str) -> None:
        link = self.db.one("SELECT * FROM payments WHERE ref=?", (ref,))
        phone, lang = link["phone"], self._lang(link["phone"])
        source = link.get("provider") or "simulated"          # 'simulated' or 'razorpay_test', never just 'upi'
        self.db.x("UPDATE payments SET status='paid', paid_at=?, provider_txn=? WHERE ref=?", (time.time(), txn, ref))
        if link["order_id"]:
            order = self.db.one("SELECT * FROM orders WHERE id=?", (link["order_id"],))
            self.db.add_entry(phone, "upi_sale", 0, items=json.loads(order["items"]), ref=txn, source=source,
                              note=f"paid {rupees(amount)}")
            self.db.x("UPDATE orders SET status='paid' WHERE id=?", (order["id"],))
            self.db.schedule(phone, "feedback_request", self.s.secs(hours=24), {"order_id": order["id"]})
        else:
            self.db.add_entry(phone, "payment", -amount, ref=txn, source=source)
        self.db.cancel_jobs(phone, ("pay_reminder",))
        self.db.incr("payments.verified")
        self.db.incr("revenue.collected", amount)
        self.sync_contact(phone, tags=["upi-payer"], stage="paid", summary=f"Paid {rupees(amount)} via UPI ({txn}) [{source}]")
        self._say(phone, t("receipt", lang, amount=rupees(amount), txn=txn, balance=rupees(self.db.balance(phone))), "receipt")

    # ================================================================== FOLLOW-UPS (scheduler)
    def run_due_jobs(self, now: float | None = None) -> list[dict]:
        done = []
        for r in self.retry_outbox(now):
            done.append({"id": r.get("id"), "kind": f"retry:{r.get('kind')}", "phone": r.get("phone"), "outcome": r.get("status")})
        for job in self.db.due_jobs(now):
            fn = getattr(self, f"_job_{job['kind']}", None)
            try:
                outcome = self.traced(f"scheduler:{job['kind']}", job["phone"], job["kind"],
                                      lambda: {"intent": job["kind"], "reply": fn(job) if fn else "unknown job"})["reply"]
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
        lang = self._lang(job["phone"])
        r = self._send(job["phone"], t("pay_reminder", lang, name=self._name(job["phone"]), amount=rupees(link["amount"]),
                                       link=f"{self.s.public_base_url}/pay/{link['ref']}"), "pay_reminder",
                       dedupe_key=f"pay_reminder:{link['ref']}", meta={"followup": True, "pay_ref": link["ref"]})
        return _followup_outcome(r)

    def _job_reorder_nudge(self, job):
        phone = job["phone"]
        p = profile(self.db, phone)
        gap = self.reminder_gap_days() if self.outreach_strategy() == "khatamind" else 0
        window = self.s.secs(days=max((p.cycle_days or 4) * 0.5, 2, gap * 0.99))
        if self.db.one("SELECT 1 x FROM timeline WHERE phone=? AND step='outbound:reorder_nudge' AND ts>=?",
                       (phone, time.time() - window)):
            return "skipped (already nudged this cycle)"
        if not self._outbound_ok(phone, "reorder_nudge", job):
            return "guardian blocked"
        due = (job.get("payload") or {}).get("items") or []
        basket = [{"sku": s} for s in due] or usual_order(self.db, phone, 3)
        if not basket:
            return "no history"
        lang = self._lang(phone)
        items = ", ".join(self._product_label(i["sku"], lang) for i in basket)
        r = self._send(phone, t("reorder_nudge", lang, name=self._name(phone), items=items), "reorder_nudge",
                       dedupe_key=f"job:{job['id']}", meta={"followup": True})
        if r.get("status") == "accepted":
            self.sync_contact(phone, tags=["reorder-due"])
        return _followup_outcome(r)

    def _job_cart_reminder(self, job):
        o = self.db.one("SELECT * FROM orders WHERE id=?", (job["payload"]["order_id"],))
        if not o or o["status"] != "draft":
            return "skipped (order confirmed or cancelled)"
        if self.db.one("SELECT 1 x FROM timeline WHERE phone=? AND step='outbound:cart_reminder' AND ts>=?",
                       (job["phone"], time.time() - self.s.secs(days=1))):
            return "skipped (already reminded today)"
        if not self._outbound_ok(job["phone"], "cart_reminder", job):
            return "guardian held"
        lang = self._lang(job["phone"])
        r = self._send(job["phone"], t("cart_reminder", lang, name=self._name(job["phone"]), total=rupees(o["total"])),
                       "cart_reminder", dedupe_key=f"cart_reminder:{o['id']}", meta={"followup": True})
        if r.get("status") == "accepted":
            self.sync_contact(job["phone"], tags=["cart-abandoned"])
        return _followup_outcome(r)

    def _job_feedback_request(self, job):
        if self.db.one("SELECT 1 x FROM feedback WHERE phone=? AND order_id=?", (job["phone"], job["payload"]["order_id"])):
            return "skipped (already rated)"
        if not self._outbound_ok(job["phone"], "feedback_request", job):
            return "guardian held"
        r = self._send(job["phone"], t("feedback_ask", self._lang(job["phone"]), name=self._name(job["phone"])),
                       "feedback_request", dedupe_key=f"feedback_request:{job['payload']['order_id']}", meta={"followup": True})
        return _followup_outcome(r)

    def restock(self, sku: str, qty: float) -> dict:
        """Owner restocks an item: update stock, then offer it to customers who asked for it (waitlist)."""
        p = self.db.product(sku)
        if not p:
            return {"error": f"unknown sku {sku}"}
        if qty <= 0:
            return {"error": "restock quantity must be positive"}
        self.db.x("UPDATE products SET stock=stock+? WHERE sku=?", (qty, sku))
        self.db.log("owner", "inventory", "restock", f"{sku} +{qty:g}")
        offered = self._offer_restock(sku)
        return {"sku": sku, "stock": self.db.product(sku)["stock"], "waitlist_notified": offered}

    def _offer_restock(self, sku: str) -> int:
        """Waitlist states: waiting → offered (Kipps accepted the message, a draft bill is ready)
        → converted (customer confirmed) | declined (customer said no) | expired (bill not confirmed in a day);
        or not_reached (the message could not be sent) / cancelled (customer turned reminders off).

        Rules: only customers who asked for this item; first come, first served; never offer more units than
        are free (stock minus units already offered and still open); never replace a bill the customer is
        already working on; quiet hours and the message guard still apply; one alert per request."""
        # settle earlier offers whose bill was confirmed elsewhere, replaced by a new bill, or left for a day
        self.db.x("UPDATE waitlist SET status='expired', note='bill not confirmed' WHERE status='offered' AND order_id IN "
                  "(SELECT id FROM orders WHERE status IN ('cancelled','expired') OR (status='draft' AND created_at<?))",
                  (time.time() - PENDING_TTL_S,))
        offered = 0
        held = self.db.one("SELECT COALESCE(SUM(w.qty),0) n FROM waitlist w JOIN orders o ON o.id=w.order_id "
                           "WHERE w.sku=? AND w.status='offered' AND o.status='draft'", (sku,))["n"]
        free = self.db.product(sku)["stock"] - held
        for w in self.db.q("SELECT * FROM waitlist WHERE sku=? AND status='waiting' ORDER BY created_at", (sku,)):
            phone = w["phone"]
            if w["qty"] > free:
                continue                      # a smaller request further down may still fit
            if self.pending_order(phone):
                self.db.log(phone, "inventory", "waitlist:wait", f"{sku}: customer has an open bill; will offer later")
                continue
            d = self.guardian.check_outbound(phone, "restock_alert")
            if d.action == "defer":
                self.db.schedule(phone, "restock_offer", self.s.secs(hours=11), {"sku": sku})
            if d.action != "allow":
                self.db.log(phone, "guardian", f"outbound:restock_alert:{d.action}", "; ".join(d.reasons))
                continue
            lang = self._lang(phone)
            self._draft_order(phone, lang, [{"sku": sku, "qty": w["qty"]}], recommend_extra=False)
            draft = self.pending_order(phone)
            r = self._send(phone, t("restocked", lang, item=self._product_label(sku, lang), qty=f"{w['qty']:g}"),
                           "restock_alert", dedupe_key=f"restock:{w['id']}", meta={"followup": True})
            if r.get("status") in ("accepted", "retrying"):
                self.db.x("UPDATE waitlist SET status='offered', notified_at=?, order_id=? WHERE id=?",
                          (time.time(), draft["id"] if draft else None, w["id"]))
                self.sync_contact(phone, tags=["restock-alert"])
                free -= w["qty"]
                offered += 1
            else:                              # never leave a silent bill the customer doesn't know about
                if draft:
                    self.db.n("UPDATE orders SET status='cancelled' WHERE id=? AND status='draft'", (draft["id"],))
                self.db.x("UPDATE waitlist SET status='not_reached', note=? WHERE id=?",
                          (str(r.get("last_error") or r.get("status"))[:200], w["id"]))
        self.db.incr("waitlist.notified", offered)
        return offered

    def _job_restock_offer(self, job):
        n = self._offer_restock(job["payload"]["sku"])
        return f"offered to {n} customer(s)"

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
        try:
            res = self.kipps.trigger_voice_callback(phone, c.get("name") or "Customer",
                                                    {"language": c.get("language"), "reason": "missed_call_no_whatsapp_reply",
                                                     "shop": self.s.shop_name})
        except Exception as e:   # a failed call is not a follow-up
            self.db.incr("delivery.voice_failed")
            return f"voice callback failed: {str(e)[:120]}"
        if isinstance(res, dict) and res.get("skipped"):
            return f"voice callback not started ({res['skipped']})"
        self.sync_contact(phone, tags=["voice-callback"])
        self.db.incr("followups.voice_callback")
        return "voice callback started"

    def _job_daily_digest(self, job):
        r = self._send(self.s.owner_whatsapp, digest(self.db), "owner_digest", dedupe_key=f"job:{job['id']}",
                       meta={"followup": True})
        self.db.schedule("owner", "daily_digest", self.s.secs(days=1))
        return _followup_outcome(r)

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
        """Consent-gated festival offer. The audience comes from Kipps Contacts (reminder_consent = true,
        filtered server-side); every recipient still passes the Guardian (dispute, frequency cap, quiet hours)."""
        source = "kipps_filter"
        try:
            audience = set(self.kipps.audience("reminder_consent", "equals", "true"))
        except Exception as e:  # Kipps unreachable: fall back to the local consent flag
            log.warning("Kipps audience filter failed (%s); using local consent", e)
            source, audience = "local", {c["phone"] for c in self.db.customers() if c.get("reminder_consent")}
        self.db.log("owner", "kipps", "audience:festival", f"{len(audience)} consented contacts via {source}")
        sent = blocked = 0
        for c in self.db.customers():
            if not c["phone"].startswith("+") or c["phone"] not in audience:
                continue
            d = self.guardian.check_outbound(c["phone"], "festival")
            if d.action != "allow":
                blocked += 1
                continue
            self._say(c["phone"], f"🪔 {title}! {self.s.shop_name}: {offer}", "festival")
            self.sync_contact(c["phone"], tags=["festival-2026"])
            sent += 1
        return {"sent": sent, "skipped_by_guardian": blocked, "audience": len(audience), "audience_source": source}

    def sync_all_contacts(self, include_synthetic: bool | None = None) -> dict:
        """Push every customer to Kipps Contacts (startup / after khata digitisation).

        Synthetic demo customers (source='seed') are pushed only to the offline fake Kipps server, never to a real
        Kipps account, unless SYNC_SEED_CONTACTS=true is set on purpose."""
        if include_synthetic is None:
            include_synthetic = getattr(self.kipps, "fake", None) is not None or \
                os.getenv("SYNC_SEED_CONTACTS", "false").lower() == "true"
        ok = failed = skipped = 0
        for c in self.db.customers():
            if not include_synthetic and c.get("source") == "seed":
                skipped += 1
                continue
            if c["phone"].startswith("+"):
                try:
                    self.sync_contact(c["phone"], source="MANUAL")
                    ok += 1
                except Exception:
                    failed += 1
        return {"synced": ok, "failed": failed, "skipped_synthetic": skipped}

    def bootstrap_schedules(self) -> None:
        for kind in ("daily_digest", "customer_scan"):
            if not self.db.one("SELECT 1 x FROM jobs WHERE kind=? AND status='pending'", (kind,)):
                self.db.schedule("owner", kind, self.s.secs(hours=1))
