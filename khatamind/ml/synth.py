"""Synthetic kirana market for model experiments (SYNTHETIC DATA: describes the simulator, not real shops).

Why a generator: one demo shop has 10 customers, far too few to train or compare models. This module simulates
a neighbourhood of households buying from the same 35-product catalogue over ~8 months, with:

* hidden household types (north-Indian family, south-Indian family, Maharashtrian family, bachelor,
  elderly couple, snack-heavy family) that shape which staples a household buys. Models never see the type.
* per-household, per-product replenishment cycles (lognormal noise around a product base cycle, scaled by
  household size), forgetting, and occasional stock-up trips;
* product adoption over time: 70% of adoptions follow the household type, 30% are random, so co-purchase
  structure exists but is noisy;
* impulse buys, complementary items (tea → biscuits, poha → onion), a Diwali spike, and customers who join late
  (cold start).

Nothing here is tuned to favour a particular model. The parameters were set once, before any model was run,
and the random seed is fixed so every experiment is reproducible.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..seed import CATALOGUE

SKUS = [c[0] for c in CATALOGUE]
PRICE = {c[0]: c[4] for c in CATALOGUE}
CATEGORY = {c[0]: c[6] for c in CATALOGUE}

# Base replenishment cycle (days) for a 4-person household.
BASE_CYCLE = {
    "MILK": 1.5, "BREAD": 3, "EGGS": 5, "CURD": 3, "PANEER": 7, "BUTTER": 10, "ATTA5": 12, "ATTALOOSE": 12,
    "RICE5": 14, "SONA5": 14, "DAL1": 10, "SUGAR1": 10, "SALT1": 30, "OIL1": 15, "OILSTORE": 15, "MUSTARD1": 20,
    "TEA250": 14, "TEAPREM": 14, "COFFEE": 20, "MAGGI": 5, "PARLEG": 4, "CHIPS": 4, "SOAP": 20, "SHAMPOO": 15,
    "TOOTHPASTE": 30, "SURF1": 25, "VIM": 20, "AGARBATTI": 20, "ONION1": 5, "POTATO1": 5, "TOMATO1": 4,
    "SUJI": 15, "POHA1": 12, "BESAN": 20, "GHEE": 30,
}
COMMON = ["MILK", "SALT1", "SOAP", "TOOTHPASTE", "ONION1", "POTATO1", "TOMATO1", "SURF1", "SUGAR1"]
TYPES = {
    # name: (share, household size range, staple probabilities beyond COMMON)
    "north_family": (0.28, (3, 6), {"ATTA5": .8, "ATTALOOSE": .3, "DAL1": .8, "OIL1": .5, "MUSTARD1": .4, "TEA250": .8,
                                     "PARLEG": .5, "PANEER": .4, "BESAN": .4, "GHEE": .5, "CURD": .5, "VIM": .5}),
    "south_family": (0.2, (3, 5), {"RICE5": .6, "SONA5": .6, "DAL1": .7, "CURD": .8, "COFFEE": .7, "OIL1": .6,
                                    "SUJI": .6, "GHEE": .3, "VIM": .5, "AGARBATTI": .5}),
    "maharashtrian_family": (0.15, (3, 5), {"POHA1": .8, "ATTA5": .5, "RICE5": .4, "OILSTORE": .6, "TEA250": .7,
                                             "BESAN": .5, "SUJI": .4, "PARLEG": .4, "VIM": .4}),
    "bachelor": (0.17, (1, 2), {"MAGGI": .9, "EGGS": .7, "BREAD": .8, "CHIPS": .6, "TEA250": .4, "COFFEE": .3,
                                 "SHAMPOO": .5, "PARLEG": .4}),
    "elderly_couple": (0.1, (2, 2), {"ATTA5": .6, "DAL1": .7, "TEA250": .6, "TEAPREM": .3, "PARLEG": .6,
                                      "AGARBATTI": .7, "CURD": .5, "SUJI": .3}),
    "snacker_family": (0.1, (3, 5), {"MAGGI": .7, "CHIPS": .8, "PARLEG": .6, "BREAD": .7, "BUTTER": .6, "EGGS": .5,
                                      "PANEER": .3, "ATTA5": .5, "OILSTORE": .5}),
}
COMPLEMENTS = {"TEA250": ("PARLEG", .3), "TEAPREM": ("PARLEG", .3), "POHA1": ("ONION1", .4), "BREAD": ("BUTTER", .2),
               "MAGGI": ("EGGS", .15), "DAL1": ("RICE5", .15), "BESAN": ("OIL1", .2), "COFFEE": ("SUGAR1", .2)}
DIWALI_DAY = 200
DIWALI_ITEMS = {"GHEE": .35, "SUGAR1": .3, "BESAN": .3, "AGARBATTI": .4, "SUJI": .15}


@dataclass
class Household:
    id: int
    htype: str
    size: int
    join_day: int
    cycles: dict = field(default_factory=dict)       # sku -> personal cycle (days)
    next_due: dict = field(default_factory=dict)     # sku -> day


@dataclass
class Market:
    households: list[Household]
    tx: list[tuple[int, int, str, int]]   # (household id, day, sku, qty) - one row per item per visit
    days: int

    def baskets(self) -> list[tuple[int, int, list[str]]]:
        out: dict[tuple[int, int], list[str]] = {}
        for h, d, s, _ in self.tx:
            out.setdefault((h, d), []).append(s)
        return [(h, d, items) for (h, d), items in sorted(out.items(), key=lambda x: (x[0][1], x[0][0]))]


def simulate(n: int = 400, days: int = 240, seed: int = 2026) -> Market:
    rng = np.random.default_rng(seed)
    names = list(TYPES)
    shares = np.array([TYPES[t][0] for t in names])
    hhs: list[Household] = []
    for i in range(n):
        t = names[rng.choice(len(names), p=shares / shares.sum())]
        lo, hi = TYPES[t][1]
        size = int(rng.integers(lo, hi + 1))
        join = 0 if rng.random() < 0.8 else int(rng.integers(30, days - 20))   # 20% join later (cold start)
        h = Household(i, t, size, join)
        for sku in COMMON:
            if rng.random() < 0.75:
                _adopt(h, sku, rng, join)
        for sku, p in TYPES[t][2].items():
            if rng.random() < p * 0.7:          # start with most, adopt the rest over time
                _adopt(h, sku, rng, join)
        hhs.append(h)

    tx: list[tuple[int, int, str, int]] = []
    for day in range(days):
        for h in hhs:
            if day < h.join_day:
                continue
            # adoption of a new product: type-driven 70%, random 30%
            if rng.random() < 0.012:
                pool = [s for s, p in TYPES[h.htype][2].items() if s not in h.cycles] if rng.random() < 0.7 else \
                       [s for s in SKUS if s not in h.cycles]
                if pool:
                    _adopt(h, pool[int(rng.integers(len(pool)))], rng, day)
            due = [s for s, d in h.next_due.items() if d <= day]
            topup = rng.random() < 0.04
            if not due and not topup:
                continue
            basket: dict[str, int] = {}
            for s in due:
                if rng.random() < 0.85:          # sometimes they forget or buy elsewhere
                    basket[s] = 1 if rng.random() < 0.8 else 2
                    h.next_due[s] = day + max(1, int(round(h.cycles[s] * rng.lognormal(0, 0.2) * basket[s])))
                else:
                    h.next_due[s] = day + int(rng.integers(1, 4))
            for s in list(basket):                # complements
                comp = COMPLEMENTS.get(s)
                if comp and rng.random() < comp[1]:
                    basket.setdefault(comp[0], 1)
            if rng.random() < 0.15:               # impulse buy
                s = SKUS[int(rng.integers(len(SKUS)))]
                basket.setdefault(s, 1)
            if DIWALI_DAY - 7 <= day <= DIWALI_DAY:   # festival spike
                for s, p in DIWALI_ITEMS.items():
                    if rng.random() < p / 7:
                        basket.setdefault(s, 1)
            if not basket and topup:
                basket[SKUS[int(rng.integers(len(SKUS)))]] = 1
            for s, q in basket.items():
                tx.append((h.id, day, s, q))
    return Market(hhs, tx, days)


def _adopt(h: Household, sku: str, rng: np.random.Generator, day: int) -> None:
    size_factor = 4 / max(1, h.size) if CATEGORY.get(sku) not in {"personal", "home", "pooja"} else 1.0
    cyc = BASE_CYCLE[sku] * math.sqrt(size_factor) * float(rng.lognormal(0, 0.3))
    h.cycles[sku] = max(1.0, cyc)
    h.next_due[sku] = day + int(rng.integers(0, max(1, int(cyc)) + 1))
