"""Discovery recommendations in the live app, backed by the model chosen in evals/recsys_eval.py.

The shop's own customers are too few to train a graph model, so the model is fitted on the synthetic
neighbourhood (a stand-in for anonymised data pooled across shops) plus the shop's real purchase history, with
the shop's customers as extra users in the same graph. Clearly labelled TRAINED ON SYNTHETIC + SHOP DATA.

Only the "discovery" slot uses the model: one product the customer has never bought, in stock, with a reason.
Staples ("you usually buy X") stay with personal frequency, which won task A in the experiment.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import numpy as np

from .recsys import MODELS, LightGCN
from .synth import SKUS, simulate

log = logging.getLogger("khatamind.recs")
RESULTS = Path(__file__).resolve().parents[2] / "evals" / "recsys_results.json"
_market_X: np.ndarray | None = None
_cache: dict = {}
_lock = threading.Lock()
MAX_AGE_S = 900


def _experiment() -> tuple[str, dict]:
    """Model + settings chosen on the validation window (falls back to LightGCN defaults)."""
    try:
        r = json.loads(RESULTS.read_text())
        return r["chosen_on_validation"]["B_discovery"], r.get("lightgcn_params", {})
    except (OSError, KeyError, ValueError):
        return "lightgcn", {"dim": 32, "epochs": 60, "l2": 1e-4}


def _market() -> np.ndarray:
    global _market_X
    if _market_X is None:
        m = simulate()
        idx = {s: i for i, s in enumerate(SKUS)}
        X = np.zeros((len(m.households), len(SKUS)))
        for h, _, s, _ in m.tx:
            X[h, idx[s]] += 1
        _market_X = X
    return _market_X


class RecService:
    def __init__(self, db):
        self.db = db
        self.name, self.params = _experiment()
        self._last: tuple | None = None      # (trained_at, model, rows, X): last model fitted for THIS shop
        self._refreshing = threading.Lock()

    def _shop_matrix(self) -> tuple[list[str], np.ndarray]:
        idx = {s: i for i, s in enumerate(SKUS)}
        phones, rows = [], []
        for c in self.db.customers():
            v = np.zeros(len(SKUS))
            for r in self.db.q("SELECT items FROM ledger WHERE phone=? AND kind IN ('credit_sale','upi_sale') "
                               "AND status='confirmed'", (c["phone"],)):
                for it in json.loads(r["items"] or "[]"):
                    if it.get("sku") in idx:
                        v[idx[it["sku"]]] += 1
            phones.append(c["phone"])
            rows.append(v)
        return phones, np.array(rows) if rows else np.zeros((0, len(SKUS)))

    def _bought(self, phone: str) -> set[str]:
        return {it.get("sku") for r in self.db.q("SELECT items FROM ledger WHERE phone=? AND kind IN "
                "('credit_sale','upi_sale') AND status='confirmed'", (phone,)) for it in json.loads(r["items"] or "[]")}

    def model(self):
        phones, S = self._shop_matrix()
        key = (self.name, tuple(phones), S.sum(1).round().astype(int).tobytes())
        with _lock:
            hit = _cache.get("model")
            if hit and hit[0] == key:
                self._last = (time.time(), *hit[1:])
                return hit[1], hit[2], hit[3]
            t0 = time.time()
            M = _market()
            X = np.vstack([M, S])
            cls = MODELS[self.name]
            mdl = (cls(**self.params) if cls is LightGCN else cls()).fit(X)
            rows = {p: M.shape[0] + i for i, p in enumerate(phones)}
            _cache["model"] = (key, mdl, rows, X)
            self._last = (time.time(), mdl, rows, X)
            log.info("recommender %s trained on %d users in %.2fs", self.name, X.shape[0], time.time() - t0)
            return mdl, rows, X

    def refresh(self) -> None:
        """Train in the background, at most one training at a time."""
        if not self._refreshing.acquire(blocking=False):
            return

        def run():
            try:
                self.model()
            except Exception:
                log.exception("recommender training failed")
            finally:
                self._refreshing.release()
        threading.Thread(target=run, daemon=True).start()

    def discover(self, phone: str, exclude: set[str], in_stock: set[str], wait: bool = True) -> dict | None:
        """One product this customer has never bought, ranked by the validated model, with a reason.

        wait=False never trains inside the request: it uses the last model (refreshed in the background when
        older than MAX_AGE_S) and suggests nothing until the first one is ready. On a small server training
        takes tens of seconds, far longer than a caller will wait for the bill."""
        if wait:
            mdl, rows, X = self.model()
        else:
            last = self._last
            if last is None or time.time() - last[0] > MAX_AGE_S:
                self.refresh()
            if last is None:
                return None
            _, mdl, rows, X = last
            exclude = exclude | self._bought(phone)   # purchases made since that model was trained
        u = rows.get(phone)
        if u is None:
            return None
        scores = mdl.scores()[u] if not hasattr(mdl, "U") else mdl.U[u] @ mdl.I.T
        names = [s for s in SKUS]
        order = np.argsort(-scores)
        for i in order:
            sku = SKUS[i]
            if X[u, i] > 0 or sku in exclude or sku not in in_stock:
                continue
            return {"sku": sku, "model": self.name, "score": round(float(scores[i]), 3),
                    "reason_sku": _reason_sku(mdl, u, i, X), "explain": mdl.explain(u, i, names)}
        return None

    def item_map(self, k_edges: int = 2) -> dict:
        """2-D map of product embeddings (PCA) + nearest neighbours, for the dashboard graph view."""
        mdl, rows, X = self.model()
        if not hasattr(mdl, "I"):
            return {"model": self.name, "items": [], "edges": []}
        E = mdl.I - mdl.I.mean(0)
        _, _, vt = np.linalg.svd(E, full_matrices=False)
        xy = E @ vt[:2].T
        xy = (xy - xy.min(0)) / (np.ptp(xy, 0) + 1e-9)
        n = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)
        sim = n @ n.T
        np.fill_diagonal(sim, -1)
        edges = [(SKUS[i], SKUS[j], round(float(sim[i, j]), 3)) for i in range(len(SKUS)) for j in np.argsort(-sim[i])[:k_edges]]
        return {"model": self.name, "items": [{"sku": s, "x": round(float(xy[i, 0]), 4), "y": round(float(xy[i, 1]), 4)}
                                              for i, s in enumerate(SKUS)], "edges": edges}


def _reason_sku(mdl, u: int, i: int, X: np.ndarray) -> str | None:
    hist = np.where(X[u] > 0)[0]
    if not len(hist):
        return None
    if hasattr(mdl, "I"):
        In = mdl.I / (np.linalg.norm(mdl.I, axis=1, keepdims=True) + 1e-9)
        return SKUS[hist[np.argmax(In[hist] @ In[i])]]
    if hasattr(mdl, "S"):
        return SKUS[hist[np.argmax(mdl.S[i, hist])]]
    return None
