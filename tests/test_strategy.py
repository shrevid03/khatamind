"""Business × Trust strategy check: protections before profit, owner approval, honest gates."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from khatamind import strategy
from khatamind.strategy import CANDIDATES, Limits, evaluate, simulate
from khatamind.twin import Conditions

SMALL = dict(customers=120, days=60, reps=5)


@pytest.fixture(scope="module")
def low_fatigue():
    c = Conditions(fatigue_sensitivity=0.1, **SMALL).clamp()
    return c, simulate(c)


def test_simulation_never_messages_people_who_did_not_agree(low_fatigue):
    _, runs = low_fatigue
    assert all(r["messages_to_non_consenting"] == 0 for rs in runs.values() for r in rs)
    assert all(set(c["kinds"]) <= strategy.ALLOWED_KINDS for c in CANDIDATES)


def test_recommendation_always_passes_every_protection(low_fatigue):
    c, runs = low_fatigue
    for lim in ({}, {"max_msgs_per_week": 1, "max_optout_pct": 1, "max_extra_lost_pp": 0, "max_irrelevant_pct": 10},
                {"max_msgs_per_week": 3, "max_optout_pct": 10, "max_extra_lost_pp": 10, "max_irrelevant_pct": 80}):
        ev = evaluate(c, Limits.from_dict(lim), runs=runs)
        rec = next(r for r in ev["rows"] if r["id"] == ev["recommended"])
        assert rec["feasible"] and rec["applicable"]
        most = max(ev["rows"], key=lambda r: r["net_gain"]["mean"])
        if most["id"] != rec["id"]:                          # the trade-off is explained, never hidden
            assert ev["tradeoff"]["most_profitable"] == most["id"] and ev["tradeoff"]["why_not"]


def test_profit_never_overrides_a_broken_limit(low_fatigue):
    c, runs = low_fatigue
    ev = evaluate(c, Limits(max_msgs_per_week=1), runs=runs)
    twice = next(r for r in ev["rows"] if r["id"] == "broadcast_2x")
    assert not twice["feasible"] and "Messages per customer per week" in twice["blocked_by"]
    assert ev["recommended"] != "broadcast_2x"


def test_limits_cannot_be_loosened_past_the_safe_range():
    lim = Limits.from_dict({"max_msgs_per_week": 50, "max_optout_pct": 90, "min_win_share": 0.1})
    assert (lim.max_msgs_per_week, lim.max_optout_pct, lim.min_win_share) == (3, 10, 0.8)


def test_paired_baseline_and_pareto(low_fatigue):
    c, runs = low_fatigue
    ev = evaluate(c, runs=runs)
    none = next(r for r in ev["rows"] if r["id"] == "none")
    assert none["net_gain"] == {"mean": 0, "p5": 0, "p95": 0} and none["feasible"]
    front = [r for r in ev["rows"] if r["pareto"]]
    for a in front:                                        # nothing on the frontier is beaten on both axes
        assert not any(b["net_gain"]["mean"] > a["net_gain"]["mean"] and
                       b["people_lost_per_100"]["mean"] < a["people_lost_per_100"]["mean"] for b in ev["rows"])


def test_api_refuses_to_propose_a_strategy_that_breaks_a_protection():
    from khatamind import main
    with TestClient(main.app) as c:
        cond = {"customers": 60, "days": 30, "reps": 3, "fatigue_sensitivity": 0.1}
        ev = c.post("/api/strategy", json={"conditions": cond, "limits": {"max_msgs_per_week": 1}}).json()
        assert ev["label"].startswith("SIMULATION") and ev["recommended"]
        assert c.post("/owner/strategy/apply", json={"id": "broadcast", "conditions": cond}).status_code == 400
        assert c.post("/owner/strategy/apply", json={"id": "khatamind_v1", "conditions": cond}).status_code == 400
        blocked = [r["id"] for r in ev["rows"] if not r["feasible"] and r["applicable"]]
        if blocked:
            r = c.post("/owner/strategy/apply", json={"id": blocked[0], "conditions": cond, "limits": {"max_msgs_per_week": 1}})
            assert r.status_code == 409 and "protections" in r.json()["detail"]
        ok = c.post("/owner/strategy/apply", json={"id": "none", "conditions": cond}).json()
        assert ok["status"] == "awaiting owner approval"
        main.km.resolve_escalation(ok["escalation_id"], approve=False)
        assert "Business × Trust" in c.get("/dashboard").text


def test_approved_spacing_reaches_the_live_scheduler():
    from khatamind.brain import Brain
    from khatamind.config import Settings
    from khatamind.db import DB
    from khatamind.engine import KhataMind
    from khatamind.kipps import MockKipps
    from khatamind.seed import seed
    s = Settings()
    s.anthropic_api_key, s.mock_kipps = "", True
    db = DB()
    seed(db)
    km = KhataMind(s, db, MockKipps(s), Brain(s))
    eid = km.propose_strategy("khatamind", {}, {"protections": "all checks pass"}, params={"remind_gap_days": 14.0})
    assert km.reminder_gap_days() == s.remind_gap_days        # nothing changes before approval
    km.resolve_escalation(eid, approve=True)
    assert km.reminder_gap_days() == 14.0 and km.outreach_strategy() == "khatamind"
