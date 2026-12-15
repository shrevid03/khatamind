"""Replenishment forecasting: when will this customer next buy this product?

Every model predicts the next inter-purchase interval (days) for a (customer, product) series and an 80%
interval around it. Models are *global*: one model is fitted across all customer-product series.

* `median`        median of the last 5 intervals (the rule most shopkeepers use in their head)
* `moving_avg`    mean of the last 3 intervals
* `exp_smooth`    simple exponential smoothing (alpha 0.3), a classical forecasting baseline
* `gbm`           gradient-boosted trees on lag features (scikit-learn), quantile loss for the interval
* `transformer`   small transformer encoder over the last 8 events (JAX), see forecast_transformer.py

Baseline intervals come from the empirical distribution of their own training residuals (in log space), so
every model's 80% interval is judged the same way.
"""
from __future__ import annotations

import numpy as np

LAGS = 8


def make_examples(series: dict, cut: int, end: int, lags: int = LAGS):
    """series[(u, sku_index)] = [(day, qty), ...] sorted. One example per purchase that has >= 2 earlier purchases.

    Returns train (target purchase before `cut`) and test (target purchase in [cut, end)) examples. Test
    examples only use history that happened before the target, so nothing leaks from the future."""
    tr, te = [], []
    for (u, i), ev in series.items():
        days = [d for d, _ in ev]
        qtys = [q for _, q in ev]
        for k in range(2, len(ev)):
            target_day = days[k]
            if target_day >= end:
                break
            gaps = np.diff(days[: k + 1])          # gaps[-1] is the target
            hist = gaps[:-1][-lags:]                # gap j runs from purchase j to j+1 ...
            hq = qtys[: k - 1][-len(hist):] if len(hist) else []   # ... and depends on the qty bought at j
            ex = (u, i, hist.astype(float), np.array(hq, float), float(qtys[k - 1]), float(gaps[-1]), target_day)
            (tr if target_day < cut else te).append(ex)
    return tr, te


class _Residual:
    """80% interval from the model's own training residuals (log-ratio quantiles)."""

    def fit_residuals(self, examples):
        p = np.array([self.point(e) for e in examples])
        y = np.array([e[5] for e in examples])
        r = np.log(np.maximum(y, 0.5) / np.maximum(p, 0.5))
        self.lo, self.hi = np.quantile(r, 0.1), np.quantile(r, 0.9)
        return self

    def predict(self, examples):
        p = np.array([self.point(e) for e in examples])
        return p, np.maximum(p, 0.5) * np.exp(self.lo), np.maximum(p, 0.5) * np.exp(self.hi)


class Median(_Residual):
    name = "median"

    def fit(self, tr):
        return self.fit_residuals(tr)

    def point(self, e):
        return float(np.median(e[2][-5:]))


class MovingAverage(_Residual):
    name = "moving_avg"

    def fit(self, tr):
        return self.fit_residuals(tr)

    def point(self, e):
        return float(np.mean(e[2][-3:]))


class ExpSmooth(_Residual):
    name = "exp_smooth"
    alpha = 0.3

    def fit(self, tr):
        return self.fit_residuals(tr)

    def point(self, e):
        level = e[2][0]
        for g in e[2][1:]:
            level = self.alpha * g + (1 - self.alpha) * level
        return float(level)


def lag_features(e, n_items: int):
    hist, hq, last_q = e[2], e[3], e[4]
    pad = np.full(LAGS, np.nan)
    pad[LAGS - len(hist):] = hist
    qpad = np.full(LAGS, np.nan)
    qpad[LAGS - len(hq):] = hq
    return np.concatenate([pad, qpad, [last_q, len(hist), np.median(hist), np.mean(hist), np.std(hist),
                                       hist[-1] / max(1e-9, (hq[-1] if len(hq) else 1)), e[1]]])


class GBM:
    name = "gbm"

    def __init__(self, n_items: int):
        self.n_items = n_items

    def fit(self, tr):
        from sklearn.ensemble import HistGradientBoostingRegressor
        X = np.array([lag_features(e, self.n_items) for e in tr])
        y = np.log(np.array([e[5] for e in tr]))
        cat = np.zeros(X.shape[1], bool)
        cat[-1] = True
        kw = dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, categorical_features=cat, random_state=0)
        self.models = {q: HistGradientBoostingRegressor(loss="quantile", quantile=q, **kw).fit(X, y) for q in (0.1, 0.5, 0.9)}
        return self

    def predict(self, examples):
        X = np.array([lag_features(e, self.n_items) for e in examples])
        lo, mid, hi = (np.exp(self.models[q].predict(X)) for q in (0.1, 0.5, 0.9))
        return mid, np.minimum(lo, mid), np.maximum(hi, mid)


def metrics(pred, lo, hi, examples) -> dict:
    y = np.array([e[5] for e in examples])
    err = np.abs(pred - y)
    return {"mae_days": round(float(err.mean()), 3), "median_ae_days": round(float(np.median(err)), 3),
            "within_1_day": round(float((err <= 1).mean()), 3),
            "interval80_coverage": round(float(((y >= lo) & (y <= hi)).mean()), 3),
            "interval80_width_days": round(float(np.median(hi - lo)), 2), "n": int(len(y))}
