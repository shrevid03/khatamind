"""Per-product replenishment forecasts for the live app (which staple will this customer need, and when).

Uses the model chosen in evals/forecast_eval.py (gradient boosting, global across customer-product series,
TRAINED ON SYNTHETIC DATA). Because the model reads only lag features (recent gaps and quantities), it applies to
the shop's own series without retraining. It trains in a background thread at start-up; until it is ready, or if
scikit-learn is missing, the median-of-recent-gaps baseline answers and every forecast says which model made it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

import numpy as np

from .forecast import GBM, Median, make_examples
from .synth import SKUS, simulate

log = logging.getLogger("khatamind.forecast")
DAY = 86400
_state = {"model": None, "name": "median", "status": "not started"}
_lock = threading.Lock()


def _train(n: int, days: int):
    try:
        t0 = time.time()
        _state["status"] = "training"
        m = simulate(n=n, days=days)
        ser: dict = {}
        idx = {s: i for i, s in enumerate(SKUS)}
        for h, d, s, q in m.tx:
            ser.setdefault((h, idx[s]), []).append((d, q))
        tr, _ = make_examples({k: sorted(v) for k, v in ser.items() if len(v) >= 3}, days, days)
        model = GBM(len(SKUS)).fit(tr)
        with _lock:
            _state.update(model=model, name="gbm", status=f"ready ({len(tr):,} synthetic examples, {time.time() - t0:.1f}s)")
        log.info("replenishment model %s", _state["status"])
    except Exception as e:  # noqa: BLE001 - keep the median fallback
        _state["status"] = f"fallback to median ({type(e).__name__}: {e})"
        log.warning("replenishment model unavailable: %s", e)


def start(n: int = 400, days: int = 240, background: bool = True) -> None:
    if os.getenv("FORECAST_MODEL", "gbm") != "gbm" or _state["status"] != "not started":
        return
    _state["status"] = "queued"
    if background:
        threading.Thread(target=_train, args=(n, days), daemon=True).start()
    else:
        _train(n, days)


def status() -> dict:
    return {"model": _state["name"], "status": _state["status"]}


def forecasts(db, phone: str, now: float | None = None) -> list[dict]:
    """Next-purchase forecast for each product this customer has bought at least 3 times."""
    now = now or time.time()
    idx = {s: i for i, s in enumerate(SKUS)}
    ev: dict[str, list] = {}
    for r in db.q("SELECT ts, items FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale') AND status='confirmed' "
                  "ORDER BY ts", (phone,)):
        day = int(r["ts"] // DAY)
        for it in json.loads(r["items"] or "[]"):
            if it.get("sku") in idx:
                lst = ev.setdefault(it["sku"], [])
                if lst and lst[-1][0] == day:
                    lst[-1] = (day, lst[-1][1] + it.get("qty", 1))
                else:
                    lst.append((day, float(it.get("qty", 1))))
    exs, skus = [], []
    for sku, lst in ev.items():
        if len(lst) < 3:
            continue
        days = [d for d, _ in lst]
        gaps = np.diff(days).astype(float)
        hist = gaps[-8:]
        hq = np.array([q for _, q in lst[:-1]][-len(hist):], float)
        exs.append((0, idx[sku], hist, hq, float(lst[-1][1]), 0.0, days[-1]))
        skus.append((sku, days[-1]))
    if not exs:
        return []
    with _lock:
        model, name = (_state["model"], _state["name"]) if _state["model"] is not None else (Median(), "median")
    if name == "median":
        p = np.array([model.point(e) for e in exs])
        lo, hi = p * 0.6, p * 1.6   # rough band until the trained model is ready
    else:
        p, lo, hi = model.predict(exs)
    out = []
    today = now / DAY
    for (sku, last_day), pt, a, b in zip(skus, p, lo, hi):
        due = last_day + float(pt)
        out.append({"sku": sku, "last_bought_days_ago": round(today - last_day, 1), "predicted_gap_days": round(float(pt), 1),
                    "due_in_days": round(due - today, 1), "interval80_days": [round(float(a), 1), round(float(b), 1)],
                    "model": name})
    return sorted(out, key=lambda x: x["due_in_days"])
