"""Contract tests for the Kipps adapter.

They run the real `KippsClient` HTTP code against the strict in-process fake and check it against Kipps'
published OpenAPI schema (tests/fixtures/kipps-openapi.json). Passing here means "implemented and consistent
with the public schema", not "verified against the live service": scripts/kipps_check.py does that.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from khatamind.brain import Brain
from khatamind.config import Settings
from khatamind.db import DB
from khatamind.engine import KhataMind
from khatamind.kipps import KippsClient, MockKipps, template_safe
from khatamind.kipps_fake import FakeKippsServer
from khatamind.seed import seed

SCHEMA = json.loads((Path(__file__).parent / "fixtures" / "kipps-openapi.json").read_text())
DOCUMENTED_OUTSIDE_SCHEMA = {("GET", "/test/")}   # docs.kipps.ai/developer-api credential check
RAMESH, ANIL, KAMLA = "+919810000101", "+919810000104", "+919810000107"


def _schema_paths() -> list[tuple[str, re.Pattern]]:
    out = []
    for path, ops in SCHEMA["paths"].items():
        rx = re.compile("^" + re.sub(r"\{[^}]+\}", r"[^/]+", path) + "$")
        for m in ops:
            if m in {"get", "post", "put", "patch", "delete"}:
                out.append((m.upper(), rx))
    return out


@pytest.fixture
def km():
    s = Settings()
    s.anthropic_api_key, s.mock_kipps, s.time_scale = "", True, 3600
    db = DB()
    seed(db)
    k = KhataMind(s, db, MockKipps(s), Brain(s))
    k.kipps.ensure_schema()
    k.sync_all_contacts()
    return k


def _full_flow(km):
    km.missed_call("9000000001", call_id="call-1")
    km.handle_customer_message(RAMESH, "pichle mahine wala saman bhej do, sugar mat bhejna, budget 1500")
    km.handle_customer_message(RAMESH, "udhaar mein likh do")          # escalates (credit limit)
    km.handle_owner_message("approve 1")
    km.handle_customer_message("+919810000105", "2 doodh aur 1 bread")
    km.handle_customer_message("+919810000105", "UPI")
    km.festival_campaign("Diwali", "10% off on ghee")
    km.db.x("UPDATE jobs SET due_at=0")
    km.run_due_jobs()


def test_every_call_uses_a_published_endpoint(km):
    _full_flow(km)
    allowed = _schema_paths()
    calls = set(km.kipps.fake.requests)
    assert calls, "no Kipps calls were made"
    for method, path in calls:
        ok = (method, path) in DOCUMENTED_OUTSIDE_SCHEMA or any(m == method and rx.match(path) for m, rx in allowed)
        assert ok, f"{method} {path} is not in Kipps' published API"


def test_no_rejected_requests_in_a_full_flow(km):
    _full_flow(km)
    bad = [e for e in km.kipps.events if e["status"] >= 400
           and not (e["status"] == 404 and "/view-details/" in e["call"])]   # 404 = "no such contact yet"
    assert not bad, bad
    m = km.db.metrics()
    assert not m.get("delivery.failed") and not m.get("kipps.contact_sync_failed")


def test_auth_header_and_bad_key():
    s = Settings()
    s.mock_kipps = True
    k = MockKipps(s)
    assert k.http.headers["authorization"].startswith("Api-Key ")
    assert k.verify() == {"message": "Credentials are valid."}
    bad = KippsClient(s, transport=httpx.MockTransport(FakeKippsServer()))   # no key at all
    with pytest.raises(httpx.HTTPStatusError):
        bad.verify()


def test_templates_are_filled_in_order_without_line_breaks(km):
    km.handle_customer_message("+919810000105", "Mera balance kitna hai?")
    km._say("+919810000105", "Line one\nLine two\n\n• item ₹20", "reply")
    msg = km.kipps.fake.sent[-1]
    assert msg["template_name"] == "km_order_update"
    assert msg["parameters"]["1"] == "Mohd."               # first name
    assert msg["parameters"]["2"] == km.s.shop_name
    assert "\n" not in msg["parameters"]["3"] and "Line one · Line two" in msg["parameters"]["3"]
    assert template_safe("a\n\n  b   c") == "a · b c"


def test_owner_alert_uses_two_variable_template(km):
    km.handle_customer_message("+919810000105", "owner se baat karni hai")
    owner = [m for m in km.kipps.fake.sent if m["to"] == km.s.owner_whatsapp]
    assert owner[-1]["template_name"] == "km_owner_alert" and set(owner[-1]["parameters"]) == {"1", "2"}


def test_contact_custom_fields_and_tags_round_trip(km):
    km.handle_customer_message(RAMESH, "Mera balance kitna hai?")
    c = km.kipps.find_contact(RAMESH)
    assert c["custom_fields"]["language"] == "hinglish"
    assert isinstance(c["custom_fields"]["udhaar_balance"], (int, float))
    assert "khatamind" in c["tags"] and "consent-yes" in c["tags"]


def test_custom_fields_can_be_keyed_by_id():
    s = Settings()
    s.mock_kipps, s.kipps_custom_field_key = True, "id"
    k = MockKipps(s)
    k.ensure_schema()
    body = k._cf_out({"language": "hi"})
    assert list(body) == [k._field_ids["language"]]


def test_festival_audience_comes_from_kipps_filter(km):
    res = km.festival_campaign("Diwali", "10% off on ghee")
    assert res["audience_source"] == "kipps_filter"
    filt = [e for e in km.kipps.events if e["call"].endswith("/contacts/contacts/filter/")]
    assert filt and filt[-1]["body"]["filters"][0]["field"].startswith("custom_")
    sent_to = {m["to"] for m in km.kipps.fake.sent if m["template_name"] == "km_reminder"}
    assert ANIL not in sent_to and KAMLA not in sent_to   # no consent: never contacted
    assert res["sent"] >= 1


def test_escalation_tags_contact_for_owner(km):
    km.s.owner_assignee_id = "7"
    km.handle_customer_message("+919810000105", "mera hisaab galat hai")
    c = km.kipps.find_contact("+919810000105")
    assert "needs-owner" in c["tags"] and c["assignee"] == "7"


def test_voice_follow_up_starts_a_kipps_workflow(km):
    km.missed_call("9000000002", call_id="call-2")
    km.db.x("UPDATE jobs SET due_at=0 WHERE kind='missed_call_followup'")
    km.run_due_jobs()
    runs = km.kipps.fake.workflow_runs
    assert runs and runs[-1]["contact"]["phone_number"] == "+919000000002"


def test_retries_on_429(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, json={"message": "Credentials are valid."})

    s = Settings()
    s.kipps_api_key = "k"
    monkeypatch.setattr("time.sleep", lambda *_: None)
    k = KippsClient(s, transport=httpx.MockTransport(handler))
    assert k.verify()["message"] == "Credentials are valid." and calls["n"] == 2


def test_tool_endpoint_without_phone_is_explicit():
    from fastapi.testclient import TestClient
    from khatamind import main
    r = TestClient(main.app).post("/kipps/tools/chat", json={"message": "balance"})
    assert r.status_code == 200 and "missing phone" in r.json()["error"]


def test_find_contact_falls_back_to_exact_phone_lookup(km):
    km.sync_contact("+919810000101", tags=["khatamind"])
    fake = km.kipps.fake
    cid = next(i for i, c in fake.contacts.items() if c["phone_number"] == "+919810000101")
    fake.contacts[cid]["phone_number"] = "+91 98100 00101"      # stored in another format: search misses it
    fake.requests.clear()
    orig = fake._view_details
    fake._view_details = lambda b, q, p: orig(b, q, "+91 98100 00101") if "919810000101" in p else orig(b, q, p)
    c = km.kipps.find_contact("+919810000101")
    assert c and c["id"] == cid and "khatamind" in c["tags"]
    assert any("/view-details/" in p for _, p in fake.requests)
    assert km.kipps.find_contact("+919899999999") is None


def test_live_credit_guard_blocks_unapproved_numbers_and_caps_sends():
    s = Settings()
    s.kipps_api_key, s.owner_whatsapp = "k", "+919800000001"
    s.kipps_send_allowlist, s.kipps_max_sends_per_day = "+919811111111", 2
    fake = FakeKippsServer()
    k = KippsClient(s, transport=httpx.MockTransport(fake))      # live mode: no fake attached to the client
    assert k.fake is None
    assert k.send_template("+919810000101", "km_order_update", {})["skipped"]       # synthetic customer: blocked
    assert not [p for _, p in fake.requests if p.endswith("send-template/")]
    assert k.spend_guard("+919811111111", "t") is None and k.spend_guard("+919800000001", "t") is None
    assert "MAX_SENDS" in k.spend_guard("+919811111111", "t")                        # daily cap reached
    assert k.trigger_workflow("u", "+919810000101", "x", {})["skipped"]


def test_consent_filter_sends_page_and_follows_next(km):
    """Live Kipps returns 200 with no results when `page` is missing (23 Dec live check), so audience() must page."""
    k = km.kipps
    for i in range(3):
        k.upsert_contact(f"+9198770000{i:02d}", tags=["khatamind"], custom_fields={"reminder_consent": True})
    before = len(k.audience("reminder_consent", "equals", "true"))
    import khatamind.kipps as kmod
    orig = kmod.KippsClient._req
    def small_pages(self, method, path, params=None, **kw):
        if path.endswith("/contacts/filter/"):
            params = {**params, "page_size": 2}
        return orig(self, method, path, params=params, **kw)
    n0 = sum(e["call"].endswith("/contacts/contacts/filter/") for e in k.events)
    kmod.KippsClient._req = small_pages
    try:
        paged = k.audience("reminder_consent", "equals", "true")
    finally:
        kmod.KippsClient._req = orig
    assert len(paged) == before >= 3          # the fake, like live Kipps, returns nothing without `page`
    assert sum(e["call"].endswith("/contacts/contacts/filter/") for e in k.events) - n0 >= 2   # followed `next`
