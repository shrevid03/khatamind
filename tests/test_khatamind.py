"""End-to-end tests of the KhataMind workflow on the mock Kipps client (no network, no AI key)."""
import json

import pytest

from khatamind.brain import Brain, parse_items, read_khata_text, understand_rules
from khatamind.config import Settings
from khatamind.db import DB
from khatamind.engine import KhataMind
from khatamind.kipps import MockKipps, parse_conversation
from khatamind.lang import detect_language
from khatamind.payments import sign
from khatamind.seed import seed

RAMESH, SUNITA, LAKSHMI, KAMLA, IRFAN = "+919810000101", "+919810000102", "+919810000103", "+919810000107", "+919810000105"


@pytest.fixture
def km():
    s = Settings()
    s.anthropic_api_key = ""
    s.mock_kipps = True
    s.time_scale = 3600
    db = DB()
    seed(db)
    return KhataMind(s, db, MockKipps(s), Brain(s))


def say(km, phone, text):
    return km.handle_customer_message(phone, text)


# --------------------------------------------------------------------------- language + parsing
@pytest.mark.parametrize("text,lang", [
    ("Mera balance kitna hai?", "hinglish"), ("मेरा बकाया कितना है", "hi"), ("माझी उधारी किती आहे?", "mr"),
    ("என் நிலுவை எவ்வளவு?", "ta"), ("what is my balance please", "en"), ("khata dikhao", "hinglish"),
])
def test_detect_language(text, lang):
    assert detect_language(text) == lang


def test_parse_items_multilingual(km):
    products = km.db.products()
    items = {i.sku: i.qty for i in parse_items("2 doodh, ek atta aur teen maggi", products)}
    assert items == {"MILK": 2, "ATTA5": 1, "MAGGI": 3}
    items = {i.sku: i.qty for i in parse_items("दो दूध और 1 ब्रेड", products)}
    assert items == {"MILK": 2, "BREAD": 1}
    items = {i.sku: i.qty for i in parse_items("2 பால், 1 அரிசி", products)}
    assert items == {"MILK": 2, "RICE5": 1}


def test_intents_with_pending_order(km):
    p = km.db.products()
    assert understand_rules("udhaar mein likh do", p, {"pending_order": {"id": 1}}).intent == "confirm_khata"
    assert understand_rules("udhaar kitna hai", p, {}).intent == "balance"
    assert understand_rules("UPI", p, {"pending_order": {"id": 1}}).intent == "pay_upi"
    assert understand_rules("STOP", p, {}).intent == "consent_off"
    assert understand_rules("ye entry galat hai", p, {}).intent == "dispute"


# --------------------------------------------------------------------------- SAVE
def test_new_customer_creates_kipps_contact(km):
    say(km, "9123456789", "namaste")
    c = km.kipps.find_contact("+919123456789")
    assert c and "khatamind" in c["tags"]
    assert c["custom_fields"]["khata_stage"] == "new"


def test_missed_call_flow_with_voice_fallback(km):
    km.missed_call("9000000001")
    assert km.kipps.sent[-1]["template_name"] == "km_welcome"
    assert "missed-call" in km.kipps.find_contact("+919000000001")["tags"]
    km.db.x("UPDATE jobs SET due_at=0")
    out = {j["kind"]: j["outcome"] for j in km.run_due_jobs()}
    assert out["missed_call_followup"] == "voice callback started"


# --------------------------------------------------------------------------- ACTION
def test_balance_and_statement(km):
    bal = km.db.balance(RAMESH)
    r = say(km, RAMESH, "Mera balance kitna hai?")
    assert r["intent"] == "balance" and f"{int(bal):,}" in r["reply"]
    r = say(km, RAMESH, "khata dikhao")
    assert r["intent"] == "statement" and "Aapka khata" in r["reply"]


def test_order_on_khata_updates_ledger_stock_and_contact(km):
    before, stock = km.db.balance(IRFAN), km.db.product("MILK")["stock"]
    r = say(km, IRFAN, "2 doodh, ek atta aur 1 poha")
    assert "stock mein nahi" in r["reply"]  # poha is out of stock
    r = say(km, IRFAN, "udhaar mein likh do")
    assert r["intent"] == "confirm_khata" and "confirm" in r["reply"]
    assert km.db.balance(IRFAN) == before + 2 * 28 + 285
    assert km.db.product("MILK")["stock"] == stock - 2
    c = km.kipps.find_contact(IRFAN)
    assert c["custom_fields"]["khata_stage"] == "order_placed"
    assert c["custom_fields"]["udhaar_balance"] == km.db.balance(IRFAN)


def test_upi_order_and_signed_payment(km):
    say(km, LAKSHMI, "2 பால், 1 அரிசி")
    r = say(km, LAKSHMI, "UPI")
    assert "UPI" in r["reply"]
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (LAKSHMI,))["ref"]
    body, sig = km.payments.sandbox_webhook_body(ref)
    assert km.payment_webhook(body, sig)["status"] == "ok"
    assert km.kipps.sent[-1]["template_name"] == "km_payment_receipt"
    assert km.payment_webhook(body, sig)["status"] == "rejected"          # replay
    assert km.payment_webhook(body, "bad")["status"] == "rejected"        # forged
    assert "upi-payer" in km.kipps.find_contact(LAKSHMI)["tags"]


def test_audio_receipt_on_request(km):
    """Templates cannot carry audio, so the receipt invites 'suno'; the reply is then spoken by Kipps TTS."""
    say(km, LAKSHMI, "2 பால், 1 அரிசி")
    say(km, LAKSHMI, "UPI")
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (LAKSHMI,))["ref"]
    km.payment_webhook(*km.payments.sandbox_webhook_body(ref))
    assert "🔊" in km.kipps.sent[-1]["text"]
    r = km.handle_customer_message(LAKSHMI, "கேள்", deliver=False)
    assert r["intent"] == "hear_receipt" and r["reply_as_voice"] and r["tts_locale"] == "ta-IN"
    assert "ரூபாய்" in r["voice_text"] and "₹" not in r["voice_text"] and "Txn" not in r["voice_text"]
    r = km.handle_customer_message(RAMESH, "suno", deliver=False)
    assert r["intent"] == "hear_receipt" and r["voice_text"]
    assert not km.handle_customer_message(RAMESH, "balance", deliver=False)["reply_as_voice"]
    assert km.handle_customer_message(RAMESH, "balance kitna hai", media_type="audio/ogg", deliver=False)["reply_as_voice"]


def test_payment_amount_mismatch_escalates(km):
    say(km, RAMESH, "pay karna hai")
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (RAMESH,))["ref"]
    body, sig = km.payments.sandbox_webhook_body(ref, txn="UTR1", amount=1)
    assert km.payment_webhook(body, sig)["status"] == "held"


def test_screenshot_is_not_proof(km):
    before = km.db.balance(RAMESH)
    r = km.handle_customer_message(RAMESH, "", media_type="image/jpeg")
    assert r["intent"] == "screenshot" and km.db.balance(RAMESH) == before


# --------------------------------------------------------------------------- GUARDIAN + ESCALATION
def test_duplicate_order_blocked(km):
    say(km, RAMESH, "2 doodh")
    say(km, RAMESH, "udhaar")
    say(km, RAMESH, "2 doodh")
    r = say(km, RAMESH, "udhaar")
    assert "pehle hi darj" in r["reply"]


def test_credit_limit_escalates_and_owner_approves(km):
    say(km, SUNITA, "5 घी")
    r = say(km, SUNITA, "उधार में लिख दो")
    assert "मंज़ूरी" in r["reply"]
    esc = km.db.one("SELECT * FROM escalations WHERE status='open'")
    assert esc["kind"] == "order_approval"
    before = km.db.balance(SUNITA)
    out = km.handle_owner_message(f"approve {esc['id']}")
    assert "approved" in out["reply"]
    assert km.db.balance(SUNITA) == before + 5 * 330


def test_owner_reject_offers_upi(km):
    say(km, SUNITA, "5 घी")
    say(km, SUNITA, "उधार")
    esc = km.db.one("SELECT * FROM escalations WHERE status='open'")
    km.handle_owner_message(f"reject {esc['id']}")
    r = say(km, SUNITA, "UPI")
    assert "UPI" in r["reply"] and "1,650" in r["reply"]


def test_dispute_then_owner_removes_entry(km):
    r = say(km, SUNITA, "मेरा हिसाब गलत है")
    assert r["intent"] == "dispute"
    esc = km.db.one("SELECT * FROM escalations WHERE kind='dispute'")
    payload = json.loads(esc["payload"])
    before = km.db.balance(SUNITA)
    km.resolve_escalation(esc["id"], True)
    assert km.db.balance(SUNITA) == before - payload["entry_amount"]


def test_escalation_sla_reminder(km):
    say(km, SUNITA, "owner se baat karni hai")
    km.db.x("UPDATE jobs SET due_at=0 WHERE kind='escalation_sla'")
    out = [j for j in km.run_due_jobs() if j["kind"] == "escalation_sla"]
    assert out[0]["outcome"] == "owner reminded"


# --------------------------------------------------------------------------- FOLLOW-UPS
def test_reorder_nudge_requires_consent(km):
    km.db.schedule(KAMLA, "reorder_nudge", 0)   # Kamla has no consent
    km.db.schedule(RAMESH, "reorder_nudge", 0)  # Ramesh opted in
    out = {j["phone"]: j["outcome"] for j in km.run_due_jobs()}
    assert out[KAMLA] == "guardian blocked" and out[RAMESH] == "sent"
    r = say(km, RAMESH, "haan")
    assert "bill" in r["reply"].lower()


def test_stop_cancels_nudges(km):
    km.db.schedule(RAMESH, "reorder_nudge", 1000)
    say(km, RAMESH, "STOP")
    assert not km.db.one("SELECT 1 x FROM jobs WHERE phone=? AND kind='reorder_nudge' AND status='pending'", (RAMESH,))
    assert "consent-no" in km.kipps.find_contact(RAMESH)["tags"]


def test_pay_reminder_sent_once(km):
    say(km, RAMESH, "UPI se pay karna hai")
    km.db.x("UPDATE jobs SET due_at=0 WHERE kind='pay_reminder'")
    assert [j["outcome"] for j in km.run_due_jobs() if j["kind"] == "pay_reminder"] == ["sent"]
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (RAMESH,))["ref"]
    km.db.schedule(RAMESH, "pay_reminder", 0, {"ref": ref})
    assert "skipped" in [j["outcome"] for j in km.run_due_jobs() if j["kind"] == "pay_reminder"][0]


# --------------------------------------------------------------------------- KHATA + OWNER + SIM
def test_khata_text_ingest_holds_low_confidence(km):
    page = "Ramesh Gupta | 14/12 | atta | 450 | udhaar\nPappu Yadav | 15/12 | maggi | 120 | udhaar [0.5]\nMeena Joshi | 15/12 | - | 300 | jama"
    before = km.db.balance(RAMESH)
    res = km.ingest_khata(page.encode(), "text/plain")
    assert res["confirmed"] == 2 and res["held_for_owner"] == 1 and res["new_customers"] == 1
    assert km.db.balance(RAMESH) == before + 450


def test_owner_queries(km):
    assert "Kul udhaar" in km.handle_owner_message("sabse zyada udhaar kiska hai?")["reply"]
    assert "digest" in km.handle_owner_message("report")["reply"]
    assert "Poha" in km.handle_owner_message("stock")["reply"]


def test_parse_conversation_tolerant():
    payload = {"results": [{"messages": [{"role": "user", "text": "hi"}, {"sender": "bot", "message": "hello"}]}]}
    assert parse_conversation(payload) == [{"role": "user", "text": "hi"}, {"role": "agent", "text": "hello"}]


def test_read_khata_text_parser():
    page = read_khata_text("Raju | 1/12 | chai | 45 | jama [0.7]")
    assert page.rows[0].entry_type == "payment" and page.rows[0].confidence == 0.7


# --------------------------------------------------------------------------- DIGITAL TWIN LAB (properties, not winners)
def _lab(**kw):
    from khatamind.twin import Conditions, run_lab
    return run_lab(Conditions(customers=80, days=40, reps=4, **kw))


def test_twin_is_deterministic_and_paired():
    a, b = _lab(seed=11), _lab(seed=11)
    assert a == b
    rows = {r["strategy"]: r for r in a["strategies"]}
    assert rows["none"]["messages"]["mean"] == 0 and rows["none"]["net_profit_vs_none"]["mean"] == 0
    for r in a["strategies"]:
        for k in ("net_profit", "revenue", "messages"):
            assert r[k]["p5"] <= r[k]["mean"] <= r[k]["p95"]
    assert "SIMULATION" in a["label"]


def test_twin_never_messages_without_consent():
    rows = {r["strategy"]: r for r in _lab(consent_rate=0.0)["strategies"]}
    assert all(r["messages"]["mean"] == 0 and r["opt_outs"]["mean"] == 0 for r in rows.values())
    # with nobody reachable, every message-based strategy equals doing nothing
    assert rows["khatamind"]["net_profit"] == rows["none"]["net_profit"] == rows["broadcast"]["net_profit"]


def test_twin_ranking_depends_on_assumptions_not_hardcoded():
    """The simulator must be able to say our strategy loses: with no uplift from reminders, no reminders wins."""
    lab = _lab(uplift=0.0, msg_cost=2.0)
    assert lab["best_by_net_profit"] == "none"
    rows = {r["strategy"]: r for r in lab["strategies"]}
    assert rows["khatamind"]["net_profit_vs_none"]["mean"] < 0


def test_strategy_change_needs_owner_approval(km):
    from khatamind.twin import Conditions
    assert km.outreach_strategy() == "khatamind"
    with pytest.raises(ValueError):
        km.propose_strategy("broadcast", {}, {})              # not something the app can apply
    eid = km.propose_strategy("history_cycle", vars(Conditions()), {"net_vs_none": 1000, "p5": -200, "p95": 2100})
    assert km.outreach_strategy() == "khatamind"            # nothing changes before approval
    assert "strategy_change" in km.kipps.sent[-1]["text"]
    assert "approved" in km.handle_owner_message(f"approve {eid}")["reply"]
    assert km.outreach_strategy() == "history_cycle"
    eid2 = km.propose_strategy("none", {}, {})
    km.resolve_escalation(eid2, approve=False)
    assert km.outreach_strategy() == "history_cycle"


def test_none_strategy_schedules_no_reminders(km):
    km.db.set_setting("outreach_strategy", "none")
    km._schedule_reorder(RAMESH)
    assert not km.db.one("SELECT 1 x FROM jobs WHERE phone=? AND kind='reorder_nudge' AND status='pending'", (RAMESH,))


# --------------------------------------------------------------------------- v2 flows
FLAGSHIP = "Pichle mahine wala samaan repeat kar do, sugar hata dena aur budget 1500 ke andar rakhna."


def test_flagship_repeat_basket_budget(km):
    r = say(km, RAMESH, FLAGSHIP)
    assert r["intent"] == "repeat_order"
    o = km.pending_order(RAMESH)
    skus = {i["sku"] for i in o["items"]}
    assert "SUGAR1" not in skus                 # exclusion honoured
    assert "POHA1" not in skus and "SUJI" in skus  # out of stock -> substitute
    assert o["total"] <= 1500                   # budget honoured
    assert all(km.db.product(i["sku"])["stock"] >= i["qty"] for i in o["items"])
    assert "Sugar" in r["reply"] and "1,500" in r["reply"]
    # every item came from his real past basket or a substitute of it
    from khatamind.basket import past_basket, substitutes_for
    past = {i["sku"] for i in past_basket(km.db, RAMESH, "last_month")[0]}
    assert all(s in past or any(s in substitutes_for(p) for p in past) for s in skus)


def test_flagship_hindi_and_english_variants(km):
    for phone, text in [(PRIYA := "+919810000106", "last month order repeat, no sugar, under 1500"),
                        (SUNITA, "पिछले महीने वाला सामान फिर से भेज दो, चीनी मत भेजना, बजट 1500")]:
        r = say(km, phone, text)
        assert r["intent"] == "repeat_order"


def test_flagship_escalation_then_owner_approval_resumes_customer(km):
    say(km, RAMESH, FLAGSHIP)
    r = say(km, RAMESH, "udhaar mein likh do")
    assert "approval" in r["reply"]               # balance + order exceeds credit limit
    esc = km.db.one("SELECT * FROM escalations WHERE status='open'")
    owner_msgs = [m["text"] for m in km.kipps.sent if m["to"] == km.s.owner_whatsapp]
    assert "Customer" in owner_msgs[-1] and "modify" in owner_msgs[-1]   # original request + options
    before = len([m for m in km.kipps.sent if m["to"] == RAMESH])
    km.handle_owner_message(f"approve {esc['id']}")
    after = [m for m in km.kipps.sent if m["to"] == RAMESH]
    assert len(after) == before + 1 and "confirm" in after[-1]["text"]
    assert km.kipps.find_contact(RAMESH)["custom_fields"]["khata_stage"] == "order_placed"


def test_owner_modify_order(km):
    say(km, SUNITA, "5 घी")
    say(km, SUNITA, "उधार")
    esc = km.db.one("SELECT * FROM escalations WHERE status='open'")
    before = km.db.balance(SUNITA)
    out = km.handle_owner_message(f"modify {esc['id']} ghee 1")
    assert "modified" in out["reply"]
    assert km.db.balance(SUNITA) == before          # nothing charged until the customer agrees
    asked = [m["text"] for m in km.kipps.sent if m["to"] == SUNITA][-1]
    assert "330" in asked and "हाँ" in asked         # new total + how to confirm, in her language
    say(km, SUNITA, "हाँ")
    assert km.db.balance(SUNITA) == before + 330


def test_conflicting_decisions_only_one_wins(km):
    say(km, SUNITA, "5 घी")
    say(km, SUNITA, "उधार")
    esc = km.db.one("SELECT * FROM escalations WHERE status='open'")
    before = km.db.balance(SUNITA)
    km.resolve_escalation(esc["id"], True)
    assert "pehle" in km.resolve_escalation(esc["id"], False)
    assert km.db.balance(SUNITA) == before + 1650


def test_waitlist_and_restock_conversion(km):
    r = say(km, IRFAN, "2 poha")
    assert "WhatsApp" in r["reply"]
    out = km.handle_owner_message("stock poha 10")
    assert "1 waiting" in out["reply"]
    assert km.pending_order(IRFAN)["items"][0]["sku"] == "POHA1"
    assert "UPI" in say(km, IRFAN, "haan")["reply"]          # a bare yes never picks udhaar for the customer
    r = say(km, IRFAN, "udhaar")
    assert r["intent"] == "confirm_khata" and "confirm" in r["reply"]


def test_abandoned_cart_reminder_once(km):
    say(km, IRFAN, "3 maggi")
    km.db.x("UPDATE jobs SET due_at=0 WHERE kind='cart_reminder'")
    assert [j["outcome"] for j in km.run_due_jobs() if j["kind"] == "cart_reminder"] == ["sent"]
    say(km, IRFAN, "udhaar")
    km.db.schedule(IRFAN, "cart_reminder", 0, {"order_id": km.db.one("SELECT max(id) m FROM orders")["m"]})
    assert "skipped" in [j["outcome"] for j in km.run_due_jobs() if j["kind"] == "cart_reminder"][0]


def test_feedback_low_rating_escalates(km):
    say(km, IRFAN, "3 maggi")
    say(km, IRFAN, "udhaar")
    km.db.x("UPDATE jobs SET due_at=0 WHERE kind='feedback_request'")
    assert "sent" in [j["outcome"] for j in km.run_due_jobs() if j["kind"] == "feedback_request"]
    r = say(km, IRFAN, "2 maggi toota hua tha")
    assert r["intent"] == "rating"
    assert km.db.one("SELECT kind FROM escalations WHERE status='open'")["kind"] == "issue"


def test_every_message_produces_a_trace(km):
    r = say(km, RAMESH, FLAGSHIP)
    tr = km.db.one("SELECT * FROM traces WHERE id=?", (r["trace_id"],))
    steps = [s["step"] for s in json.loads(tr["steps"])]
    assert steps[0] == "inbound" and "context" in steps and any(s.startswith("understand:") for s in steps)
    assert "basket:plan" in steps and "save:contact" in steps or "order:draft" in steps


# --------------------------------------------------------------------------- DISCOVERY RECOMMENDER
def test_discovery_suggestion_is_new_in_stock_and_explained(km):
    if not km.recs:
        return
    r = say(km, IRFAN, "2 doodh aur 1 bread")
    row = km.db.one("SELECT detail FROM timeline WHERE phone=? AND step='rec:discover' ORDER BY id DESC", (IRFAN,))
    assert row, "no discovery suggestion logged"
    d = json.loads(row["detail"])
    bought = {i["sku"] for p in km.db.q("SELECT items FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale')", (IRFAN,))
              for i in json.loads(p["items"] or "[]")}
    stock = {p["sku"]: p["stock"] for p in km.db.products()}
    assert d["sku"] not in bought and stock[d["sku"]] > 0 and d["model"] in {"lightgcn", "item_cf", "popularity"}
    assert "✨" in r["reply"]
    say(km, IRFAN, f"aur 1 {km.db.one('SELECT aliases FROM products WHERE sku=?', (d['sku'],))['aliases'].split(chr(34))[1]}")
    assert km.db.metrics().get("recommendations.discovery_accepted") == 1


# --------------------------------------------------------------------------- REPLENISHMENT FORECAST
def test_forecasts_time_reorder_reminders(km, monkeypatch):
    from khatamind.ml import replenish
    monkeypatch.setenv("FORECAST_MODEL", "gbm")
    monkeypatch.setitem(replenish._state, "status", "not started")
    monkeypatch.setitem(replenish._state, "model", None)
    monkeypatch.setitem(replenish._state, "name", "median")
    replenish.start(n=60, days=120, background=False)
    assert replenish.status()["model"] == "gbm"
    fc = replenish.forecasts(km.db, IRFAN)
    assert fc and all(f["model"] == "gbm" and f["interval80_days"][0] <= f["predicted_gap_days"] <= f["interval80_days"][1] for f in fc)
    km._schedule_reorder(IRFAN)
    job = km.db.one("SELECT * FROM jobs WHERE phone=? AND kind='reorder_nudge' AND status='pending'", (IRFAN,))
    assert job and json.loads(job["payload"])["items"]
    assert "Kal tak" in km.handle_owner_message("kaun reorder karega?")["reply"]


def test_twin_api_and_apply_flow():
    from fastapi.testclient import TestClient
    from khatamind import main
    with TestClient(main.app) as c:
        lab = c.post("/api/twin", json={"customers": 60, "days": 30, "reps": 3, "fatigue_sensitivity": 2}).json()
        assert lab["conditions"]["fatigue_sensitivity"] == 2 and len(lab["strategies"]) >= 6
        big = c.post("/api/twin", json={"customers": 5000, "days": 9999, "reps": 999}).json()["conditions"]
        assert big["customers"] <= 1000 and big["days"] <= 365 and big["customers"] * big["days"] * big["reps"] <= 1_200_000 * 1.2
        assert c.post("/owner/twin/apply", json={"strategy": "broadcast"}).status_code == 400
        r = c.post("/owner/twin/apply", json={"strategy": "none", "conditions": {"customers": 40, "days": 20, "reps": 3}}).json()
        assert r["status"] == "awaiting owner approval"
        st = c.get("/api/twin/strategy").json()
        assert st["current"] != "none" and r["escalation_id"] in [p["id"] for p in st["pending"]]
        c.post(f"/owner/escalations/{r['escalation_id']}/approve")
        assert c.get("/api/twin/strategy").json()["current"] == "none"


def test_evidence_endpoint_reads_committed_reports():
    from fastapi.testclient import TestClient
    from khatamind import main
    rows = TestClient(main.app).get("/api/evidence").json()["rows"]
    labels = {r["area"]: r["label"] for r in rows}
    assert labels["Reminder strategy (Twin Lab)"] == "SIMULATION" and "TRAINED MODEL" in labels["Reorder timing"]
    assert all(r["source"].startswith("evals/") for r in rows)
