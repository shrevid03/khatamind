"""Digital Twin Lab: try outreach strategies on simulated customers before using them on real people.

SIMULATION. The twin is a stochastic model of a kirana's customers; its numbers show how strategies compare
*under the assumptions on the sliders*, not what a real shop will earn. Every assumption is a parameter.

Model, per customer and day (vectorised over customers with NumPy):

* Each customer has 4 staples with personal consumption cycles. When a staple runs out ("due"), the customer
  buys it here with probability = loyalty (+ uplift if a *relevant* message arrived in the last 2 days, scaled
  down by fatigue; + a boost if there is a discount). Otherwise they may buy it elsewhere (sale lost) or wait.
* Messages cost money (`msg_cost`), raise fatigue, and fatigue raises the chance of opting out and of churning.
  An irrelevant message (nothing is due) gives only a tiny impulse uplift.
* Stock is limited: each product has a weekly capacity (`stock_level` × expected demand). Sales beyond it are
  lost stock-outs.
* Only customers who consented are ever messaged, in every strategy.

Strategies (same random numbers for every strategy, so differences come from the strategy):

  none            no outreach (control)
  broadcast       generic offer to everyone every Monday
  fixed_weekly    a reminder to each customer every 7 days (each customer on their own weekday)
  history_cycle   a reminder at each customer's average shopping cycle
  khatamind       mirrors the live app (engine._schedule_reorder): after each purchase here, ONE reminder is
                  scheduled half a day before the earliest forecast refill, naming the staples due within a day
                  of it (out-of-stock ones skipped). Forecast error = `forecast_mae` (default 3.2 days, measured
                  in evals/FORECAST.md). No further reminder until the customer buys here again.
  discount        no messages, permanent discount on everything

Results: mean and a 90% interval over `reps` replications. Nothing here is tuned so that one strategy wins;
move the sliders and the ranking changes (for example, very low fatigue sensitivity favours broadcast).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .ml.synth import BASE_CYCLE, PRICE

STRATEGIES = ["none", "broadcast", "fixed_weekly", "history_cycle", "khatamind_v1", "khatamind", "discount"]
APPLICABLE = {"none", "fixed_weekly", "history_cycle", "khatamind"}   # strategies the live app can switch to
STAPLES = ["MILK", "BREAD", "EGGS", "ATTA5", "RICE5", "DAL1", "SUGAR1", "OIL1", "TEA250", "MAGGI", "PARLEG",
           "SOAP", "SURF1", "ONION1", "POTATO1", "CURD", "COFFEE", "POHA1", "GHEE", "TOOTHPASTE"]


@dataclass
class Conditions:
    customers: int = 300
    days: int = 90
    reps: int = 20
    consent_rate: float = 0.7        # share of customers who agreed to reminders
    loyalty: float = 0.6             # mean chance a due staple is bought here without any message
    uplift: float = 0.25             # extra chance when a relevant reminder arrived in the last 2 days
    fatigue_sensitivity: float = 1.0 # how fast messages annoy people (0 = never)
    margin: float = 0.15             # gross margin on sales
    msg_cost: float = 0.80           # ₹ per business-initiated WhatsApp message (assumption, set your own)
    discount: float = 0.10           # used by the discount strategy only
    stock_level: float = 1.0         # weekly stock as a multiple of expected demand (<1 = shortages)
    forecast_mae: float = 3.2        # KhataMind's timing error in days (measured: evals/FORECAST.md)
    remind_min_cycle: float = 5.0    # khatamind: only remind about staples with a refill cycle of at least this
    remind_gap: float = 7.0          # khatamind: at least this many days between reorder reminders
    seed: int = 7

    def clamp(self) -> "Conditions":
        self.customers = int(min(max(self.customers, 20), 1000))
        self.days = int(min(max(self.days, 14), 365))
        self.reps = int(min(max(self.reps, 3), 60))
        for f, lo, hi in (("consent_rate", 0, 1), ("loyalty", 0.05, 0.95), ("uplift", 0, 0.7), ("fatigue_sensitivity", 0, 5),
                          ("margin", 0.01, 0.6), ("msg_cost", 0, 10), ("discount", 0, 0.5), ("stock_level", 0.3, 3),
                          ("forecast_mae", 0, 15), ("remind_min_cycle", 0, 30), ("remind_gap", 0, 30)):
            setattr(self, f, float(min(max(getattr(self, f), lo), hi)))
        return self


def _next_nudge(pred: np.ndarray, t: int, eligible: np.ndarray, last_msg: np.ndarray, gap: float) -> np.ndarray:
    """Live-app rule (engine._schedule_reorder): half a day before the earliest eligible refill that is not more
    than 3 days overdue, at least a day from now and at least `gap` days after the last reminder."""
    first = np.where((pred > t - 3) & eligible, pred, np.inf).min(1)
    return np.maximum(np.maximum(first - 0.5, t + 1), last_msg + gap)


def _run_once(strategy: str, c: Conditions, seed: int, record: bool = False) -> dict:
    """One simulated run. record=True also returns a day-by-day log for the animated replay (it draws no extra
    random numbers, so the totals are identical to record=False)."""
    rng = np.random.default_rng(seed)
    log = {"cum_net": [], "msgs": [], "buys": [], "opted": [], "churned": [], "sent_to": [], "bought": [], "opt_new": [], "churn_new": []}
    N, P = c.customers, 4
    sku_idx = np.array([rng.choice(len(STAPLES), P, replace=False) for _ in range(N)])
    price = np.array([[PRICE[STAPLES[j]] for j in row] for row in sku_idx], float)
    cyc = np.array([[BASE_CYCLE[STAPLES[j]] for j in row] for row in sku_idx]) * rng.lognormal(0, 0.3, (N, P))
    cyc = np.maximum(cyc, 1.0)
    due = rng.uniform(0, cyc)
    noise = rng.normal(0, c.forecast_mae * 1.25, (N, P))          # MAE ≈ 0.8·sd for a normal error
    consent = rng.random(N) < c.consent_rate
    loyal = np.clip(rng.beta(6 * c.loyalty, 6 * (1 - c.loyalty), N), 0.02, 0.98)
    cust_cycle = cyc.mean(1)
    next_hist = rng.uniform(0, cust_cycle)
    last_msg = np.full(N, -99.0)
    week_offset = rng.integers(0, 7, N)                             # fixed_weekly: each customer's weekday
    nudge_at = np.full(N, np.inf)                                   # khatamind: the one pending reminder
    # khatamind v2 only reminds about staples people can forget (refill cycle >= min_cycle) and at most once per
    # `gap` days. v1 (min_cycle=0, gap=0) was the first live rule; the twin showed it over-messages (see docs).
    min_cycle, gap = (0.0, 0.0) if strategy == "khatamind_v1" else (c.remind_min_cycle, c.remind_gap)
    eligible = cyc >= min_cycle
    relevant_until = np.full((N, P), -1.0)
    fatigue = np.zeros(N)
    opted = np.zeros(N, bool)
    churned = np.zeros(N, bool)
    weekly_demand = np.zeros(len(STAPLES))
    for row, cr in zip(sku_idx, cyc):
        np.add.at(weekly_demand, row, 7 / cr)
    cap = np.maximum(1, np.round(weekly_demand * c.stock_level))
    used = np.zeros(len(STAPLES))
    # pre-drawn uniforms keep random streams aligned across strategies (common random numbers)
    U = rng.random((c.days, 6, N, P), dtype=np.float32)
    Z = rng.standard_normal((c.days, N, P), dtype=np.float32)
    revenue = profit = msgs = stockouts = lost = 0.0
    optouts_from_msgs = 0
    irrelevant = 0                                                  # messages sent when nothing was (nearly) due
    to_non_consenting = 0                                           # must stay 0 in every strategy
    week_msgs = np.zeros(N)
    max_week_msgs = 0
    disc = c.discount if strategy == "discount" else 0.0
    for t in range(c.days):
        day_buy = np.zeros(N, bool)
        churn_before = churned.copy()
        opt_before = opted.copy()
        if t % 7 == 0:
            used[:] = 0
            week_msgs[:] = 0
        reachable = consent & ~opted & ~churned
        # ---------------- who gets a message today, and is it about something that is due?
        if strategy == "broadcast":
            send = reachable & (t % 7 == 0)
        elif strategy == "broadcast_2x":                 # strategy check only: Monday and Thursday offers
            send = reachable & (t % 7 in (0, 3))
        elif strategy == "fixed_weekly":
            send = reachable & ((t - week_offset) % 7 == 0)
        elif strategy == "history_cycle":
            send = reachable & (t >= next_hist)
            next_hist = np.where(send, t + cust_cycle, next_hist)
        elif strategy.startswith("khatamind"):
            pred = due + noise
            if t == 0:                                   # customers already have history when the lab starts
                nudge_at = _next_nudge(pred, t, eligible, last_msg, gap)
            in_stock = (used[sku_idx] < cap[sku_idx])
            ok = (pred > t - 3) & eligible
            first = np.where(ok, pred, np.inf).min(1)
            want = (pred <= first[:, None] + 1) & ok & in_stock
            send = reachable & (t >= nudge_at) & want.any(1)
            nudge_at = np.where(t >= nudge_at, np.inf, nudge_at)   # fired (or nothing to say): wait for next order
        else:
            send = np.zeros(N, bool)
        if send.any():
            last_msg = np.where(send, t, last_msg)
            msgs += send.sum()
            near = np.abs(due - t) <= 1.5          # a message helps only if the staple is (nearly) due
            if strategy.startswith("khatamind"):
                near &= want                       # the message names only the staples it predicts
            irrelevant += int((send & ~near.any(1)).sum())
            to_non_consenting += int((send & ~consent).sum())
            week_msgs += send
            max_week_msgs = max(max_week_msgs, int(week_msgs.max()))
            relevant_until = np.where(send[:, None] & near, t + 2, relevant_until)
            fatigue = fatigue + send * 0.15 * c.fatigue_sensitivity * np.where(near.any(1), 0.5, 1.0)
            p_opt = 0.002 + 0.08 * fatigue ** 2
            new_opt = send & (U[t, 0, :, 0] < p_opt)
            optouts_from_msgs += int(new_opt.sum())
            opted |= new_opt
        # ---------------- purchases of due staples
        is_due = (due <= t) & ~churned[:, None]
        if is_due.any():
            boost = np.where(relevant_until >= t, c.uplift * np.clip(1 - fatigue, 0, 1)[:, None], 0.0)
            boost += 0.02 * send[:, None]                                      # small impulse effect
            p_here = np.clip(loyal[:, None] + boost + (0.10 if disc else 0.0), 0, 0.99)
            buy_here = is_due & (U[t, 1] < p_here)
            # stock check: within each product, customers are served in random order until stock runs out
            nn, kk = np.nonzero(buy_here)
            if len(nn):
                sk = sku_idx[nn, kk]
                order = np.lexsort((U[t, 5][nn, kk], sk))
                sk_sorted = sk[order]
                first = np.searchsorted(sk_sorted, sk_sorted, side="left")
                rank = np.arange(len(sk_sorted)) - first
                ok_sorted = rank < (cap - used)[sk_sorted]
                ok = np.empty_like(ok_sorted)
                ok[order] = ok_sorted
                used += np.bincount(sk[ok], minlength=len(used))
                amt = price[nn[ok], kk[ok]] * (1 - disc)
                revenue += float(amt.sum())
                profit += float((amt - price[nn[ok], kk[ok]] * (1 - c.margin)).sum())
                stockouts += int((~ok).sum())
                buy_here[nn[~ok], kk[~ok]] = False
            day_buy = buy_here.any(1)
            elsewhere = is_due & ~buy_here & (U[t, 2] < 0.5)
            lost += float((price * elsewhere).sum())
            resolved = buy_here | elsewhere
            due = np.where(resolved, t + cyc * np.exp(0.2 * (U[t, 3] - 0.5) * 3.46), due)
            noise = np.where(resolved, Z[t] * c.forecast_mae * 1.25, noise)
            relevant_until = np.where(resolved, -1, relevant_until)
            if strategy.startswith("khatamind"):
                bought = buy_here.any(1)
                nudge_at = np.where(bought, _next_nudge(due + noise, t, eligible, last_msg, gap), nudge_at)
        fatigue *= 0.95
        churned |= U[t, 4, :, 0] < (0.0004 + 0.004 * fatigue)
        if record:
            sent_today = send if send is not None else np.zeros(N, bool)
            log["cum_net"].append(round(profit - msgs * c.msg_cost, 1))
            log["msgs"].append(int(msgs)); log["opted"].append(int(opted.sum())); log["churned"].append(int(churned.sum()))
            log["buys"].append(int(day_buy.sum()))
            log["sent_to"].append(np.flatnonzero(sent_today).tolist())
            log["bought"].append(np.flatnonzero(day_buy).tolist())
            log["opt_new"].append(np.flatnonzero(opted & ~opt_before).tolist())
            log["churn_new"].append(np.flatnonzero(churned & ~churn_before).tolist())
    cost = msgs * c.msg_cost
    out = {"revenue": revenue, "gross_profit": profit, "message_cost": cost, "net_profit": profit - cost,
            "messages": msgs, "opt_outs": optouts_from_msgs, "churned": int(churned.sum()),
            "stockouts": stockouts, "sales_lost_to_other_shops": lost,
            "reachable": int(consent.sum()), "irrelevant_messages": irrelevant, "max_messages_one_week": max_week_msgs,
            "messages_to_non_consenting": to_non_consenting}
    if record:
        out["log"] = log
        out["consent"] = np.flatnonzero(consent).tolist()
    return out


def run_lab(c: Conditions | None = None, strategies: list[str] | None = None) -> dict:
    c = (c or Conditions()).clamp()
    strategies = [s for s in (strategies or STRATEGIES) if s in STRATEGIES]
    reps = {s: [_run_once(s, c, c.seed * 1000 + r) for r in range(c.reps)] for s in strategies}
    rows = []
    base = np.array([x["net_profit"] for x in reps["none"]]) if "none" in reps else None
    for s, rs in reps.items():
        row = {"strategy": s, "applicable": s in APPLICABLE}
        for k in rs[0]:
            v = np.array([x[k] for x in rs], float)
            row[k] = {"mean": round(float(v.mean()), 1), "p5": round(float(np.percentile(v, 5)), 1),
                      "p95": round(float(np.percentile(v, 95)), 1)}
        if base is not None:
            d = np.array([x["net_profit"] for x in rs]) - base           # paired: same seeds
            row["net_profit_vs_none"] = {"mean": round(float(d.mean()), 1), "p5": round(float(np.percentile(d, 5)), 1),
                                         "p95": round(float(np.percentile(d, 95)), 1)}
        rows.append(row)
    best = max(rows, key=lambda r: r["net_profit"]["mean"])
    return {"conditions": asdict(c), "strategies": rows, "best_by_net_profit": best["strategy"],
            "label": "SIMULATION: synthetic customers; results depend on the assumptions shown."}


def replay(c: Conditions | None = None, strategies: list[str] | None = None) -> dict:
    """Day-by-day view for the animated Twin Lab on the website (SIMULATION).

    * `floor`: the event log of the FIRST paired run per strategy (who got a message, who bought, who opted out
      or left), used to animate individual synthetic customers. One run is an illustration.
    * `race`: profit vs sending nothing, day by day, as the mean and 90% interval over ALL `reps` paired runs.
      Its last day equals run_lab's net_profit_vs_none, so the animation and the evidence table agree."""
    c = (c or Conditions()).clamp()
    c.customers = min(c.customers, 600)
    strategies = [s for s in (strategies or STRATEGIES) if s in STRATEGIES]
    if "none" not in strategies:
        strategies = ["none"] + strategies
    runs = {s: [_run_once(s, c, c.seed * 1000 + r, record=True) for r in range(c.reps)] for s in strategies}
    base = np.array([r["log"]["cum_net"] for r in runs["none"]])
    out = {}
    for s, rs in runs.items():
        d = np.array([r["log"]["cum_net"] for r in rs]) - base                     # paired, per day
        first = rs[0]["log"]
        out[s] = {"race": {"mean": np.round(d.mean(0), 1).tolist(), "p5": np.round(np.percentile(d, 5, 0), 1).tolist(),
                           "p95": np.round(np.percentile(d, 95, 0), 1).tolist()},
                  "floor": {k: first[k] for k in ("sent_to", "bought", "opt_new", "churn_new", "msgs", "opted", "churned", "buys")},
                  "final": {"vs_none": round(float(d[:, -1].mean()), 1), "messages": round(float(np.mean([r["messages"] for r in rs])), 1),
                            "opt_outs": round(float(np.mean([r["opt_outs"] for r in rs])), 1),
                            "churned": round(float(np.mean([r["churned"] for r in rs])), 1)},
                  "applicable": s in APPLICABLE}
    return {"conditions": asdict(c), "customers": c.customers, "days": c.days, "reps": c.reps,
            "consent": runs["none"][0]["consent"], "strategies": out,
            "label": "SIMULATION on synthetic customers. Dots show one run; the race shows the mean and 90% interval "
                     "over all paired runs."}


def compare(n: int = 200, days: int = 90, seed: int = 42) -> list[dict]:
    """Back-compatible summary used by the demo script."""
    lab = run_lab(Conditions(customers=n, days=days, seed=seed, reps=5))
    return [{"strategy": r["strategy"], "net_profit": r["net_profit"]["mean"], "revenue": r["revenue"]["mean"],
             "messages": r["messages"]["mean"], "opt_outs": r["opt_outs"]["mean"]} for r in lab["strategies"]]
