"""Plain-language narration of what the agent did, for shop owners, judges and website visitors.

Every timeline row (actor, step, detail) becomes a short sentence, and the decisions get a "why": the facts the
rule or model used. This is built from the structured log only: no model chain-of-thought is stored or shown,
and phone numbers are replaced by the customer's name or masked.
"""
from __future__ import annotations

import json
import re

INTENTS = {
    "order": "place an order", "confirm_khata": "put the bill on udhaar (khata)", "pay_upi": "pay by UPI",
    "balance": "check their udhaar balance", "statement": "see their khata", "dispute": "say an entry is wrong",
    "repeat_order": "repeat a past order", "consent_on": "get reminders", "consent_off": "stop reminders",
    "human": "talk to the owner", "greeting": "say hello", "hear_receipt": "hear their receipt", "unknown": "something unclear",
    "cancel": "cancel the order", "feedback": "give feedback", "restock_alert": "be told when an item is back",
}
OWNER_QUERIES = {"digest": "the daily report", "top_udhaar": "who owes the most", "reorder": "who will reorder soon",
                 "customer": "a customer's khata", "approve": "approve a request", "reject": "reject a request"}
KINDS = {
    "reply": "reply", "owner_alert": "alert to the owner", "welcome": "welcome message", "reorder_nudge": "reorder reminder",
    "pay_reminder": "payment reminder", "festival": "festival offer", "feedback_request": "feedback request",
    "cart_reminder": "reminder about the unconfirmed bill", "escalation_sla": "nudge to the owner if nobody answers",
    "missed_call_followup": "voice call follow-up", "daily_digest": "daily report to the owner",
    "customer_scan": "daily check of who may reorder", "receipt": "payment receipt", "restock": "back-in-stock message", "restock_alert": "back-in-stock message",
    "restock_offer": "back-in-stock offer",
    "order_approval": "order approval", "dispute": "disputed entry", "human": "chat with the owner",
    "khata_correction": "khata correction", "strategy_change": "reminder strategy change", "big_order": "large order",
    "payment_review": "payment check", "reconfirm": "request to confirm the changed order",
    "owner_digest": "daily report",
}
SCHEDULE_WHY = {
    "cart_reminder": "If the bill isn't confirmed, the customer gets one gentle reminder, and only one.",
    "pay_reminder": "An unpaid UPI link gets a single reminder. KhataMind never chases customers repeatedly.",
    "reorder_nudge": "Only sent because this customer agreed to reminders. Guardian rechecks quiet hours and limits first.",
    "escalation_sla": "If the owner hasn't answered in 30 minutes, they get a nudge, so the customer isn't left waiting.",
    "feedback_request": "One message the next day to check the order arrived okay.",
    "missed_call_followup": "If a missed-call customer never writes back, Kipps can call them with a voice agent.",
    "daily_digest": "The owner gets one summary a day instead of many interruptions.",
}
PHONE = re.compile(r"\+?\d{12}|\+?\d{10}")
LANGS = {"hi": "Hindi", "hinglish": "Hinglish", "en": "English", "ta": "Tamil", "mr": "Marathi"}
MODELS = {"median": "usual-gap rule", "gbm": "gradient-boosted model", "lightgcn": "LightGCN graph model",
          "popularity": "popularity", "itemcf": "item similarity"}
RESOLVED = {"order_approval": "order", "dispute": "disputed entry", "human": "chat request", "big_order": "large order",
            "khata_correction": "khata correction", "strategy_change": "strategy change", "payment_review": "payment check"}


def _j(detail):
    try:
        return json.loads(detail) if isinstance(detail, str) and detail[:1] in "[{" else None
    except ValueError:
        return None


def _rs(x) -> str:
    try:
        v = round(float(x))
    except (TypeError, ValueError):
        return str(x)
    return ("−₹" if v < 0 else "₹") + f"{abs(v):,}"


def _secs(s: float) -> str:
    if s < 90:
        return "a minute"
    if s < 5400:
        return f"{round(s / 60)} minutes"
    if s < 36 * 3600:
        h = round(s / 3600)
        return "1 hour" if h == 1 else f"{h} hours"
    d = round(s / 86400)
    return "1 day" if d == 1 else f"{d} days"


def _preview(text: str, n: int = 90) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= n else line[: n - 1] + "…"


class Narrator:
    def __init__(self, names: dict[str, str] | None = None, products: dict[str, str] | None = None,
                 owner_phone: str = ""):
        self.names, self.products, self.owner = names or {}, products or {}, owner_phone

    @classmethod
    def from_db(cls, db, owner_phone: str = "") -> "Narrator":
        return cls({c["phone"]: c["name"] for c in db.customers() if c.get("name")},
                   {p["sku"]: p["name"] for p in db.products()}, owner_phone)

    # ------------------------------------------------------------------ helpers
    def who(self, phone: str | None) -> str:
        if not phone:
            return "Someone"
        if phone == self.owner:
            return "The owner"
        n = self.names.get(phone)
        if n and n.strip().lower() not in ("customer", "unknown"):
            return n.split()[0]
        return (phone[:3] + "•••••" + phone[-4:] if len(phone) > 8 else phone)

    def hide_phones(self, text: str) -> str:
        def sub(m):
            p = m.group(0)
            p2 = p if p.startswith("+") else "+" + p
            if p2 in self.names:
                return self.names[p2].split()[0]
            return p[:3] + "•••••" + p[-4:]
        text = re.sub(r"\s*\(\+?\d{10,12}\)", "", str(text or ""))
        text = PHONE.sub(sub, text)
        if self.products:
            text = re.sub(r"\b[A-Z][A-Z0-9]{2,}\b", lambda m: self.products.get(m.group(0), m.group(0)), text)
        return text

    def item(self, sku: str) -> str:
        return self.products.get(sku, sku)

    def items(self, items: list) -> str:
        parts = []
        for it in items or []:
            q = it.get("qty", 1)
            q = int(q) if float(q).is_integer() else q
            parts.append(f"{q} × {self.item(it.get('sku', '?'))}")
        return ", ".join(parts)

    # ------------------------------------------------------------------ one event
    def event(self, actor: str, step: str, detail, phone: str | None = None) -> dict:
        d = "" if detail is None else str(detail)
        name = self.who(phone)
        head, _, rest = step.partition(":")
        out = {"icon": "•", "text": f"{step.replace('_', ' ').replace(':', ' ')}", "why": "", "tone": "info",
               "minor": False}
        J = _j(d)
        if J is None:
            d = self.hide_phones(d)   # before any preview cuts a number in half

        def say(icon, text, why="", tone="info", minor=False):
            out.update(icon=icon, text=self.hide_phones(text), why=self.hide_phones(why), tone=tone, minor=minor)
            return out

        if actor in ("customer", "owner") and step == "inbound":
            return say("💬", f'{name} wrote: “{_preview(d, 80)}”')
        if step == "missed_call":
            return say("📞", f"{name} gave a missed call to the shop.",
                       "A missed call costs the customer nothing, so it starts an order for people who don't like typing.")
        if step == "consent":
            on = "on" in d
            return say("✅" if on else "🔕", f"{name} {'agreed to' if on else 'turned off'} reminders.",
                       "Reminders and offers only go to customers who said yes. “STOP” turns them off in any language.")
        if step == "context" and J:
            fav = ", ".join(self.item(s) for s in (J.get("favourites") or [])[:3])
            bal = J.get("balance")
            return say("🧠", f"Looked up {name}'s khata: udhaar {_rs(bal)}" + (f", usually buys {fav}." if fav else "."),
                       "So the reply is in the customer's language and uses their real balance and usual items.",
                       minor=True)
        if head == "understand":
            intent = rest or (J or {}).get("intent", "")
            what = INTENTS.get(intent, intent.replace("_", " "))
            its = self.items((J or {}).get("items") or [])
            lang = (J or {}).get("language", "")
            eng = (J or {}).get("engine", "rules")
            text = f"Understood: {name} wants to {what}" + (f": {its}." if its else ".")
            return say("🗣️", text, f"Language: {LANGS.get(lang, lang or 'auto')}. Read by the {'Claude' if str(eng).startswith('claude') else 'rule-based'} "
                       "language layer, which only picks the intent and items. Prices and balances always come from the khata.")
        if step == "ai:fallback" or (actor == "ai" and step == "fallback"):
            return say("🔁", "Claude didn't answer in time, so the rule-based engine handled this message.",
                       f"{_preview(d, 120)}. The customer is never kept waiting on the AI; the rules cover every intent.",
                       tone="warn")
        if head == "tool":
            return say("🧭", "Picked the right action for this request.", minor=True)
        if step == "rec:discover" and J:
            return say("✨", f"Suggested something new: {self.item(J.get('sku', ''))}.",
                       f"{J.get('explain', '')[:1].upper() + J.get('explain', '')[1:]}. Model: {MODELS.get(J.get('model', ''), J.get('model', ''))}, trained on synthetic baskets.")
        if step == "forecast:reorder" and isinstance(J, list) and J:
            f = J[0]
            lo, hi = (f.get("interval80_days") or [None, None])[:2]
            due = f.get("due_in_days")
            return say("📈", f"Predicted {name} may need {self.item(f.get('sku', ''))} again in about {round(due) if due is not None else '?'} day(s).",
                       f"Last bought {f.get('last_bought_days_ago')} days ago; usually every ~{f.get('predicted_gap_days')} days"
                       + (f" (likely {lo}–{hi} days)" if lo is not None else "") + f". Model: {MODELS.get(f.get('model'), f.get('model'))}.")
        if step == "basket:plan" and J:
            return say("🧺", f"Rebuilt a past order for {name}: {_rs(J.get('total'))}.",
                       "Built from the customer's own past orders, with any changes they asked for.")
        if head == "khata":
            return say("📸", "Read a handwritten khata page." if rest == "extract" else f"Read a khata line: {_preview(d, 70)}",
                       "Every line read from a photo waits for the owner's confirmation before it counts.")
        if head == "owner_query":
            return say("📊", f"The owner asked for {OWNER_QUERIES.get(rest, rest.replace('_', ' '))}.", minor=False)
        if head == "undelivered":
            kind = KINDS.get(rest, rest.replace("_", " "))
            failed = d.startswith("failed")
            return say("📭", f"Couldn't send {name} the {kind}" + (" after several tries." if failed else f": {_preview(re.sub(r'^not sent: ', '', d), 90)}."),
                       ("A message only counts as sent once Kipps accepts it. It was retried 4 times, 2, 4 and 8 minutes "
                        "apart, and is not counted as a follow-up." if failed else
                        "Deliberately not sent (for example the send limit that protects Kipps credits), so it is not "
                        "counted as a follow-up."), tone="bad" if failed else "warn")
        if step == "order:modified":
            m = re.search(r"now (₹[\d.,]+)", d)
            return say("✏️", f"The owner changed {name}'s order{f' (new total {m.group(1)})' if m else ''}. Waiting for {name} to say yes.",
                       "Nothing is charged or taken from stock until the customer agrees to the changed order.", tone="warn")
        if step == "order:stale":
            return say("🔁", "Ignored a repeat confirmation. Nothing was charged twice.",
                       "Each order can be committed exactly once, even if two confirmations arrive together.", minor=True)
        if step == "order:stock_short":
            return say("📦", f"Stopped {name}'s order: an item ran out in the meantime. Nothing was charged.",
                       "Stock is checked again at the moment of confirming, so the shop never sells what it doesn't have.",
                       tone="warn")
        if step == "order:draft":
            m = re.search(r"#(\d+) ₹([\d.,]+)", d)
            return say("🧾", f"Made bill #{m.group(1)} for ₹{m.group(2)} and sent it to {name}." if m else "Made a bill.",
                       "Prices come from the shop's price list, never from the AI.")
        if step.startswith("ledger:"):
            m = re.search(r"₹([\d.,]+) new balance ₹([\d.,-]+)", d)
            return say("📒", f"Wrote ₹{m.group(1)} on {name}'s khata. Udhaar is now ₹{m.group(2)}." if m else f"Updated {name}'s khata.",
                       "The customer chose udhaar and the Guardian's checks passed.", tone="good")
        if step == "new_customer":
            return say("👋", f"New customer {name} added.", "Saved in the khata and in Kipps Contacts.")
        if step == "voice:reply":
            return say("🔊", f"Sent the reply as a voice note.", "The Kipps agent speaks the reply in the customer's language.")
        if head == "outbound" and actor != "guardian":
            if rest == "owner_alert":
                return say("📤", f"Alerted the owner on WhatsApp: “{_preview(d, 70)}”")
            if rest == "reply":
                return say("📤", f"Replied to {name} on WhatsApp: “{_preview(d, 70)}”")
            return say("📤", f"Sent {name} a {KINDS.get(rest, rest.replace('_', ' '))} on WhatsApp: “{_preview(d, 70)}”")
        if actor == "guardian":
            if head == "order":
                if rest == "allow" and "owner already approved" in d:
                    return say("🛡️", "The owner had already approved this exact order.",
                               "Same items, same total, same payment mode as the owner approved, so it isn't asked twice.",
                               tone="good", minor=True)
                if rest == "allow":
                    return say("🛡️", "Safety check passed.", "Checked the credit limit, duplicate orders and unusually large orders.",
                               tone="good", minor=True)
                verb = "Held the order for the owner" if rest == "escalate" else "Blocked the order"
                return say("🛡️", f"{verb}.", f"{d}. Credit decisions belong to the owner, so the agent asks instead of deciding.",
                           tone="warn")
            if head == "escalate":
                if rest == "human":
                    return say("🙋", f"Asked the owner to take over {name}'s chat.", _preview(re.sub(r"^#\d+ ", "", d), 220), tone="warn")
                return say("🙋", f"Asked the owner to decide on the {RESOLVED.get(rest, rest.replace('_', ' '))}.",
                           _preview(re.sub(r"^#\d+ ", "", d), 220), tone="warn")
            if head == "outbound":
                kind, _, action = rest.partition(":")
                if action == "allow":
                    return say("🛡️", f"Allowed a {KINDS.get(kind, kind)}.", d, tone="good", minor=True)
                return say("🛑", f"Stopped a {KINDS.get(kind, kind.replace('_', ' '))} from going out.",
                           f"{d}. This protects customers from too many messages.", tone="warn")
            if head == "payment":
                return say("💳", f"Payment check: {rest}.", d, tone="good" if rest == "allow" else "warn")
        if actor == "kipps":
            if step == "save:contact" and J:
                tags = [t for t in (J.get("tags") or [])]
                return say("📇", f"Updated {name} in Kipps Contacts (udhaar {_rs(J.get('udhaar_balance'))}, limit {_rs(J.get('credit_limit'))})"
                           + (f", tagged {', '.join(tags)}." if tags else "."),
                           "Keeps Kipps in sync so the WhatsApp agent and campaigns see the latest khata.", minor=not tags)
            if step == "assign:owner":
                return say("📇", f"Handed {name}'s chat to the owner in Kipps.", "The customer asked for a person.")
            if step == "audience:festival":
                return say("📇", f"Found {d.split(' ')[0]} customers who agreed to offers.", "Filtered in Kipps Contacts by consent.")
            if head == "error":
                return say("⚠️", "Kipps sent a request without the customer's number.", d, tone="bad")
        if actor == "scheduler":
            if head == "schedule":
                m = re.match(r"in (\d+)s", d)
                when = f" in {_secs(float(m.group(1)))}" if m else ""
                return say("⏰", f"Planned a {KINDS.get(rest, rest.replace('_', ' '))}{when}.", SCHEDULE_WHY.get(rest, ""))
            if head == "job":
                return say("⏰", f"{KINDS.get(rest, rest.replace('_', ' ')).capitalize()}: {d}.", SCHEDULE_WHY.get(rest, ""))
            if step == "reorder:off":
                return say("⏰", f"No reorder reminder for {name}.", d)
        if head == "resolve" and "not applied" in d:
            return say("⌛", f"The owner's decision on the {RESOLVED.get(rest, rest.replace('_', ' '))} came too late and was not applied.",
                       _preview(re.sub(r"^#\d+ not applied: ", "", d), 160) + ". Nothing was charged.", tone="warn")
        if head == "resolve" and "modified" in d:
            return say("✏️", "The owner changed the order.", "The customer is asked to confirm the new version first.", tone="warn")
        if head == "resolve":
            ok = "approved" in d
            return say("✅" if ok else "✋", f"The owner {'approved' if ok else 'rejected'} the {RESOLVED.get(rest, rest.replace('_', ' '))}.",
                       "The owner has the final say on credit and khata changes.", tone="good" if ok else "warn")
        if step == "propose:strategy_change":
            return say("🧪", "Proposed a new reminder strategy to the owner.", _preview(d, 200), tone="warn")
        if step.startswith("settings:"):
            return say("⚙️", f"Reminder strategy is now “{d}”.", "Changed only after the owner approved it.")
        if actor == "inventory":
            return say("📦", "Restocked an item." if step == "restock" else f"{name} will be told when the item is back.", d)
        if actor == "payments":
            return say("💳", "Created a Razorpay test payment link." if rest == "link" else "Razorpay link failed; used the simulated link.", d,
                       tone="info" if rest == "link" else "warn")
        if step == "error":
            return say("⚠️", "Something went wrong. It was logged for review.", tone="bad")
        return say("•", f"{step.replace('_', ' ')}: {_preview(d, 80)}".rstrip(": "))

    # ------------------------------------------------------------------ one conversation turn
    def story(self, steps: list[dict], phone: str | None, intent: str = "") -> str:
        """One line: who asked for what, and how it ended."""
        name = self.who(phone)
        if intent in KINDS and intent not in INTENTS:   # a scheduled follow-up, not a customer request
            blocked = any(st.get("actor") == "guardian" and str(st.get("step", "")).endswith(":block") for st in steps)
            return f"Planned follow-up for {name}: {KINDS[intent]} → {'stopped by the Guardian' if blocked else 'done'}."
        asked = INTENTS.get(intent, OWNER_QUERIES.get(intent.split(":")[-1], intent.replace("_", " ")))
        outcome = ""
        for st in steps:
            a, s = st.get("actor"), st.get("step", "")
            if a == "guardian" and s in ("order:escalate", "order:block"):
                outcome = "held for the owner's approval" if s.endswith("escalate") else "blocked by the Guardian"
            elif a == "guardian" and s.startswith("escalate:") and not outcome:
                outcome = "sent to the owner to decide"
            elif s.startswith("ledger:") and not outcome:
                outcome = "written on the khata"
            elif s == "order:modified":
                outcome = "changed by the owner, waiting for the customer to confirm"
            elif s == "order:stock_short":
                outcome = "not placed: an item ran out, nothing charged"
            elif s.startswith("undelivered:") and not outcome:
                outcome = "the WhatsApp message could not be delivered"
            elif s == "order:draft" and not outcome:
                outcome = "bill sent"
            elif s.startswith("resolve:"):
                outcome = "owner decided"
        if not asked:
            return f"{name}: {outcome or 'handled'}"
        return f"{name} wanted to {asked}" + (f" → {outcome}." if outcome else " → answered.")

    def steps(self, rows: list[dict], phone: str | None = None) -> list[dict]:
        return [{**r, **self.event(r.get("actor", ""), r.get("step", ""), r.get("detail"), r.get("phone") or phone)}
                for r in rows]
