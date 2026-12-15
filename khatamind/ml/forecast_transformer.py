"""A small global transformer for replenishment intervals (research experiment, JAX; not needed at runtime).

Each example is the last 8 purchases of one (customer, product) series. Tokens carry log(gap) and the quantity
bought; a [CLS] token carries the product embedding and the last quantity. Two pre-norm encoder layers
(4 heads, d=32) read the sequence; the [CLS] output gives the mean and spread of log(next gap), trained with
Gaussian negative log-likelihood. The median prediction is exp(mean); the 80% interval is exp(mean ± 1.2816·sd).
"""
from __future__ import annotations

import numpy as np

from .forecast import LAGS


def _arrays(examples):
    n = len(examples)
    g = np.zeros((n, LAGS), np.float32)
    q = np.zeros((n, LAGS), np.float32)
    m = np.zeros((n, LAGS), np.float32)
    item = np.zeros(n, np.int32)
    lastq = np.zeros(n, np.float32)
    y = np.zeros(n, np.float32)
    for k, e in enumerate(examples):
        h, hq = e[2], e[3]
        L = len(h)
        g[k, LAGS - L:] = np.log(np.maximum(h, 0.5))
        q[k, LAGS - len(hq):] = hq
        m[k, LAGS - L:] = 1
        item[k], lastq[k], y[k] = e[1], e[4], np.log(max(e[5], 0.5))
    return g, q, m, item, lastq, y


class TransformerForecaster:
    name = "transformer"

    def __init__(self, n_items: int, d: int = 32, heads: int = 4, layers: int = 2, epochs: int = 8,
                 batch: int = 512, lr: float = 3e-3, seed: int = 0):
        self.n_items, self.d, self.h, self.nl = n_items, d, heads, layers
        self.epochs, self.batch, self.lr, self.seed = epochs, batch, lr, seed

    # ------------------------------------------------------------------ model
    def _init(self, key):
        import jax
        d, ks = self.d, iter(jax.random.split(key, 64))
        nrm = lambda *s: jax.random.normal(next(ks), s) * (1 / np.sqrt(s[0]))  # noqa: E731
        p = {"tok": nrm(2, d), "tok_b": np.zeros(d, np.float32), "pos": nrm(LAGS + 1, d) * 0.1,
             "item": nrm(self.n_items, d) * 0.5, "lastq": nrm(1, d), "out": nrm(d, 2), "out_b": np.zeros(2, np.float32),
             "layers": []}
        for _ in range(self.nl):
            p["layers"].append({"qkv": nrm(d, 3 * d), "o": nrm(d, d), "f1": nrm(d, 2 * d), "f1b": np.zeros(2 * d, np.float32),
                                "f2": nrm(2 * d, d), "f2b": np.zeros(d, np.float32),
                                "ln1": np.ones(d, np.float32), "ln2": np.ones(d, np.float32)})
        p["lnf"] = np.ones(d, np.float32)
        return p

    @staticmethod
    def _ln(x, g):
        import jax.numpy as jnp
        mu = x.mean(-1, keepdims=True)
        var = ((x - mu) ** 2).mean(-1, keepdims=True)
        return (x - mu) / jnp.sqrt(var + 1e-5) * g

    def _forward(self, p, g, q, m, item, lastq):
        import jax
        import jax.numpy as jnp
        B = g.shape[0]
        tok = jnp.stack([g, q], -1) @ p["tok"] + p["tok_b"]                      # B,L,d
        cls = p["item"][item] + lastq[:, None] * p["lastq"][0]                     # B,d
        x = jnp.concatenate([cls[:, None, :], tok], 1) + p["pos"][None]
        mask = jnp.concatenate([jnp.ones((B, 1)), m], 1)                          # B,L+1
        att_mask = (mask[:, None, None, :] > 0)
        dh = self.d // self.h
        for lp in p["layers"]:
            h = self._ln(x, lp["ln1"])
            qkv = (h @ lp["qkv"]).reshape(B, -1, 3, self.h, dh)
            qh, kh, vh = qkv[:, :, 0], qkv[:, :, 1], qkv[:, :, 2]               # B,T,H,dh
            s = jnp.einsum("bthd,bshd->bhts", qh, kh) / np.sqrt(dh)
            s = jnp.where(att_mask, s, -1e9)
            a = jax.nn.softmax(s, -1)
            o = jnp.einsum("bhts,bshd->bthd", a, vh).reshape(B, -1, self.d)
            x = x + o @ lp["o"]
            h = self._ln(x, lp["ln2"])
            x = x + jax.nn.gelu(h @ lp["f1"] + lp["f1b"]) @ lp["f2"] + lp["f2b"]
        c = self._ln(x[:, 0], p["lnf"]) @ p["out"] + p["out_b"]
        return c[:, 0], jnp.clip(c[:, 1], -4, 3)                                   # mean, log sd of log-gap

    # ------------------------------------------------------------------ training
    def fit(self, tr, val=None):
        import jax
        import jax.numpy as jnp
        import optax
        g, q, m, item, lastq, y = _arrays(tr)
        self.y_mean = float(y.mean())
        params = self._init(jax.random.PRNGKey(self.seed))
        params["out_b"] = np.array([self.y_mean, np.log(0.5)], np.float32)
        opt = optax.adamw(optax.cosine_decay_schedule(self.lr, self.epochs * (len(y) // self.batch + 1)), weight_decay=1e-4)
        state = opt.init(params)

        def loss_fn(p, g, q, m, item, lastq, y):
            mu, ls = self._forward(p, g, q, m, item, lastq)
            return jnp.mean(ls + 0.5 * ((y - mu) / jnp.exp(ls)) ** 2)

        @jax.jit
        def step(p, s, g, q, m, item, lastq, y):
            loss, grads = jax.value_and_grad(loss_fn)(p, g, q, m, item, lastq, y)
            upd, s = opt.update(grads, s, p)
            return optax.apply_updates(p, upd), s, loss

        rng = np.random.default_rng(self.seed)
        self.curve = []
        for ep in range(self.epochs):
            idx = rng.permutation(len(y))
            losses = []
            for b in range(0, len(y) - self.batch + 1, self.batch):
                j = idx[b:b + self.batch]
                params, state, loss = step(params, state, g[j], q[j], m[j], item[j], lastq[j], y[j])
                losses.append(float(loss))
            self.curve.append(round(float(np.mean(losses)), 4))
        self.params = params
        self._fwd = jax.jit(self._forward)
        return self

    def predict(self, examples):
        g, q, m, item, lastq, _ = _arrays(examples)
        mus, sds = [], []
        for b in range(0, len(g), 4096):
            mu, ls = self._fwd(self.params, g[b:b + 4096], q[b:b + 4096], m[b:b + 4096], item[b:b + 4096], lastq[b:b + 4096])
            mus.append(np.asarray(mu))
            sds.append(np.exp(np.asarray(ls)))
        mu, sd = np.concatenate(mus), np.concatenate(sds)
        return np.exp(mu), np.exp(mu - 1.2816 * sd), np.exp(mu + 1.2816 * sd)
