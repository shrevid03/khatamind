"""Customer intelligence from the khata: purchase cycle, favourites, segments,
reorder predictions, recommendations and the AI sales-manager digest."""
from __future__ import annotations

import json
import statistics
import time
from collections import Counter
from dataclasses import dataclass

from .db import DB
from .lang import rupees

DAY = 86400


@dataclass
class Profile:
    phone: str
    name: str
    balance: float
    visits: int
    ltv: float
    favourites: list[str]
    cycle_days: float | None
    days_since_last: float | None
    next_due_in_days: float | None
    segment: str
    reorder_score: float  # 0-1, likelihood of buying in the next 2 days


def purchases(db: DB, phone: str) -> list[dict]:
    rows = db.q("SELECT * FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale') AND status='confirmed' "
                "ORDER BY ts", (phone,))
    for r in rows:
        r["items"] = json.loads(r["items"] or "[]")
    return rows


def profile(db: DB, phone: str, now: float | None = None) -> Profile:
    now = now or time.time()
    c = db.customer(phone) or {"name": phone}
    ps = purchases(db, phone)
    fav = Counter()
    ltv = 0.0
    for p in ps:
        for i in p["items"]:
            fav[i["sku"]] += i.get("qty", 1)
            ltv += i.get("qty", 1) * i.get("price", 0)
    gaps = [(b["ts"] - a["ts"]) / DAY for a, b in zip(ps, ps[1:]) if b["ts"] - a["ts"] > 0.5 * DAY]
    cycle = statistics.median(gaps) if gaps else None
    since = (now - ps[-1]["ts"]) / DAY if ps else None
    due = (cycle - since) if (cycle and since is not None) else None
    if not ps:
        seg = "new"
    elif since is not None and cycle and since > max(3 * cycle, 30):
        seg = "dormant"
    elif since is not None and cycle and since > 1.8 * cycle:
        seg = "at_risk"
    elif len(ps) >= 8 and ltv > 3000:
        seg = "champion"
    else:
        seg = "regular"
    score = 0.0
    if due is not None:
        score = max(0.0, min(1.0, 1 - abs(due) / max(cycle, 1))) if seg not in {"dormant"} else 0.05
    return Profile(phone, c.get("name") or phone, db.balance(phone), len(ps), round(ltv, 0),
                   [s for s, _ in fav.most_common(4)], cycle, since, due, seg, round(score, 2))


def all_profiles(db: DB) -> list[Profile]:
    return [profile(db, c["phone"]) for c in db.customers()]


def usual_order(db: DB, phone: str, max_items: int = 4) -> list[dict]:
    """The customer's typical basket: their favourite SKUs with their usual quantity."""
    qty: dict[str, list[float]] = {}
    for p in purchases(db, phone)[-8:]:
        for i in p["items"]:
            qty.setdefault(i["sku"], []).append(i.get("qty", 1))
    ranked = sorted(qty.items(), key=lambda kv: -len(kv[1]))[:max_items]
    return [{"sku": s, "qty": max(1, round(statistics.median(q)))} for s, q in ranked]


def recommend(db: DB, phone: str, basket_skus: set[str], k: int = 2) -> list[str]:
    """Context-aware recommendation: the customer's own staples missing from this basket,
    then items often bought together with the basket across all customers."""
    own = [s for s in profile(db, phone).favourites if s not in basket_skus]
    if len(own) >= k:
        return own[:k]
    co = Counter()
    for row in db.q("SELECT items FROM ledger WHERE kind IN ('credit_sale','upi_sale')"):
        skus = {i["sku"] for i in json.loads(row["items"] or "[]")}
        if skus & basket_skus:
            co.update(skus - basket_skus)
    stock = {p["sku"]: p["stock"] for p in db.products()}
    extra = [s for s, _ in co.most_common(10) if s not in own and stock.get(s, 0) > 0]
    return (own + extra)[:k]


def sales_today(db: DB) -> dict:
    start = time.time() - (time.time() + 19800) % DAY  # IST midnight
    rows = db.q("SELECT * FROM ledger WHERE kind IN ('credit_sale','upi_sale') AND ts>=? AND status='confirmed'", (start,))
    total = credit = 0.0
    for r in rows:
        amt = sum(i.get("qty", 1) * i.get("price", 0) for i in json.loads(r["items"] or "[]"))
        total += amt
        credit += amt if r["kind"] == "credit_sale" else 0
    collected = -sum(r["amount"] for r in db.q("SELECT amount FROM ledger WHERE kind='payment' AND ts>=? AND status='confirmed'", (start,)))
    return {"orders": len(rows), "total": total, "on_credit": credit, "collected": collected}


def digest(db: DB) -> str:
    profs = all_profiles(db)
    s = sales_today(db)
    owed = sorted([p for p in profs if p.balance > 0], key=lambda p: -p.balance)
    due = sorted([p for p in profs if p.next_due_in_days is not None and -2 <= p.next_due_in_days <= 1
                  and p.segment != "dormant"], key=lambda p: -p.reorder_score)
    risk = [p for p in profs if p.segment in {"at_risk", "dormant"}]
    low = [p for p in db.products() if p["stock"] <= 5]
    open_esc = db.q("SELECT id, kind, summary FROM escalations WHERE status='open'")
    lines = [
        "📊 KhataMind daily digest",
        f"Aaj ki bikri: {rupees(s['total'])} ({s['orders']} orders) | udhaar mein: {rupees(s['on_credit'])} | wapas aaya: {rupees(s['collected'])}",
        f"Kul udhaar baaki: {rupees(sum(p.balance for p in owed))} ({len(owed)} customers)",
    ]
    if owed:
        lines.append("Top udhaar: " + ", ".join(f"{p.name} {rupees(p.balance)}" for p in owed[:3]))
    if due:
        lines.append("🛒 Kal order kar sakte hain: " + ", ".join(f"{p.name} ({int(p.reorder_score * 100)}%)" for p in due[:5]))
    if risk:
        lines.append("⚠️ Kaafi din se nahi aaye: " + ", ".join(f"{p.name} ({int(p.days_since_last or 0)} din)" for p in risk[:3]))
    if low:
        lines.append("📦 Stock kam: " + ", ".join(f"{p['name']} ({int(p['stock'])})" for p in low[:5]))
    if open_esc:
        lines.append(f"🛡️ {len(open_esc)} approvals pending: " + "; ".join(f"#{e['id']} {e['kind']}" for e in open_esc[:3])
                     + " (reply \"approve <id>\" / \"reject <id>\")")
    return "\n".join(lines)
