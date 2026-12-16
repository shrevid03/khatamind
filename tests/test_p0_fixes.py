"""Regression tests for the phase-3 P0 fixes: message delivery states, owner-modified orders,
atomic order commits, and Indic yes/no. Each test checks database state, not just reply text."""
from __future__ import annotations

import json
import threading
import time

import pytest

from khatamind.brain import Brain, _match
from khatamind.config import Settings
from khatamind.db import DB
from khatamind.engine import KhataMind
from khatamind.kipps import MockKipps
from khatamind.seed import seed

RAMESH, SUNITA, PRIYA = "+919810000101", "+919810000102", "+919810000106"
FAR = 10 ** 12  # "now" far in the future: every retry and job is due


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


def stock(km, sku):
    return km.db.product(sku)["stock"]


def ledger_for(km, order_id):
    return km.db.q("SELECT * FROM ledger WHERE ref=? AND status='confirmed'", (f"ORD{order_id}",))


def upi_order(km):
    """Priya orders 2 milk and picks UPI: a payment link + a scheduled payment reminder."""
    say(km, PRIYA, "2 milk")
    say(km, PRIYA, "UPI")
    return km.db.one("SELECT * FROM payments WHERE phone=? ORDER BY rowid DESC", (PRIYA,))


# ------------------------------------------------------------------------------ A. delivery states
def test_failed_send_is_retried_and_never_counted_as_a_followup(km, monkeypatch):
    link = upi_order(km)
    real = km.kipps.notify
    monkeypatch.setattr(km.kipps, "notify", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Kipps 503")))
    km.run_due_jobs(FAR)
    row = km.db.one("SELECT * FROM outbox WHERE kind='pay_reminder'")
    assert row["status"] == "retrying" and row["attempts"] == 1 and "503" in row["last_error"]
    assert km.db.one("SELECT reminded FROM payments WHERE ref=?", (link["ref"],))["reminded"] == 0
    assert km.db.counter("followups.pay_reminder") == 0
    assert not km.db.q("SELECT 1 FROM timeline WHERE step='outbound:pay_reminder'")
    monkeypatch.setattr(km.kipps, "notify", real)        # Kipps is back
    km.run_due_jobs(FAR)
    row = km.db.one("SELECT * FROM outbox WHERE kind='pay_reminder'")
    assert row["status"] == "accepted" and row["attempts"] == 2
    assert km.db.one("SELECT reminded FROM payments WHERE ref=?", (link["ref"],))["reminded"] == 1
    assert km.db.counter("followups.pay_reminder") == 1


def test_send_gives_up_after_max_attempts_and_says_so(km, monkeypatch):
    monkeypatch.setattr(km.kipps, "notify", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("timeout")))
    km._send(PRIYA, "hello", "reorder_nudge", dedupe_key="t1", meta={"followup": True})
    for _ in range(km.MAX_ATTEMPTS + 2):
        km.retry_outbox(FAR)
    row = km.db.one("SELECT * FROM outbox WHERE dedupe_key='t1'")
    assert row["status"] == "failed" and row["attempts"] == km.MAX_ATTEMPTS
    assert km.db.q("SELECT 1 FROM timeline WHERE step='undelivered:reorder_nudge'")
    assert km.db.counter("followups.reorder_nudge") == 0


def test_duplicate_send_is_blocked(km):
    before = len(km.kipps.sent)
    a = km._send(PRIYA, "x", "pay_reminder", dedupe_key="pay_reminder:R1")
    b = km._send(PRIYA, "x", "pay_reminder", dedupe_key="pay_reminder:R1")
    assert a["status"] == "accepted" and b.get("duplicate")
    assert len(km.kipps.sent) == before + 1
    assert km.db.counter("delivery.duplicate_prevented") == 1


def test_credit_guard_skip_is_cancelled_not_sent(km, monkeypatch):
    monkeypatch.setattr(km.kipps, "notify", lambda *a, **k: {"skipped": "not on allowlist"})
    r = km._send(PRIYA, "x", "reorder_nudge", meta={"followup": True})
    assert r["status"] == "cancelled"
    assert km.db.counter("followups.reorder_nudge") == 0
    assert "allowlist" in km.db.one("SELECT detail FROM timeline WHERE step='undelivered:reorder_nudge'")["detail"]


# ------------------------------------------------------------------------------ B. owner-modified orders
def _held_order(km):
    say(km, SUNITA, "5 घी")
    say(km, SUNITA, "उधार")
    return km.db.one("SELECT * FROM escalations WHERE status='open' AND kind='order_approval'")


def test_modified_order_waits_for_customer_and_no_cancels_cleanly(km):
    esc = _held_order(km)
    bal, ghee = km.db.balance(SUNITA), stock(km, "GHEE")
    km.handle_owner_message(f"modify {esc['id']} ghee 1")
    assert km.db.balance(SUNITA) == bal and stock(km, "GHEE") == ghee     # nothing charged or deducted yet
    assert km.db.one("SELECT 1 x FROM outbox WHERE phone=? AND kind='reconfirm' AND status='accepted'", (SUNITA,))
    say(km, SUNITA, "नहीं")
    assert km.db.balance(SUNITA) == bal and stock(km, "GHEE") == ghee
    assert km.db.one("SELECT status FROM orders WHERE id=?", (json.loads(esc["payload"])["order_id"],))["status"] == "cancelled"


def test_modified_order_uses_todays_price(km):
    esc = _held_order(km)
    km.db.x("UPDATE products SET price=400 WHERE sku='GHEE'")
    out = km.handle_owner_message(f"modify {esc['id']} ghee 1")["reply"]
    assert "400" in out
    bal = km.db.balance(SUNITA)
    say(km, SUNITA, "हाँ")
    assert km.db.balance(SUNITA) == bal + 400


def test_modify_beyond_stock_keeps_the_decision_open(km):
    esc = _held_order(km)
    km.db.x("UPDATE products SET stock=1 WHERE sku='GHEE'")
    out = km.handle_owner_message(f"modify {esc['id']} ghee 3")["reply"]
    assert "not enough stock" in out
    assert km.db.one("SELECT status FROM escalations WHERE id=?", (esc["id"],))["status"] == "open"


def test_owner_approval_covers_only_the_exact_modified_total(km):
    esc = _held_order(km)
    km.handle_owner_message(f"modify {esc['id']} ghee 1")
    oid = json.loads(esc["payload"])["order_id"]
    km.db.x("UPDATE orders SET total=total+1 WHERE id=?", (oid,))   # anything changed after the owner approved
    bal = km.db.balance(SUNITA)
    say(km, SUNITA, "हाँ")
    assert km.db.balance(SUNITA) == bal                             # not charged on a stale approval
    assert km.db.one("SELECT status FROM orders WHERE id=?", (oid,))["status"] == "pending_approval"
    assert km.db.one("SELECT 1 x FROM escalations WHERE status='open' AND kind='order_approval'")


def test_matching_modified_order_is_not_escalated_again(km):
    esc = _held_order(km)
    km.handle_owner_message(f"modify {esc['id']} ghee 1")
    say(km, SUNITA, "हाँ")
    assert not km.db.one("SELECT 1 x FROM escalations WHERE status='open' AND kind='order_approval'")
    g = km.db.one("SELECT guardian FROM orders WHERE id=?", (json.loads(esc["payload"])["order_id"],))["guardian"]
    assert "owner already approved" in g


# ------------------------------------------------------------------------------ C. atomic commits
def test_no_overselling_when_two_customers_race_for_the_last_units(km):
    km.db.x("UPDATE products SET stock=2 WHERE sku='BREAD'")
    say(km, PRIYA, "2 bread")
    say(km, RAMESH, "2 bread")
    p, r = km.pending_order(PRIYA), km.pending_order(RAMESH)
    first = km._commit_order(PRIYA, "en", p, "khata")
    second = km._commit_order(RAMESH, "hinglish", r, "khata")
    assert "#" in first and "stock" in second.lower()
    assert stock(km, "BREAD") == 0
    assert ledger_for(km, p["id"]) and not ledger_for(km, r["id"])
    assert km.db.one("SELECT status FROM orders WHERE id=?", (r["id"],))["status"] == "stock_short"


def test_double_confirmation_charges_once(km):
    say(km, PRIYA, "2 milk")
    pend = km.pending_order(PRIYA)
    milk = stock(km, "MILK")
    km._commit_order(PRIYA, "en", pend, "khata")
    again = km._commit_order(PRIYA, "en", pend, "khata")
    assert "already" in again
    assert len(ledger_for(km, pend["id"])) == 1 and stock(km, "MILK") == milk - 2


def test_concurrent_confirmations_charge_once(km):
    say(km, PRIYA, "2 milk")
    pend = km.pending_order(PRIYA)
    milk = stock(km, "MILK")
    threads = [threading.Thread(target=km._commit_order, args=(PRIYA, "en", dict(pend), "khata")) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(ledger_for(km, pend["id"])) == 1 and stock(km, "MILK") == milk - 2


def test_stale_approval_changes_nothing(km):
    esc = _held_order(km)
    oid = json.loads(esc["payload"])["order_id"]
    km.db.x("UPDATE orders SET created_at=created_at-200000 WHERE id=?", (oid,))   # > 1 day old
    bal, ghee = km.db.balance(SUNITA), stock(km, "GHEE")
    out = km.resolve_escalation(esc["id"], True)
    assert "not applied" in out
    assert km.db.balance(SUNITA) == bal and stock(km, "GHEE") == ghee
    assert km.db.one("SELECT status FROM escalations WHERE id=?", (esc["id"],))["status"] == "expired"


def test_payment_link_failure_rolls_everything_back(km, monkeypatch):
    say(km, PRIYA, "2 milk")
    pend = km.pending_order(PRIYA)
    milk = stock(km, "MILK")
    monkeypatch.setattr(km.payments, "create_link", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("razorpay down")))
    with pytest.raises(RuntimeError):
        km._commit_order(PRIYA, "en", pend, "upi")
    assert stock(km, "MILK") == milk
    assert km.db.one("SELECT status FROM orders WHERE id=?", (pend["id"],))["status"] == "draft"


# ------------------------------------------------------------------------------ Indic yes / no
@pytest.mark.parametrize("word,key", [("हाँ", "yes"), ("हां", "yes"), ("हो", "yes"), ("ஆம்", "yes"), ("சரி", "yes"),
                                      ("नहीं", "no"), ("नाही", "no"), ("இல்லை", "no"), ("हाँ जी", "yes")])
def test_indic_yes_no_are_understood(word, key):
    assert _match(key, word)


@pytest.mark.parametrize("word", ["hamesha", "hona chahiye", "nobody", "okayish"])
def test_yes_no_do_not_fire_inside_other_words(word):
    assert not _match("yes", word) and not _match("no", word)
