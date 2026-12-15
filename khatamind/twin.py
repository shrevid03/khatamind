"""Digital-twin evaluation: test recommendation/nudge strategies on a synthetic
population of kirana customers *before* using them on real people.

Each twin has staples with personal consumption cycles, a basket size, a responsiveness
to WhatsApp messages, a tolerance for irrelevant messages (it opts out when annoyed)
and a baseline churn hazard. We simulate N days for each strategy with the same random
seed (common random numbers), so differences come from the strategy, not the noise.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .seed import CATALOGUE

PRICES = {c[0]: c[4] for c in CATALOGUE}
POPULAR = ["MILK", "ATTA5", "SUGAR1", "MAGGI", "PARLEG", "TEA250"]
COMPLEMENTS = {"MILK": ["BREAD", "TEA250"], "ATTA5": ["DAL1", "OIL1"], "RICE5": ["DAL1", "GHEE"],
               "TEA250": ["SUGAR1", "PARLEG"], "BREAD": ["BUTTER", "EGGS"], "DAL1": ["RICE5"]}


@dataclass
class Twin:
    id: int
    staples: dict[str, float]          # sku -> cycle days
    last_bought: dict[str, float]
    responsiveness: float               # P(act on a relevant message)
    tolerance: int                      # irrelevant messages before opting out
    churn_hazard: float                 # daily probability of drifting to a competitor
    annoyed: int = 0
    opted_out: bool = False
    churned: bool = False
    satisfaction: float = 0.7
    msgs: int = 0
    orders: int = 0
    spend: float = 0.0
    log: list = field(default_factory=list)


def population(n: int, seed: int) -> list[Twin]:
    rng = random.Random(seed)
    skus = [c[0] for c in CATALOGUE if c[5] > 0]
    out = []
    for i in range(n):
        staples = {s: rng.choice([3, 4, 5, 7, 7, 10, 14, 21]) for s in rng.sample(skus, rng.randint(2, 5))}
        out.append(Twin(i, staples, {s: -rng.uniform(0, c) for s, c in staples.items()},
                        rng.uniform(0.15, 0.6), rng.randint(2, 6), rng.uniform(0.001, 0.006)))
    return out


def _due(t: Twin, day: int) -> list[str]:
    return [s for s, c in t.staples.items() if day - t.last_bought[s] >= c * 0.9]


def strategy_generic(t: Twin, day: int, rng) -> list[str] | None:
    """Weekly broadcast of popular items to everyone."""
    return rng.sample(POPULAR, 2) if day % 7 == 0 else None


def strategy_history(t: Twin, day: int, rng) -> list[str] | None:
    """Weekly message with the customer's own favourites, regardless of timing."""
    return list(t.staples)[:3] if day % 7 == 0 else None


def strategy_agent(t: Twin, day: int, rng) -> list[str] | None:
    """KhataMind: message only when staples are predicted due (cycle model), at most once
    every 3 days, plus one complementary item; silent otherwise."""
    due = _due(t, day)
    if not due or (t.log and day - t.log[-1] < 3):
        return None
    extra = [c for s in due for c in COMPLEMENTS.get(s, []) if c not in t.staples][:1]
    return due + extra


STRATEGIES = {"generic_broadcast": strategy_generic, "purchase_history": strategy_history,
              "context_aware_agent": strategy_agent}


def simulate(strategy: str, n: int = 200, days: int = 90, seed: int = 42) -> dict:
    pop = population(n, seed)
    rng = random.Random(seed + 1)
    fn = STRATEGIES[strategy]
    for day in range(days):
        for tw in pop:
            if tw.churned:
                continue
            if rng.random() < tw.churn_hazard * (1.6 - tw.satisfaction):
                tw.churned = True
                continue
            msg = None if tw.opted_out else fn(tw, day, rng)
            bought: list[str] = []
            if msg:
                tw.msgs += 1
                tw.log.append(day)
                due = set(_due(tw, day))
                relevant = [s for s in msg if s in due]
                if relevant and rng.random() < tw.responsiveness + 0.25:
                    bought = relevant + [s for s in msg if s not in tw.staples and rng.random() < 0.25]
                    tw.satisfaction = min(1, tw.satisfaction + 0.03)
                elif not relevant:
                    tw.annoyed += 1
                    tw.satisfaction = max(0, tw.satisfaction - 0.04)
                    if tw.annoyed >= tw.tolerance:
                        tw.opted_out = True
            # organic walk-in purchase when items run out (some leak to competitors)
            due_now = [s for s in _due(tw, day) if s not in bought and day - tw.last_bought[s] >= tw.staples[s] * 1.15]
            if due_now and rng.random() < 0.55:
                bought += due_now
            if bought:
                tw.orders += 1
                tw.spend += sum(PRICES.get(s, 30) for s in bought)
                for s in bought:
                    if s in tw.staples:
                        tw.last_bought[s] = day
    active = [t for t in pop if not t.churned]
    msgs = sum(t.msgs for t in pop)
    return {
        "strategy": strategy,
        "customers": n, "days": days,
        "revenue": round(sum(t.spend for t in pop)),
        "orders": sum(t.orders for t in pop),
        "messages_sent": msgs,
        "revenue_per_message": round(sum(t.spend for t in pop) / msgs, 1) if msgs else 0,
        "opt_outs": sum(t.opted_out for t in pop),
        "churned": n - len(active),
        "avg_satisfaction": round(sum(t.satisfaction for t in pop) / n, 3),
    }


def compare(n: int = 200, days: int = 90, seed: int = 42) -> list[dict]:
    rows = [simulate(s, n, days, seed) for s in STRATEGIES]
    base = rows[0]["revenue"] or 1
    for r in rows:
        r["revenue_lift_vs_generic_pct"] = round(100 * (r["revenue"] - base) / base, 1)
    return rows


if __name__ == "__main__":  # python -m khatamind.twin
    for r in compare():
        print(r)
