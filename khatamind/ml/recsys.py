"""Product recommenders for a kirana: three baselines and LightGCN (a graph neural recommender).

All models share one interface: `fit(X)` on a user × item interaction matrix, `scores()` for every user,
`explain(u, i)` for a short human reason. LightGCN is implemented in NumPy (no deep-learning framework at
runtime): embeddings are propagated over the normalised user-item graph and trained with the BPR loss, whose
gradient with respect to the base embeddings is M·G with M = (I + Â + Â²)/3 because Â is symmetric.
"""
from __future__ import annotations

import numpy as np


class Popularity:
    name = "popularity"

    def fit(self, X: np.ndarray):
        self.pop = X.sum(0).astype(float)
        self.n_users = X.shape[0]
        return self

    def scores(self) -> np.ndarray:
        return np.tile(self.pop, (self.n_users, 1))

    def explain(self, u: int, i: int, names: list[str]) -> str:
        return f"{names[i]} is one of the shop's best sellers"


class PersonalFrequency:
    """What this customer buys most often (ties broken by popularity). The obvious kirana baseline."""
    name = "personal_frequency"

    def fit(self, X: np.ndarray):
        self.X = X.astype(float)
        self.pop = X.sum(0) / max(1, X.sum())
        return self

    def scores(self) -> np.ndarray:
        return self.X + 1e-3 * self.pop

    def explain(self, u: int, i: int, names: list[str]) -> str:
        return f"you buy {names[i]} regularly"


class ItemCF:
    """Item-item collaborative filtering on co-purchase (cosine over customers)."""
    name = "item_cf"

    def fit(self, X: np.ndarray):
        B = (X > 0).astype(float)
        norms = np.sqrt(B.sum(0)) + 1e-9
        S = (B.T @ B) / np.outer(norms, norms)
        np.fill_diagonal(S, 0)
        self.B, self.S = B, S
        return self

    def scores(self) -> np.ndarray:
        return self.B @ self.S

    def explain(self, u: int, i: int, names: list[str]) -> str:
        hist = np.where(self.B[u] > 0)[0]
        if not len(hist):
            return f"{names[i]} is popular"
        j = hist[np.argmax(self.S[i, hist])]
        return f"customers who buy {names[j]} often also buy {names[i]}"


class LightGCN:
    """He et al., 2020. Linear propagation over the user-item graph, BPR loss, Adam, NumPy only."""
    name = "lightgcn"

    def __init__(self, dim: int = 32, layers: int = 2, epochs: int = 120, lr: float = 0.03, l2: float = 1e-4,
                 samples_per_user: int = 20, seed: int = 0):
        self.dim, self.layers, self.epochs, self.lr, self.l2 = dim, layers, epochs, lr, l2
        self.spu, self.seed = samples_per_user, seed

    def fit(self, X: np.ndarray):
        rng = np.random.default_rng(self.seed)
        nu, ni = X.shape
        B = (X > 0).astype(float)
        n = nu + ni
        A = np.zeros((n, n))
        A[:nu, nu:] = B
        A[nu:, :nu] = B.T
        deg = A.sum(1)
        dinv = np.where(deg > 0, 1 / np.sqrt(np.maximum(deg, 1e-12)), 0)
        P = A * dinv[:, None] * dinv[None, :]
        M = np.eye(n)
        Pk = np.eye(n)
        for _ in range(self.layers):
            Pk = Pk @ P
            M = M + Pk
        M /= (self.layers + 1)
        E = rng.normal(0, 0.1, (n, self.dim))
        m1, m2 = np.zeros_like(E), np.zeros_like(E)
        pos = [np.where(B[u] > 0)[0] for u in range(nu)]
        users = np.array([u for u in range(nu) if len(pos[u]) and len(pos[u]) < ni])
        b1, b2, eps = 0.9, 0.999, 1e-8
        self.loss_curve = []
        for ep in range(1, self.epochs + 1):
            us = rng.choice(users, size=len(users) * self.spu)
            ip = np.array([pos[u][rng.integers(len(pos[u]))] for u in us])
            ineg = rng.integers(0, ni, size=len(us))
            ok = B[us, ineg] == 0
            us, ip, ineg = us[ok], ip[ok], ineg[ok]
            F = M @ E
            fu, fi, fj = F[us], F[nu + ip], F[nu + ineg]
            x = np.sum(fu * (fi - fj), 1)
            sig = 1 / (1 + np.exp(-x))
            self.loss_curve.append(float(-np.mean(np.log(sig + 1e-12))))
            g = (sig - 1)[:, None] / len(us)
            G = np.zeros_like(E)
            np.add.at(G, us, g * (fi - fj))
            np.add.at(G, nu + ip, g * fu)
            np.add.at(G, nu + ineg, -g * fu)
            grad = M @ G + self.l2 * E
            m1 = b1 * m1 + (1 - b1) * grad
            m2 = b2 * m2 + (1 - b2) * grad ** 2
            E -= self.lr * (m1 / (1 - b1 ** ep)) / (np.sqrt(m2 / (1 - b2 ** ep)) + eps)
        F = M @ E
        self.U, self.I, self.B = F[:nu], F[nu:], B
        return self

    def scores(self) -> np.ndarray:
        return self.U @ self.I.T

    def explain(self, u: int, i: int, names: list[str]) -> str:
        hist = np.where(self.B[u] > 0)[0]
        if not len(hist):
            return f"{names[i]} suits customers like you"
        In = self.I / (np.linalg.norm(self.I, axis=1, keepdims=True) + 1e-9)
        j = hist[np.argmax(In[hist] @ In[i])]
        return f"customers with baskets like yours buy {names[i]} (closest to your {names[j]})"


MODELS = {"popularity": Popularity, "personal_frequency": PersonalFrequency, "item_cf": ItemCF, "lightgcn": LightGCN}


# ----------------------------------------------------------------------------- metrics
def topk(scores: np.ndarray, k: int, exclude: np.ndarray | None = None) -> np.ndarray:
    s = scores.astype(float).copy()
    if exclude is not None:
        s[exclude] = -np.inf
    return np.argsort(-s, axis=1)[:, :k]


def rank_metrics(top: np.ndarray, truth: list[set], k: int) -> dict:
    rec, prec, ndcg = [], [], []
    disc = 1 / np.log2(np.arange(2, k + 2))
    for row, t in zip(top, truth):
        hits = np.array([i in t for i in row], dtype=float)
        rec.append(hits.sum() / len(t))
        prec.append(hits.sum() / k)
        ideal = disc[: min(len(t), k)].sum()
        ndcg.append((hits * disc).sum() / ideal)
    return {"recall": np.array(rec), "precision": np.array(prec), "ndcg": np.array(ndcg)}


def bootstrap_ci(x: np.ndarray, n: int = 1000, seed: int = 0) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    means = [x[rng.integers(0, len(x), len(x))].mean() for _ in range(n)]
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))
