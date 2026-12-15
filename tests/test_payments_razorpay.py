"""Razorpay test-mode adapter against a fake that enforces the documented Payment Links contract, and the
separation between SIMULATED and real (test-mode) payment confirmations."""
import json

import httpx
import pytest

from khatamind.payments import Payments, parse_payment_link_paid, sign

LAKSHMI = "+919810000103"


class FakeRazorpay:
    """Only POST /v1/payment_links/ with Basic auth; checks documented constraints."""
    def __init__(self):
        self.refs, self.calls = set(), []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if req.method != "POST" or req.url.path != "/v1/payment_links/":
            return httpx.Response(404)
        if not req.headers.get("authorization", "").startswith("Basic "):
            return httpx.Response(401)
        b = json.loads(req.content)
        assert isinstance(b["amount"], int) and b["amount"] >= 100            # paise, minimum ₹1
        assert b["currency"] == "INR" and len(b["reference_id"]) <= 40
        assert b.get("callback_method") == "get" if b.get("callback_url") else True
        assert len(b.get("notes", {})) <= 15
        if b["reference_id"] in self.refs:
            return httpx.Response(400, json={"error": {"description": "reference_id already exists"}})
        self.refs.add(b["reference_id"])
        return httpx.Response(200, json={"id": "plink_TEST" + b["reference_id"], "short_url": "https://rzp.io/i/test",
                                         "status": "created", "reference_id": b["reference_id"], "amount": b["amount"]})


def real_event(ref, paise, rrn="RRN123", pay_id="pay_TEST1"):
    return json.dumps({"entity": "event", "event": "payment_link.paid", "contains": ["payment_link", "order", "payment"],
                       "payload": {"payment_link": {"entity": {"id": "plink_x", "reference_id": ref, "amount": paise,
                                                               "amount_paid": paise, "status": "paid"}},
                                   "payment": {"entity": {"id": pay_id, "amount": paise, "status": "captured",
                                                          "method": "upi", "acquirer_data": {"rrn": rrn}}}}}).encode()


@pytest.fixture
def rz_km(km, monkeypatch):
    km.s.razorpay_key_id, km.s.razorpay_key_secret, km.s.razorpay_webhook_secret = "rzp_test_abc", "sec", "whsec"
    fake = FakeRazorpay()
    km.payments = Payments(km.s, km.db, transport=httpx.MockTransport(fake))
    km.payments.fake = fake
    return km


def test_live_keys_are_refused(km):
    km.s.razorpay_key_id, km.s.razorpay_key_secret = "rzp_live_abc", "x"
    assert Payments(km.s, km.db).mode == "simulated"


def test_simulated_webhook_has_razorpay_shape_and_label(km):
    km.handle_customer_message(LAKSHMI, "2 பால், 1 அரிசி"); km.handle_customer_message(LAKSHMI, "UPI")
    ref = km.db.one("SELECT ref FROM payments WHERE phone=?", (LAKSHMI,))["ref"]
    body, sig = km.payments.sandbox_webhook_body(ref)
    ev = parse_payment_link_paid(body)
    assert ev["event"] == "payment_link.paid" and ev["ref"] == ref and ev["simulated"]
    assert km.payment_webhook(body, sig)["status"] == "ok"
    assert km.db.one("SELECT source FROM ledger WHERE phone=? AND ref=?", (LAKSHMI, ev["txn"]))["source"] == "simulated"


def test_razorpay_test_mode_end_to_end(rz_km):
    km = rz_km
    km.handle_customer_message(LAKSHMI, "2 பால், 1 அரிசி")
    r = km.handle_customer_message(LAKSHMI, "UPI")
    link = km.db.one("SELECT * FROM payments WHERE phone=?", (LAKSHMI,))
    assert link["provider"] == "razorpay_test" and "rzp.io" in r["reply"]
    paise = int(round(link["amount"] * 100))
    # a simulated webhook (even correctly signed with the local secret) cannot confirm a Razorpay link
    sim_body, sim_sig = km.payments.sandbox_webhook_body(link["ref"])
    assert km.payment_webhook(sim_body, sim_sig, provider="simulated")["status"] == "rejected"
    # a body marked simulated is refused on the real endpoint even with a valid Razorpay signature
    assert km.payment_webhook(sim_body, sign(sim_body, "whsec"), provider="razorpay_test", event_id="e0")["status"] == "rejected"
    body = real_event(link["ref"], paise)
    assert km.payment_webhook(body, "bad", provider="razorpay_test", event_id="e1")["status"] == "rejected"
    ok = km.payment_webhook(body, sign(body, "whsec"), provider="razorpay_test", event_id="e2")
    assert ok["status"] == "ok" and ok["provider"] == "razorpay_test"
    assert km.payment_webhook(body, sign(body, "whsec"), provider="razorpay_test", event_id="e2")["status"] == "duplicate"
    assert km.db.one("SELECT source FROM ledger WHERE phone=? AND ref='RRN123'", (LAKSHMI,))["source"] == "razorpay_test"
    assert km.kipps.sent[-1]["template_name"] == "km_payment_receipt"


def test_razorpay_down_falls_back_to_labelled_simulated_link(km):
    km.s.razorpay_key_id, km.s.razorpay_key_secret = "rzp_test_abc", "sec"
    km.payments = Payments(km.s, km.db, transport=httpx.MockTransport(lambda req: httpx.Response(503)))
    link = km.payments.create_link(LAKSHMI, 120.0)
    assert link["provider"] == "simulated"
    assert km.db.one("SELECT 1 x FROM timeline WHERE step='razorpay:error'")


def test_other_razorpay_events_are_ignored(rz_km):
    body = json.dumps({"event": "payment_link.expired", "payload": {}}).encode()
    assert rz_km.payment_webhook(body, sign(body, "whsec"), provider="razorpay_test", event_id="e9")["status"] == "ignored"
