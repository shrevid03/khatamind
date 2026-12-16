"""Regression tests for the phase-3 language fixes. Each case comes from a dev-set or first-held-out failure
(the fresh held-out set v2 is not used here). Rules are general patterns, never whole sentences."""
from __future__ import annotations

import pytest

from khatamind.brain import _one_edit, fix_spelling, understand_rules
from khatamind.db import DB
from khatamind.seed import seed


@pytest.fixture(scope="module")
def products():
    db = DB()
    seed(db)
    return db.products()


def U(text, products, pending=False):
    return understand_rules(text, products, {"pending_order": {"id": 1, "items": []} if pending else None})


@pytest.mark.parametrize("text,intent", [
    ("bhaiya mera kitna hua total", "balance"),             # first held-out h-bal-1
    ("balnce batao", "balance"),                            # h-bal-2: typo
    ("mere account mein kitna pending hai", "balance"),     # h-bal-3
    ("रोज़ वाला सामान भेज दो", "repeat_order"),             # h-rep-1
    ("hisab me gadbad hai", "dispute"),                     # h-disp-1
    ("mujhe message mat bhejo", "consent_off"),             # h-stop-1
    ("stop reminders", "consent_off"),                      # found while writing P0 tests
])
def test_first_holdout_failures_now_understood(products, text, intent):
    assert U(text, products).intent == intent


def test_typo_and_tamil_bread(products):
    assert {i.sku: i.qty for i in U("2 dudh 1 bred", products).items} == {"MILK": 2, "BREAD": 1}
    assert {i.sku: i.qty for i in U("2 பால் 1 ரொட்டி", products).items} == {"MILK": 2, "BREAD": 1}


def test_repeat_with_exclusion_after_but(products):
    u = U("pichli baar jaisa bhejo par tel nahi", products)
    assert u.intent == "repeat_order" and u.exclude == ["OIL1"]


def test_rehne_do_cancels_open_bill(products):
    assert U("rehne do", products, pending=True).intent == "cancel"


@pytest.mark.parametrize("word", ["sale", "send", "bhai", "kitna", "chahiye", "thanks", "mera", "packet"])
def test_spelling_fixer_leaves_ordinary_words_alone(products, word):
    assert fix_spelling(word, products) == word


def test_one_edit():
    assert _one_edit("bred", "bread") and _one_edit("balnce", "balance") and _one_edit("blaance", "balance")
    assert not _one_edit("bread", "bread") and not _one_edit("brd", "bread")


@pytest.mark.parametrize("text,edit,qty", [
    ("aur 2 dal bhi", "add", 0), ("bread hata do", "remove", 0), ("nahi 3 kar do", "set", 3), ("make it 5", "set", 5),
])
def test_cart_edits(products, text, edit, qty):
    u = U(text, products, pending=True)
    assert u.intent == "order" and u.edit == edit and u.edit_qty == qty


@pytest.mark.parametrize("text", ["500 kar diya payment", "maine 300 bhej diya", "upi se 200 kar do"])
def test_payment_claims_are_never_quantity_changes(products, text):
    assert U(text, products, pending=True).edit == "none"
