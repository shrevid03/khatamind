"""Basket reconstruction + deterministic budget optimisation.

Flagship flow: "Pichle mahine wala samaan repeat kar do, sugar hata dena aur budget 1500 ke andar rakhna."

The LLM (or rule parser) only extracts *what the customer asked*: which past basket, what to remove, the budget.
Everything that touches money or stock happens here, deterministically and explainably:

  1. reconstruct the referenced basket from the ledger (never invented)
  2. apply exclusions
  3. stock check -> partial quantity, or substitute from the same substitute group, or drop
  4. if over budget: (a) swap to cheaper equivalents, biggest saving first
                     (b) reduce quantities of lower-priority items
                     (c) drop lowest-priority items
     stopping as soon as the basket fits
  5. return the basket + a list of human-readable changes for the customer to confirm
"""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass, field

from .db import DB
from .seed import SUBSTITUTES

DAY = 86400
ESSENTIAL = {"staples": 3.0, "dairy": 2.5, "vegetables": 2.5, "beverages": 1.5, "personal": 1.2, "home": 1.0,
             "pooja": 0.8, "bakery": 1.5, "snacks": 0.6}


@dataclass
class Change:
    kind: str       # removed | substituted | unavailable | partial | cheaper | reduced | dropped
    sku: str
    detail: dict = field(default_factory=dict)


@dataclass
class BasketPlan:
    source: str                   # e.g. "order on 22 Nov (10 items, ₹2,536)"
    source_ts: float | None
    items: list[dict]             # [{sku, qty, price}]
    changes: list[Change]
    original_total: float
    total: float
    budget: float | None

    @property
    def within_budget(self) -> bool:
        return self.budget is None or self.total <= self.budget + 1e-6


def substitutes_for(sku: str) -> set[str]:
    for g in SUBSTITUTES:
        if sku in g:
            return g - {sku}
    return set()


def past_basket(db: DB, phone: str, period: str = "last_month", now: float | None = None) -> tuple[list[dict], float | None]:
    """The basket the customer is referring to.
    last_order -> their most recent purchase; last_month -> their biggest (stock-up) order in the last ~35 days."""
    now = now or time.time()
    rows = db.q("SELECT * FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale') AND status='confirmed' "
                "AND ts>=? ORDER BY ts DESC", (phone, now - (35 if period == "last_month" else 120) * DAY))
    for r in rows:
        r["items"] = json.loads(r["items"] or "[]")
    rows = [r for r in rows if r["items"]]
    if not rows:
        return [], None
    pick = rows[0] if period == "last_order" else max(rows, key=lambda r: (len(r["items"]), sum(i["qty"] * i["price"] for i in r["items"])))
    return [{"sku": i["sku"], "qty": i["qty"]} for i in pick["items"]], pick["ts"]


def priorities(db: DB, phone: str) -> dict[str, float]:
    """How much this customer needs each SKU: purchase frequency x essentialness of the category."""
    freq = Counter()
    for r in db.q("SELECT items FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale') AND status='confirmed'", (phone,)):
        for i in json.loads(r["items"] or "[]"):
            freq[i["sku"]] += 1
    cats = {p["sku"]: p["category"] for p in db.products()}
    return {s: ESSENTIAL.get(cats.get(s, ""), 1.0) * (1 + 0.5 * math.log1p(freq[s])) for s in cats}


def plan_basket(db: DB, phone: str, *, period: str = "last_month", exclude: set[str] | None = None,
                budget: float | None = None, base_items: list[dict] | None = None) -> BasketPlan:
    exclude = exclude or set()
    products = {p["sku"]: p for p in db.products()}
    if base_items is None:
        base_items, ts = past_basket(db, phone, period)
    else:
        ts = None
    prio = priorities(db, phone)
    changes: list[Change] = []
    original_total = sum(products[i["sku"]]["price"] * i["qty"] for i in base_items if i["sku"] in products)

    # 1-2. exclusions (an excluded SKU can never come back as a substitute)
    blocked = set(exclude)
    items: list[dict] = []
    for it in base_items:
        if it["sku"] in exclude:
            changes.append(Change("removed", it["sku"], {"qty": it["qty"]}))
        else:
            items.append(dict(it))

    # 3. stock
    in_basket = {i["sku"] for i in items}
    checked: list[dict] = []
    for it in items:
        p = products.get(it["sku"])
        if p is None:
            continue
        if p["stock"] >= it["qty"]:
            checked.append(it)
        elif p["stock"] > 0:
            changes.append(Change("partial", it["sku"], {"wanted": it["qty"], "got": p["stock"]}))
            checked.append({**it, "qty": p["stock"]})
        else:
            subs = sorted((s for s in substitutes_for(it["sku"]) if s in products and s not in blocked
                           and s not in in_basket and products[s]["stock"] >= it["qty"]),
                          key=lambda s: abs(products[s]["price"] - p["price"]))
            if subs:
                changes.append(Change("substituted", it["sku"], {"to": subs[0], "reason": "out_of_stock"}))
                checked.append({"sku": subs[0], "qty": it["qty"]})
                in_basket.add(subs[0])
            else:
                changes.append(Change("unavailable", it["sku"], {}))
    items = checked
    for it in items:
        it["price"] = products[it["sku"]]["price"]

    def total() -> float:
        return round(sum(i["qty"] * i["price"] for i in items), 2)

    for it in items:
        it.setdefault("orig", it["sku"])

    # 4. budget: one greedy optimiser over three kinds of moves, always taking the move that loses the least
    #    customer value per rupee saved. Value of an item = priority of what they originally asked for;
    #    extra units are worth less than the first (diminishing returns), a brand swap costs a little.
    SWAP_LOSS, EXTRA_UNIT = 0.15, 0.4
    while budget is not None and total() > budget and items:
        moves = []
        for idx, it in enumerate(items):
            pr = prio.get(it["orig"], 1.0)
            if not it.get("_swapped"):
                for s in substitutes_for(it["sku"]):
                    q = products.get(s)
                    if q and s not in blocked and s not in in_basket and q["stock"] >= it["qty"] and q["price"] < it["price"]:
                        moves.append((SWAP_LOSS * pr / ((it["price"] - q["price"]) * it["qty"]), "swap", idx, s))
            if it["qty"] > 1:
                moves.append((EXTRA_UNIT * pr / it["price"], "reduce", idx, None))
            moves.append((pr * (1 + EXTRA_UNIT * (it["qty"] - 1)) / (it["price"] * it["qty"]), "drop", idx, None))
        _, kind, idx, s = min(moves, key=lambda m: (m[0], m[1], m[2]))
        it = items[idx]
        if kind == "swap":
            changes.append(Change("cheaper", it["sku"], {"to": s, "saving": round((it["price"] - products[s]["price"]) * it["qty"], 2)}))
            in_basket.add(s)
            items[idx] = {"sku": s, "qty": it["qty"], "price": products[s]["price"], "orig": it["orig"], "_swapped": True}
        elif kind == "reduce":
            it["qty"] -= 1
            prev = next((c for c in changes if c.kind == "reduced" and c.sku == it["sku"]), None)
            if prev:
                prev.detail["to"] = it["qty"]
            else:
                changes.append(Change("reduced", it["sku"], {"from": it["qty"] + 1, "to": it["qty"]}))
        else:
            items.pop(idx)
            changes.append(Change("dropped", it["sku"], {"qty": it["qty"], "saving": it["qty"] * it["price"]}))
    # 5. spend leftover budget: put back dropped/reduced units that now fit, highest priority first
    if budget is not None:
        for c in sorted([c for c in changes if c.kind in {"dropped", "reduced"}], key=lambda c: -prio.get(c.sku, 1)):
            p = products[c.sku]
            if c.kind == "dropped" and p["stock"] >= 1 and total() + p["price"] <= budget:
                q = 1
                while q < c.detail["qty"] and total() + p["price"] * (q + 1) <= budget:
                    q += 1
                items.append({"sku": c.sku, "qty": q, "price": p["price"]})
                changes.remove(c) if q == c.detail["qty"] else changes.__setitem__(
                    changes.index(c), Change("reduced", c.sku, {"from": c.detail["qty"], "to": q}))
    for it in items:
        it.pop("_swapped", None)
        it.pop("orig", None)
    return BasketPlan("", ts, items, changes, round(original_total, 2), total(), budget)


# ------------------------------------------------------------------ request parsing (rules)
REPEAT = [r"repeat", r"wahi", r"wohi", r"pichl[eai]", r"roz\s*(?:ka|wala|wali)", r"रोज़?\s*(?:का|वाला|वाली)",
          r"hamesha\s*(?:ka|wala|wali)", r"हमेशा\s*(?:का|वाला|वाली)", r"usual", r"regular\s*(?:wala|order|saman)", r"har\s*mahine\s*(?:ka|wala|wali)", r"every month", r"monthly", r"last (time|month|order)", r"dobara", r"same as (last|before)",
          r"पिछल", r"वही", r"दोबारा", r"फिर से", r"மறுபடியும்", r"கடந்த", r"मागच"]
MONTH = [r"mahine", r"month", r"महीन", r"மாத", r"महिन"]
EXCL = r"(?:hata|hatao|hatana|hata dena|nikal|nikaal|mat|nahi chahiye|nahi|nahin|not|without|remove|skip|no|बिना|हटा|मत|नहीं|வேண்டாம்|नको)"
BUDGET = [r"budget\s*(?:₹|rs\.?)?\s*(\d{3,6})", r"(\d{3,6})\s*(?:₹|rs\.?|rupe\w*)?\s*(?:ke andar|tak|ke niche|se kam|ke bheetar|के अंदर|तक|க்குள்|च्या आत)",
          r"under\s*(?:₹|rs\.?)?\s*(\d{3,6})", r"within\s*(?:₹|rs\.?)?\s*(\d{3,6})", r"बजट\s*(\d{3,6})", r"(?:₹|rs\.?)\s*(\d{3,6})"]
DEVA = str.maketrans("०१२३४५६७८९", "0123456789")


def parse_repeat_request(text: str, products: list[dict]) -> dict | None:
    t = text.lower().translate(DEVA)
    if not any(re.search(p, t) for p in REPEAT):
        return None
    period = "last_month" if any(re.search(p, t) for p in MONTH) else "last_order"
    budget = None
    for p in BUDGET:
        m = re.search(p, t)
        if m:
            budget = float(m.group(1))
            break
    exclude: set[str] = set()
    aliases = sorted(((a.lower(), p["sku"]) for p in products for a in p["aliases"]), key=lambda x: -len(x[0]))
    for clause in re.split(r",|\baur\b|\band\b|और|;|\.|\bpar\b|\bbut\b|\blekin\b|\bmagar\b|(?<![\u0900-\u097F])(?:पर|लेकिन|मगर)(?![\u0900-\u097F])", t):
        if re.search(EXCL, clause):
            for a, sku in aliases:
                if re.search(rf"(?<![a-zऀ-ॿ]){re.escape(a)}(?![a-z])", clause):
                    exclude.add(sku)
                    break
    return {"period": period, "budget": budget, "exclude": sorted(exclude)}
