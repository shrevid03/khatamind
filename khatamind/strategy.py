"""Business × Trust strategy check: customer protections first, profit second, the owner decides.

SIMULATION. Every number comes from the Digital Twin (khatamind/twin.py) on synthetic customers, under the
assumptions the owner sets. It ranks outreach strategies; it does not predict what a real shop will earn.

How a recommendation is made (the order is the point, and it is fixed in code, not tuned per result):

1. **Protections that can never be traded for profit.** A strategy is dropped if, in any simulated run, it
   messages someone who did not agree to messages, or if its message kinds include debt collection, credit
   changes or anything other than reorder reminders and offers. These are checked from the strategy catalogue
   and from the simulation itself.
2. **Customer limits the owner can tighten (or loosen within a safe range).** Messages per customer per week,
   opt-outs, extra customers lost compared with sending nothing, and the share of messages about nothing the
   customer needed. Each limit is checked on the bad end of the runs (95th percentile), not on the average: a
   protection that holds only on average does not protect the unlucky customers.
3. **Then profit.** Among strategies that pass, and that the live app can actually run, the one with the highest
   average net profit is recommended, but only if it beats sending nothing in at least 95% of paired runs.
   Otherwise the recommendation is to keep things as they are.
4. **The owner approves.** Nothing changes in the live app until the owner says yes (server re-checks first).

The default limits were written down on 16 Dec 2026, after the twin's default results (evals/TWIN.md) were already
known, so they are a judgment call, not a pre-registration. They are shown next to every result, the UI shows how
far each strategy is from each limit, and evals/STRATEGY.md shows how the recommendation moves when they change.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np

from .twin import Conditions, _run_once

# ---------------------------------------------------------------- candidate strategies
# kinds: what the messages are about. "live" params: what the app would change if the owner approves.
CANDIDATES = [
    {"id": "none", "base": "none", "name": "No reminders", "kinds": [], "live": {"strategy": "none"}},
    {"id": "broadcast", "base": "broadcast", "name": "Weekly offer to everyone (Mondays)", "kinds": ["offer"], "live": None},
    {"id": "broadcast_2x", "base": "broadcast_2x", "name": "Offers twice a week (Mon + Thu)", "kinds": ["offer"], "live": None},
    {"id": "fixed_weekly", "base": "fixed_weekly", "name": "Weekly reminder (own weekday)", "kinds": ["reorder"],
     "live": {"strategy": "fixed_weekly"}},
    {"id": "history_cycle", "base": "history_cycle", "name": "Reminder at usual shopping cycle", "kinds": ["reorder"],
     "live": {"strategy": "history_cycle"}},
    {"id": "khatamind_gap4", "base": "khatamind", "name": "KhataMind forecast, ≥4 days apart", "kinds": ["reorder"],
     "over": {"remind_gap": 4.0}, "live": {"strategy": "khatamind", "remind_gap_days": 4.0}},
    {"id": "khatamind", "base": "khatamind", "name": "KhataMind forecast, ≥7 days apart (current rule)", "kinds": ["reorder"],
     "over": {"remind_gap": 7.0}, "live": {"strategy": "khatamind", "remind_gap_days": 7.0}},
    {"id": "khatamind_gap10", "base": "khatamind", "name": "KhataMind forecast, ≥10 days apart", "kinds": ["reorder"],
     "over": {"remind_gap": 10.0}, "live": {"strategy": "khatamind", "remind_gap_days": 10.0}},
    {"id": "khatamind_gap14", "base": "khatamind", "name": "KhataMind forecast, ≥14 days apart", "kinds": ["reorder"],
     "over": {"remind_gap": 14.0}, "live": {"strategy": "khatamind", "remind_gap_days": 14.0}},
    {"id": "khatamind_v1", "base": "khatamind_v1", "name": "KhataMind v1 (old rule, no spacing)", "kinds": ["reorder"], "live": None},
    {"id": "discount5", "base": "discount", "name": "Permanent 5% discount", "kinds": [], "over": {"discount": 0.05}, "live": None},
    {"id": "discount10", "base": "discount", "name": "Permanent 10% discount", "kinds": [], "over": {"discount": 0.10}, "live": None},
]
BY_ID = {c["id"]: c for c in CANDIDATES}
ALLOWED_KINDS = {"reorder", "offer"}    # never "collection", "credit_limit", "payment_reminder"


@dataclass
class Limits:
    max_msgs_per_week: float = 2       # no customer gets more than this many messages in any week
    max_optout_pct: float = 5.0        # % of reachable customers who opt out because of messages
    max_extra_lost_pp: float = 5.0     # extra customers lost (churned) vs sending nothing, % points
    max_irrelevant_pct: float = 50.0   # % of messages that were about nothing the customer needed
    min_win_share: float = 0.95        # must beat "no reminders" in this share of paired runs to be recommended

    RANGES = {"max_msgs_per_week": (1, 3), "max_optout_pct": (1, 10), "max_extra_lost_pp": (0, 10),
              "max_irrelevant_pct": (10, 80), "min_win_share": (0.8, 1.0)}

    def clamp(self) -> "Limits":
        for k, (lo, hi) in self.RANGES.items():
            setattr(self, k, float(min(max(float(getattr(self, k)), lo), hi)))
        return self

    @classmethod
    def from_dict(cls, d: dict | None) -> "Limits":
        return cls(**{k: v for k, v in (d or {}).items() if k in cls.__dataclass_fields__}).clamp()


def _stat(v) -> dict:
    v = np.asarray(v, float)
    return {"mean": round(float(v.mean()), 2), "p5": round(float(np.percentile(v, 5)), 2),
            "p95": round(float(np.percentile(v, 95)), 2)}


def _runs(cand: dict, c: Conditions) -> list[dict]:
    cc = replace(c, **cand.get("over", {}))
    return [_run_once(cand["base"], cc, c.seed * 1000 + r) for r in range(c.reps)]


def simulate(c: Conditions, only: list[str] | None = None) -> dict[str, list[dict]]:
    ids = ["none"] + [i for i in (only or BY_ID) if i in BY_ID and i != "none"]
    return {i: _runs(BY_ID[i], c) for i in ids}


def evaluate(c: Conditions | None = None, limits: Limits | None = None, only: list[str] | None = None,
             runs: dict[str, list[dict]] | None = None) -> dict:
    """Judge strategies. `runs` (from simulate) lets a report re-judge the same simulation under other limits."""
    c = (c or Conditions()).clamp()
    lim = (limits or Limits()).clamp()
    runs = runs or simulate(c, only)
    ids = list(runs)
    base_net = np.array([r["net_profit"] for r in runs["none"]])
    base_churn = np.array([r["churned"] for r in runs["none"]])
    rows = []
    for i in ids:
        cand, rs = BY_ID[i], runs[i]
        reach = np.maximum(1, np.array([r["reachable"] for r in rs], float))
        msgs = np.array([r["messages"] for r in rs], float)
        gain = np.array([r["net_profit"] for r in rs]) - base_net                     # paired: same random numbers
        optout = 100 * np.array([r["opt_outs"] for r in rs]) / reach
        extra = 100 * (np.array([r["churned"] for r in rs]) - base_churn) / c.customers
        lost = 100 * (np.array([r["opt_outs"] for r in rs]) + np.array([r["churned"] for r in rs]) - base_churn) / reach
        irr = np.where(msgs > 0, 100 * np.array([r["irrelevant_messages"] for r in rs]) / np.maximum(msgs, 1), 0)
        week = np.array([r["max_messages_one_week"] for r in rs], float)
        non_consent = int(sum(r["messages_to_non_consenting"] for r in rs))
        bad_kinds = sorted(set(cand["kinds"]) - ALLOWED_KINDS)
        p95 = lambda a: float(np.percentile(a, 95))  # noqa: E731
        checks = [
            {"key": "consent", "hard": True, "label": "Only customers who agreed get messages",
             "value": non_consent, "limit": 0, "unit": "messages to people who did not agree", "ok": non_consent == 0},
            {"key": "kinds", "hard": True, "label": "No debt collection or credit messages",
             "value": ", ".join(bad_kinds) or "reorder/offer only", "limit": "reorder or offer", "unit": "",
             "ok": not bad_kinds},
            {"key": "week", "hard": False, "label": "Messages per customer per week",
             "value": round(p95(week), 1), "limit": lim.max_msgs_per_week, "unit": "most any one customer got", "ok": p95(week) <= lim.max_msgs_per_week},
            {"key": "optout", "hard": False, "label": "Customers who opt out",
             "value": round(p95(optout), 1), "limit": lim.max_optout_pct, "unit": "% of reachable (bad end of runs)", "ok": p95(optout) <= lim.max_optout_pct},
            {"key": "lost", "hard": False, "label": "Extra customers lost vs sending nothing",
             "value": round(p95(extra), 1), "limit": lim.max_extra_lost_pp, "unit": "% points (bad end of runs)", "ok": p95(extra) <= lim.max_extra_lost_pp},
            {"key": "irrelevant", "hard": False, "label": "Messages about nothing they needed",
             "value": round(p95(irr), 1), "limit": lim.max_irrelevant_pct, "unit": "% of messages (bad end of runs)", "ok": p95(irr) <= lim.max_irrelevant_pct},
        ]
        rows.append({
            "id": i, "name": cand["name"], "base": cand["base"], "kinds": cand["kinds"], "live": cand["live"],
            "applicable": cand["live"] is not None, "feasible": all(x["ok"] for x in checks),
            "blocked_by": [x["label"] for x in checks if not x["ok"]], "checks": checks,
            "net_gain": _stat(gain), "win_share": round(float((gain > 0).mean()), 3) if i != "none" else None,
            "people_lost_per_100": _stat(lost), "optout_pct": _stat(optout), "extra_lost_pp": _stat(extra),
            "irrelevant_pct": _stat(irr), "messages": _stat(msgs), "msgs_per_reachable_month": round(float((msgs / reach).mean() * 30 / c.days), 2),
            "revenue": _stat([r["revenue"] for r in rs]), "message_cost": _stat([r["message_cost"] for r in rs]),
        })
    # Pareto frontier on (net gain ↑, people lost ↓), using means; once over everything, once over passing ones.
    def frontier(pool):
        out = set()
        for a in pool:
            if not any((b["net_gain"]["mean"] >= a["net_gain"]["mean"] and b["people_lost_per_100"]["mean"] <= a["people_lost_per_100"]["mean"]
                        and (b["net_gain"]["mean"] > a["net_gain"]["mean"] or b["people_lost_per_100"]["mean"] < a["people_lost_per_100"]["mean"]))
                       for b in pool):
                out.add(a["id"])
        return out
    f_all, f_ok = frontier(rows), frontier([r for r in rows if r["feasible"]])
    for r in rows:
        r["pareto"], r["pareto_within_limits"] = r["id"] in f_all, r["id"] in f_ok
    # Recommendation, in the fixed order described at the top.
    most = max(rows, key=lambda r: r["net_gain"]["mean"])
    steps = []
    ok = [r for r in rows if r["feasible"]]
    steps.append(f"{len(rows) - len(ok)} of {len(rows)} strategies break a customer protection and are set aside.")
    runnable = [r for r in ok if r["applicable"]]
    if len(runnable) < len(ok):
        steps.append(f"{len(ok) - len(runnable)} more pass but the live app cannot run them yet.")
    winners = [r for r in runnable if r["id"] != "none" and r["win_share"] >= lim.min_win_share]
    if winners:
        rec = max(winners, key=lambda r: (r["net_gain"]["mean"], -r["people_lost_per_100"]["mean"]))
        steps.append(f"{len(winners)} beat sending nothing in at least {lim.min_win_share:.0%} of paired runs; "
                     f"'{rec['name']}' earns the most of those.")
    else:
        rec = next(r for r in rows if r["id"] == "none")
        steps.append(f"None of the remaining strategies beats sending nothing in at least {lim.min_win_share:.0%} of "
                     "paired runs, so the safe recommendation is no reorder reminders.")
    tradeoff = None
    if most["id"] != rec["id"]:
        tradeoff = {"most_profitable": most["id"], "why_not": most["blocked_by"] or
                    (["the live app cannot run it"] if not most["applicable"] else
                     [f"beats sending nothing in only {most['win_share']:.0%} of runs"]),
                    "profit_given_up": round(most["net_gain"]["mean"] - rec["net_gain"]["mean"], 1),
                    "people_protected_per_100": round(most["people_lost_per_100"]["mean"] - rec["people_lost_per_100"]["mean"], 2)}
    return {"label": "SIMULATION: synthetic customers; results depend on the assumptions and limits shown.",
            "conditions": asdict(c), "limits": {k: getattr(lim, k) for k in Limits.__dataclass_fields__},
            "limit_ranges": Limits.RANGES, "rows": rows, "recommended": rec["id"], "steps": steps, "tradeoff": tradeoff}


def check_for_apply(cid: str, c: Conditions, limits: Limits) -> tuple[dict, dict]:
    """Server-side gate for owner approval requests: re-run, refuse anything that breaks a protection."""
    if cid not in BY_ID:
        raise ValueError("unknown strategy")
    if BY_ID[cid]["live"] is None:
        raise ValueError("the live app cannot run this strategy")
    ev = evaluate(c, limits, [cid])
    row = next(r for r in ev["rows"] if r["id"] == cid)
    if not row["feasible"]:
        raise PermissionError("blocked by customer protections: " + "; ".join(row["blocked_by"]))
    return row, ev
