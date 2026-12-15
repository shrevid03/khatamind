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
from khatamind.twin import compare

RAMESH, SUNITA, LAKSHMI, KAMLA = "+919810000101", "+919810000102", "+919810000103", "+919810000107"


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
    assert km.kipps.sent[-1]["template_name"] == "khata_welcome"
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
    before, stock = km.db.balance(RAMESH), km.db.product("MILK")["stock"]
    r = say(km, RAMESH, "2 doodh, ek atta aur 1 poha")
    assert "stock mein nahi" in r["reply"]  # poha is out of stock
    r = say(km, RAMESH, "udhaar mein likh do")
    assert r["intent"] == "confirm_khata" and "confirm" in r["reply"]
    assert km.db.balance(RAMESH) == before + 2 * 28 + 285
    assert km.db.product("MILK")["stock"] == stock - 2
    c = km.kipps.find_contact(RAMESH)
    assert c["custom_fields"]["khata_stage"] == "order_placed"
    assert c["custom_fields"]["udhaar_balance"] == km.db.balance(RAMESH)


def test_upi_order_and_signed_payment(km):
    say(km, LAKSHMI, "2 பால், 1 அரிசி")
    r = say(km, LAKSHMI, "UPI")
    assert "UPI" in r["reply"]
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (LAKSHMI,))["ref"]
    body, sig = km.payments.sandbox_webhook_body(ref)
    assert km.payment_webhook(body, sig)["status"] == "ok"
    assert km.kipps.sent[-1]["template_name"] == "khata_receipt"
    assert km.payment_webhook(body, sig)["status"] == "rejected"          # replay
    assert km.payment_webhook(body, "bad")["status"] == "rejected"        # forged
    assert "upi-payer" in km.kipps.find_contact(LAKSHMI)["tags"]


def test_payment_amount_mismatch_escalates(km):
    say(km, RAMESH, "pay karna hai")
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (RAMESH,))["ref"]
    body = json.dumps({"ref": ref, "amount": 1, "txn_id": "UTR1"}).encode()
    assert km.payment_webhook(body, sign(body, km.s.payment_webhook_secret))["status"] == "held"


def test_screenshot_is_not_proof(km):
    before = km.db.balance(RAMESH)
    r = km.handle_customer_message(RAMESH, "", media_type="image/jpeg")
    assert r["intent"] == "screenshot" and km.db.balance(RAMESH) == before


# --------------------------------------------------------------------------- GUARDIAN + ESCALATION
def test_duplicate_order_blocked(km):
    say(km, RAMESH, "2 doodh")
    say(km, RAMESH, "haan")
    say(km, RAMESH, "2 doodh")
    r = say(km, RAMESH, "haan")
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


def test_digital_twin_agent_beats_broadcast():
    rows = {r["strategy"]: r for r in compare(n=120, days=60, seed=3)}
    assert rows["context_aware_agent"]["revenue"] > rows["generic_broadcast"]["revenue"]
    assert rows["context_aware_agent"]["opt_outs"] < rows["generic_broadcast"]["opt_outs"]
