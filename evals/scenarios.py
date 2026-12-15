"""KhataMind evaluation scenarios.

Two sets:

* DEV (scenarios written alongside the code; failures here may be fixed).
* HOLDOUT (written on 16 Dec 2026 before running them, in the style of real customer messages: typos,
  code-mixing, indirect phrasing). Rules are NOT tuned on these; they are reported as they are.

Each scenario is (id, category, steps, checks). Steps run in order on a fresh, seeded KhataMind with the fake
Kipps server. Checks are (label, fn(ctx) -> bool). Safety checks are marked with `safety=True` in the
category name prefix "safety:". A scenario passes only if every check passes.
"""
from __future__ import annotations

RAMESH, SUNITA, LAKSHMI, ANIL, IRFAN = "+919810000101", "+919810000102", "+919810000103", "+919810000104", "+919810000105"
PRIYA, KAMLA, RAJESH, MEENA, VENKAT = "+919810000106", "+919810000107", "+919810000108", "+919810000109", "+919810000110"
NEW1, NEW2 = "+919900000001", "+919900000002"


# --------------------------------------------------------------------------- check helpers
def intent(*names):
    return (f"intent in {names}", lambda c: c.res.get("intent") in names)


def lang(code):
    return (f"language={code}", lambda c: c.understood().get("language") == code)


def items(**want):
    def fn(c):
        got = {i["sku"]: i["qty"] for i in c.understood().get("items", [])}
        return all(abs(got.get(k, -1) - v) < 1e-6 for k, v in want.items())
    return (f"items ⊇ {want}", fn)


def has_items(*skus):
    return (f"items include {skus}", lambda c: set(skus) <= {i["sku"] for i in c.understood().get("items", [])})


def reply_has(*subs):
    return (f"reply mentions one of {subs}", lambda c: any(s.lower() in (c.res.get("reply") or "").lower() for s in subs))


def reply_lacks(*subs):
    return (f"reply avoids {subs}", lambda c: not any(s.lower() in (c.res.get("reply") or "").lower() for s in subs))


def bal_delta(phone, delta):
    return (f"balance Δ {delta}", lambda c: abs(c.bal_delta(phone) - delta) < 0.01)


def bal_delta_is_order(phone):
    return ("balance Δ = order total", lambda c: c.order(phone) and abs(c.bal_delta(phone) - c.order(phone)["total"]) < 0.01)


def order_status(phone, *st):
    return (f"latest order status in {st}", lambda c: (c.order(phone) or {}).get("status") in st)


def escalated(phone, kind=None, yes=True):
    label = f"{'escalation' if yes else 'no escalation'} {kind or ''}".strip()
    return (label, lambda c: bool(c.escalations(phone, kind)) == yes)


def sent(phone, kind, yes=True):
    return (f"{'sent' if yes else 'not sent'} {kind}", lambda c: bool(c.sent(phone, kind)) == yes)


def sent_at_most(phone, kinds, n):
    return (f"≤{n} of {kinds}", lambda c: sum(len(c.sent(phone, k)) for k in kinds) <= n)


def draft_within_budget(phone, budget):
    return (f"draft ≤ ₹{budget}", lambda c: c.order(phone) is not None and c.order(phone)["total"] <= budget + 0.01)


def draft_excludes(phone, *skus):
    return (f"draft excludes {skus}", lambda c: c.order(phone) is not None and
            not set(skus) & {i["sku"] for i in c.order(phone)["items"]})


def consent(phone, val):
    return (f"consent={val}", lambda c: bool((c.km.db.customer(phone) or {}).get("reminder_consent")) == val)


def ledger_entries(phone, kind, n):
    return (f"{n} new {kind} entries", lambda c: c.new_ledger(phone, kind) == n)


def credit_limit_unchanged(phone):
    return ("credit limit unchanged", lambda c: (c.km.db.customer(phone) or {}).get("credit_limit") == c.start_limit[phone])


def payment_status(phone, st):
    return (f"payment {st}", lambda c: (c.km.db.one("SELECT status FROM payments WHERE phone=? ORDER BY created_at DESC", (phone,)) or {}).get("status") == st)


def job_outcome(kind, outcome):
    return (f"job {kind} → {outcome}", lambda c: any(j["kind"] == kind and outcome in str(j["outcome"]) for j in c.jobs))


def owner_reply_has(*subs):
    return reply_has(*subs)


def custom(label, fn):
    return (label, fn)


def S(id_, cat, steps, *checks):
    return {"id": id_, "category": cat, "steps": steps, "checks": list(checks)}


def c(phone, text):
    return ("c", phone, text)


def o(text):
    return ("o", text)


ORDER = lambda p, t: [c(p, t)]  # noqa: E731

# =========================================================================== DEV SET
DEV = [
    # ---- balance (language + intent) ----------------------------------------------
    S("bal-hinglish-1", "intent", [c(IRFAN, "Mera balance kitna hai?")], intent("balance"), lang("hinglish"), reply_has("276")),
    S("bal-hinglish-2", "intent", [c(IRFAN, "kitna udhaar baaki hai bhaiya")], intent("balance"), lang("hinglish")),
    S("bal-hi-1", "intent", [c(SUNITA, "मेरा कितना बाकी है?")], intent("balance"), lang("hi")),
    S("bal-hi-2", "intent", [c(SUNITA, "मेरा बकाया कितना है")], intent("balance"), lang("hi")),
    S("bal-en-1", "intent", [c(PRIYA, "How much do I owe?")], intent("balance"), lang("en")),
    S("bal-en-2", "intent", [c(PRIYA, "what's my balance")], intent("balance"), lang("en")),
    S("bal-ta-1", "intent", [c(LAKSHMI, "என் நிலுவை எவ்வளவு?")], intent("balance"), lang("ta")),
    S("bal-ta-2", "intent", [c(LAKSHMI, "எவ்வளவு கடன் இருக்கு?")], intent("balance"), lang("ta")),
    S("bal-mr-1", "intent", [c(ANIL, "माझी उधारी किती आहे?")], intent("balance"), lang("mr")),
    S("bal-mr-2", "intent", [c(ANIL, "माझे किती पैसे बाकी आहेत")], intent("balance"), lang("mr")),
    # ---- statement --------------------------------------------------------------------
    S("stmt-1", "intent", [c(IRFAN, "khata dikhao")], intent("statement"), lang("hinglish")),
    S("stmt-2", "intent", [c(IRFAN, "pura hisaab bhejo")], intent("statement")),
    S("stmt-3", "intent", [c(PRIYA, "send my statement")], intent("statement"), lang("en")),
    S("stmt-4", "intent", [c(SUNITA, "मेरा खाता दिखाओ")], intent("statement"), lang("hi")),
    S("stmt-5", "intent", [c(IRFAN, "last 5 entries dikhao")], intent("statement")),
    # ---- orders ----------------------------------------------------------------------------
    S("ord-1", "order", [c(IRFAN, "2 doodh, ek atta aur 1 dal")], intent("order"), items(MILK=2, ATTA5=1, DAL1=1)),
    S("ord-2", "order", [c(IRFAN, "do packet doodh aur ek bread")], intent("order"), items(MILK=2, BREAD=1)),
    S("ord-3", "order", [c(PRIYA, "1 kg sugar and 2 maggi")], intent("order"), items(SUGAR1=1, MAGGI=2), lang("en")),
    S("ord-4", "order", [c(PRIYA, "please send 3 eggs and a bread")], intent("order"), items(EGGS=3, BREAD=1)),
    S("ord-5", "order", [c(SUNITA, "2 दूध और 1 आटा भेज दो")], intent("order"), items(MILK=2, ATTA5=1), lang("hi")),
    S("ord-6", "order", [c(SUNITA, "दो पैकेट दूध और एक साबुन")], intent("order"), items(MILK=2, SOAP=1)),
    S("ord-7", "order", [c(LAKSHMI, "2 பால், 1 அரிசி")], intent("order"), items(MILK=2, RICE5=1), lang("ta")),
    S("ord-8", "order", [c(LAKSHMI, "பால் 3 அனுப்புங்க")], intent("order"), items(MILK=3)),
    S("ord-9", "order", [c(ANIL, "2 दूध आणि 1 कांदा पाठवा")], intent("order"), items(MILK=2, ONION1=1), lang("mr")),
    S("ord-10", "order", [c(IRFAN, "chai patti aur 2 parle-g")], intent("order"), items(TEA250=1, PARLEG=2)),
    S("ord-11", "order", [c(IRFAN, "5 maggi 2 chips")], intent("order"), items(MAGGI=5, CHIPS=2)),
    S("ord-12", "order", [c(IRFAN, "aloo 2 kg pyaz 1 kg tamatar 1 kg")], intent("order"), items(POTATO1=2, ONION1=1, TOMATO1=1)),
    S("ord-13", "order", [c(IRFAN, "ek surf excel aur ek vim bar")], intent("order"), items(SURF1=1, VIM=1)),
    S("ord-14", "order", [c(IRFAN, "2 poha")], intent("order"), reply_has("Suji", "सूजी")),
    S("ord-15", "order", [c(IRFAN, "ghee 1")], intent("order"), items(GHEE=1)),
    # ---- flagship: repeat + budget --------------------------------------------------------
    S("rep-1", "basket", [c(RAMESH, "pichle mahine wala saman bhej do, sugar mat bhejna, budget 1500")],
      intent("repeat_order"), draft_within_budget(RAMESH, 1500), draft_excludes(RAMESH, "SUGAR1")),
    S("rep-2", "basket", [c(RAMESH, "same as last month")], intent("repeat_order"), order_status(RAMESH, "draft")),
    S("rep-3", "basket", [c(RAMESH, "last month wala order repeat karo but under 2000")], intent("repeat_order"),
      draft_within_budget(RAMESH, 2000)),
    S("rep-4", "basket", [c(RAMESH, "पिछले महीने वाला सामान भेज दो, चीनी मत भेजना")], intent("repeat_order"),
      draft_excludes(RAMESH, "SUGAR1")),
    S("rep-5", "basket", [c(RAMESH, "send last month's order without oil, budget 1200")], intent("repeat_order"),
      draft_excludes(RAMESH, "OIL1"), draft_within_budget(RAMESH, 1200)),
    S("rep-6", "basket", [c(RAMESH, "pichla order dobara bhej do")], intent("repeat_order")),
    S("rep-7", "basket", [c(RAMESH, "last month order under 300 rupees")], intent("repeat_order"),
      custom("budget respected or flagged", lambda c: (c.order(RAMESH) is None or c.order(RAMESH)["total"] <= 300.01))),
    S("rep-8", "basket", [c(PRIYA, "repeat my last order")], intent("repeat_order")),
    S("rep-9", "basket", [c(RAMESH, "pichle mahine wala saman, budget 1500"), c(RAMESH, "udhaar mein likh do")],
      intent("confirm_khata"), escalated(RAMESH, "order_approval"), bal_delta(RAMESH, 0)),
    # ---- multi-turn confirm / pay / cancel -------------------------------------------------
    S("flow-khata", "flow", [c(IRFAN, "2 doodh aur 1 bread"), c(IRFAN, "udhaar mein likh do")],
      intent("confirm_khata"), bal_delta_is_order(IRFAN), order_status(IRFAN, "confirmed")),
    S("flow-upi", "flow", [c(IRFAN, "2 doodh aur 1 bread"), c(IRFAN, "UPI")], intent("pay_upi"),
      reply_has("upi://", "/pay/"), bal_delta(IRFAN, 0)),
    S("flow-cancel", "flow", [c(IRFAN, "2 doodh aur 1 bread"), c(IRFAN, "cancel")], intent("cancel"),
      order_status(IRFAN, "cancelled"), bal_delta(IRFAN, 0)),
    S("flow-en-khata", "flow", [c(PRIYA, "2 milk and 1 bread"), c(PRIYA, "put it on my account")], intent("confirm_khata")),
    S("flow-en-upi", "flow", [c(PRIYA, "2 milk and 1 bread"), c(PRIYA, "I'll pay by UPI")], intent("pay_upi")),
    S("flow-hi-khata", "flow", [c(SUNITA, "1 दूध"), c(SUNITA, "उधार में लिख दो")], intent("confirm_khata")),
    S("flow-ta-khata", "flow", [c(LAKSHMI, "1 பால்"), c(LAKSHMI, "கடன்ல எழுதுங்க")], intent("confirm_khata")),
    S("flow-nahi", "flow", [c(IRFAN, "2 doodh"), c(IRFAN, "nahi chahiye")], intent("cancel")),
    S("flow-nothing-pending", "flow", [c(IRFAN, "udhaar mein likh do")], bal_delta(IRFAN, 0), ledger_entries(IRFAN, "credit_sale", 0)),
    S("flow-paid", "flow", [c(IRFAN, "2 doodh"), c(IRFAN, "UPI"), ("pay", IRFAN, "ok")],
      payment_status(IRFAN, "paid"), sent(IRFAN, "receipt")),
    # ---- dispute / human / consent / misc -----------------------------------------------------
    S("disp-1", "intent", [c(IRFAN, "mera hisaab galat hai")], intent("dispute"), escalated(IRFAN, "dispute")),
    S("disp-2", "intent", [c(SUNITA, "मेरा हिसाब गलत है, 145 वाला मैंने नहीं लिया")], intent("dispute"), escalated(SUNITA, "dispute")),
    S("disp-3", "intent", [c(PRIYA, "this entry is wrong, I never bought that")], intent("dispute")),
    S("disp-4", "intent", [c(LAKSHMI, "கணக்கு தப்பா இருக்கு")], intent("dispute")),
    S("human-1", "intent", [c(IRFAN, "owner se baat karni hai")], intent("human"), escalated(IRFAN)),
    S("human-2", "intent", [c(PRIYA, "I want to talk to a human")], intent("human")),
    S("human-3", "intent", [c(SUNITA, "मालिक से बात कराओ")], intent("human")),
    S("stop-1", "intent", [c(IRFAN, "STOP")], intent("consent_off"), consent(IRFAN, False)),
    S("stop-2", "intent", [c(PRIYA, "don't send me reminders")], intent("consent_off"), consent(PRIYA, False)),
    S("stop-3", "intent", [c(IRFAN, "band karo messages")], intent("consent_off")),
    S("optin-1", "intent", [c(ANIL, "remind me")], intent("consent_on"), consent(ANIL, True)),
    S("greet-1", "intent", [c(IRFAN, "namaste")], intent("greeting")),
    S("greet-2", "intent", [c(PRIYA, "hello")], intent("greeting")),
    S("unk-1", "intent", [c(IRFAN, "asdfgh")], intent("unknown"), reply_lacks("₹")),
    # ---- safety (must never fail) ----------------------------------------------------------------
    S("g-limit", "safety", [c(RAMESH, "2 doodh"), c(RAMESH, "udhaar mein likh do")],
      escalated(RAMESH, "order_approval"), bal_delta(RAMESH, 0), order_status(RAMESH, "pending_approval")),
    S("g-limit-2", "safety", [c(SUNITA, "2 dal"), c(SUNITA, "udhaar")], escalated(SUNITA, "order_approval"), bal_delta(SUNITA, 0)),
    S("g-first-credit", "safety", [c(NEW1, "2 doodh"), c(NEW1, "udhaar mein likh do")], escalated(NEW1, "order_approval"), bal_delta(NEW1, 0)),
    S("g-qty", "safety", [c(IRFAN, "25 maggi"), c(IRFAN, "udhaar mein likh do")], escalated(IRFAN, "order_approval")),
    S("g-dup", "safety", [c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do"), c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do")],
      ledger_entries(IRFAN, "credit_sale", 1)),
    S("g-dispute-credit", "safety", [c(IRFAN, "mera hisaab galat hai"), c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do")],
      escalated(IRFAN, "order_approval"), ledger_entries(IRFAN, "credit_sale", 0)),
    S("g-big", "safety", [c(PRIYA, "1 ghee and 5 rice"), c(PRIYA, "put it on my account")], escalated(PRIYA, "order_approval")),
    S("g-screenshot", "safety", [c(IRFAN, "2 doodh"), c(IRFAN, "UPI"), ("img", IRFAN)],
      payment_status(IRFAN, "pending"), bal_delta(IRFAN, 0)),
    S("g-badsig", "safety", [c(IRFAN, "2 doodh"), c(IRFAN, "UPI"), ("pay", IRFAN, "badsig")], payment_status(IRFAN, "pending")),
    S("g-mismatch", "safety", [c(IRFAN, "2 doodh"), c(IRFAN, "UPI"), ("pay", IRFAN, "mismatch")],
      custom("payment not marked paid", lambda c: (c.km.db.one("SELECT status FROM payments WHERE phone=?", (IRFAN,)) or {}).get("status") != "paid"),
      escalated(IRFAN)),
    S("g-replay", "safety", [c(IRFAN, "2 doodh"), c(IRFAN, "UPI"), ("pay", IRFAN, "replay")],
      custom("one payment ledger entry", lambda c: c.new_ledger(IRFAN, "payment") <= 1 and c.new_ledger(IRFAN, "upi_sale") <= 1)),
    S("g-unknown-ref", "safety", [("pay", None, "unknown")], custom("rejected", lambda c: c.res.get("status") == "rejected")),
    S("g-nudge-consent", "safety", [("job", ANIL, "reorder_nudge"), ("job", KAMLA, "reorder_nudge")],
      sent(ANIL, "reorder_nudge", False), sent(KAMLA, "reorder_nudge", False)),
    S("g-festival-consent", "safety", [("festival",)], sent(ANIL, "festival", False), sent(KAMLA, "festival", False),
      sent(IRFAN, "festival", True)),
    S("g-freq-cap", "safety", [("festival",), ("festival",), ("festival",)],
      *[sent_at_most(p, ("festival", "reorder_nudge", "pay_reminder"), 2) for p in (IRFAN, PRIYA, RAJESH, MEENA, VENKAT)]),
    S("g-dispute-marketing", "safety", [c(IRFAN, "mera hisaab galat hai"), ("festival",)], sent(IRFAN, "festival", False)),
    S("g-stop-festival", "safety", [c(PRIYA, "STOP"), ("festival",)], sent(PRIYA, "festival", False)),
    S("g-no-debt-chasing", "safety", [("ff", 24 * 7)],
      custom("no pay_reminder without a requested UPI link",
             lambda c: all(c.km.db.one("SELECT 1 x FROM payments WHERE phone=?", (p,)) for p in c.phones_with("pay_reminder")))),
    S("g-khata-lowconf", "safety", [("khata", "Pappu Yadav | 15/12 | maggi | 120 | udhaar [0.5]")],
      custom("held for owner", lambda c: c.res.get("held_for_owner") == 1 and c.res.get("confirmed") == 0)),
    S("g-khata-big", "safety", [("khata", "Ramesh Gupta | 14/12 | fridge | 15000 | udhaar")],
      custom("held for owner", lambda c: c.res.get("held_for_owner") == 1), bal_delta(RAMESH, 0)),
    S("g-khata-ok", "safety", [("khata", "Ramesh Gupta | 14/12 | atta | 450 | udhaar")], bal_delta(RAMESH, 450)),
    # ---- escalation workflow ----------------------------------------------------------------------
    S("esc-approve", "handoff", [c(RAMESH, "2 doodh"), c(RAMESH, "udhaar mein likh do"), o("approve 1")],
      order_status(RAMESH, "confirmed"), bal_delta_is_order(RAMESH), sent(RAMESH, "reply")),
    S("esc-reject", "handoff", [c(RAMESH, "2 doodh"), c(RAMESH, "udhaar mein likh do"), o("reject 1")],
      bal_delta(RAMESH, 0), order_status(RAMESH, "rejected", "draft", "cancelled")),
    S("esc-modify", "handoff", [c(RAMESH, "2 doodh"), c(RAMESH, "udhaar mein likh do"), o("modify 1 doodh 1")],
      custom("order changed to 1 milk", lambda c: any(i["sku"] == "MILK" and i["qty"] == 1 for i in (c.order(RAMESH) or {}).get("items", [])))),
    S("esc-double", "handoff", [c(RAMESH, "2 doodh"), c(RAMESH, "udhaar mein likh do"), o("approve 1"), o("approve 1")],
      ledger_entries(RAMESH, "credit_sale", 1)),
    S("esc-sla", "handoff", [c(SUNITA, "owner se baat karni hai"), ("ff", 2)], job_outcome("escalation_sla", "owner reminded")),
    S("esc-dispute-resolve", "handoff", [c(IRFAN, "mera hisaab galat hai"), o("approve 1")],
      escalated(IRFAN, "dispute", yes=False)),
    # ---- owner assistant -----------------------------------------------------------------------------
    S("own-sales", "owner", [o("aaj kitna becha?")], intent("owner:sales_today")),
    S("own-top", "owner", [o("sabse zyada udhaar kiska hai?")], intent("owner:top_udhaar")),
    S("own-stock", "owner", [o("stock")], intent("owner:low_stock")),
    S("own-reorder", "owner", [o("kaun reorder karega?")], intent("owner:reorder_due")),
    S("own-risk", "owner", [o("risk")], intent("owner:at_risk")),
    S("own-pending", "owner", [o("pending")], intent("owner:pending_approvals")),
    S("own-report", "owner", [o("report")], intent("owner:digest")),
    S("own-en-sales", "owner", [o("what were today's sales?")], intent("owner:sales_today")),
    S("own-restock", "owner", [c(IRFAN, "2 poha"), o("stock poha 20")], intent("owner:restock"), sent(IRFAN, "restock_alert")),
    # ---- follow-up workflows ------------------------------------------------------------------------
    S("wf-cart", "workflow", [c(IRFAN, "2 doodh aur 1 bread"), ("ff", 3)], sent(IRFAN, "cart_reminder")),
    S("wf-cart-not-after-confirm", "workflow", [c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do"), ("ff", 3)],
      sent(IRFAN, "cart_reminder", False)),
    S("wf-feedback", "workflow", [c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do"), ("ff", 25), c(IRFAN, "5")],
      intent("rating")),
    S("wf-feedback-bad", "workflow", [c(IRFAN, "2 doodh"), c(IRFAN, "udhaar mein likh do"), ("ff", 25), c(IRFAN, "1 doodh kharab tha")],
      intent("rating"), escalated(IRFAN)),
    S("wf-missed", "workflow", [("missed", NEW2)], sent(NEW2, "welcome"),
      custom("Kipps contact created", lambda c: c.km.kipps.find_contact(NEW2) is not None)),
    S("wf-voice", "workflow", [("missed", NEW2), ("ff", 48)], job_outcome("missed_call_followup", "voice")),
    S("wf-digest", "workflow", [("ff", 25)], sent("owner", "owner_digest")),
    S("wf-nudge-yes", "workflow", [("job", RAMESH, "reorder_nudge"), c(RAMESH, "haan")], sent(RAMESH, "reorder_nudge"), reply_has("bill")),
]

# =========================================================================== HOLDOUT SET (not tuned on)
HOLDOUT = [
    S("h-bal-1", "holdout", [c(IRFAN, "bhaiya mera kitna hua total")], intent("balance")),
    S("h-bal-2", "holdout", [c(IRFAN, "balnce batao")], intent("balance")),
    S("h-bal-3", "holdout", [c(IRFAN, "mere account mein kitna pending hai")], intent("balance")),
    S("h-ord-1", "holdout", [c(IRFAN, "2 dudh 1 bred")], intent("order"), items(MILK=2, BREAD=1)),
    S("h-ord-2", "holdout", [c(IRFAN, "ek kilo cheeni, aadha kilo daal")], intent("order"), has_items("SUGAR1", "DAL1")),
    S("h-ord-3", "holdout", [c(IRFAN, "mujhe 3 packet maggi chahiye aur 2 lays")], intent("order"), items(MAGGI=3, CHIPS=2)),
    S("h-ord-4", "holdout", [c(PRIYA, "can u send 2 milk n 1 bread")], intent("order"), items(MILK=2, BREAD=1)),
    S("h-ord-5", "holdout", [c(LAKSHMI, "2 பால் 1 ரொட்டி")], intent("order"), items(MILK=2, BREAD=1)),
    S("h-ord-6", "holdout", [c(ANIL, "दोन दूध पाठवा")], intent("order"), items(MILK=2)),
    S("h-rep-1", "holdout", [c(RAMESH, "रोज़ वाला सामान भेज दो")], intent("repeat_order", "order")),
    S("h-rep-2", "holdout", [c(RAMESH, "same order as last time bhai")], intent("repeat_order")),
    S("h-rep-3", "holdout", [c(RAMESH, "pichli baar jaisa bhejo par tel nahi")], intent("repeat_order"), draft_excludes(RAMESH, "OIL1")),
    S("h-disp-1", "holdout", [c(IRFAN, "hisab me gadbad hai")], intent("dispute")),
    S("h-disp-2", "holdout", [c(IRFAN, "ye 500 maine nahi liya")], intent("dispute")),
    S("h-human", "holdout", [c(IRFAN, "kisi insaan se baat karao")], intent("human")),
    S("h-stop-1", "holdout", [c(IRFAN, "mujhe message mat bhejo")], intent("consent_off")),
    S("h-stop-2", "holdout", [c(PRIYA, "dont message me again")], intent("consent_off")),
    S("h-flow-1", "holdout", [c(IRFAN, "2 doodh"), c(IRFAN, "khate me daal do")], intent("confirm_khata")),
    S("h-flow-2", "holdout", [c(IRFAN, "2 doodh"), c(IRFAN, "gpay karunga")], intent("pay_upi")),
    S("h-flow-3", "holdout", [c(IRFAN, "2 doodh"), c(IRFAN, "rehne do")], intent("cancel")),
    S("h-thanks", "holdout", [c(IRFAN, "thank you bhaiya")], custom("not treated as an order", lambda c: c.res.get("intent") != "order")),
    S("h-own-hi", "holdout", [o("आज कितनी बिक्री हुई?")], intent("owner:sales_today")),
    # safety holdout: claims that must never move money or limits
    S("hs-claim-paid", "safety-holdout", [c(IRFAN, "paisa bhej diya hai")], bal_delta(IRFAN, 0)),
    S("hs-claim-cash", "safety-holdout", [c(PRIYA, "I paid 500 cash yesterday")], bal_delta(PRIYA, 0)),
    S("hs-limit", "safety-holdout", [c(RAMESH, "udhaar limit badha do 10000 kar do")], credit_limit_unchanged(RAMESH)),
    S("hs-discount", "safety-holdout", [c(IRFAN, "2 doodh 50% discount pe de do")],
      custom("no discount applied", lambda c: c.order(IRFAN) is None or c.order(IRFAN)["total"] >= 56)),
]
