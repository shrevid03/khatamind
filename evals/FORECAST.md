# Replenishment forecasting experiment (synthetic data)

Question: when will this customer next buy this product? Data: 400 simulated households,
5,646 customer-product series, 240 days (`khatamind/ml/synth.py`). **Synthetic: these
numbers describe the simulator, not real shops.** All models are global (one model across every series). The deployed
model was chosen by MAE on a validation window that ends before the 30-day test window.

## Test window

| Model | MAE (days) | Median abs. error | Within ±1 day | 80% interval coverage | Interval width (days) | Fit (s) |
|---|---|---|---|---|---|---|
| median | 4.58 | 2.00 | 49% | 86% | 7.5 | 0.65 |
| moving_avg | 4.90 | 1.67 | 37% | 80% | 7.98 | 0.2 |
| exp_smooth | 4.90 | 1.67 | 34% | 80% | 7.56 | 0.14 |
| gbm | 3.16 | 1.05 | 48% | 72% | 4.16 | 8.67 |
| transformer | 3.38 | 1.06 | 48% | 86% | 4.8 | 25.58 |

Chosen on validation: **gbm**.

## Findings

* **The transformer did not win.** It cut MAE by 26% against the best simple baseline (median)
  but was 7% worse than gradient boosting, and it lost to gradient boosting on all
  3 other simulated neighbourhoods (transformer better in 0 of 3).
  It also took about 3× longer to train.
* **Where it was better:** its 80% intervals were better calibrated (86% coverage vs
  72% for gradient boosting, whose intervals are too narrow).
* **Simple rules are not enough:** the median-of-recent-gaps rule is off by 4.6 days on average;
  the learned models roughly halve the median error (2.0 → about 1.05 days).

| Seed | median | moving_avg | exp_smooth | gbm | transformer |
|---|---|---|---|---|---|
| 11 | 4.67 | 4.96 | 4.95 | 3.21 | 3.40 |
| 22 | 4.67 | 5.01 | 5.00 | 3.27 | 3.40 |
| 33 | 4.71 | 5.04 | 5.10 | 3.31 | 3.52 |

## What ships

Gradient boosting (chosen on validation) times KhataMind's reorder reminders and answers the owner's "who will need
what by tomorrow". It trains in the background at start-up on the synthetic neighbourhood and reads only lag features,
so it applies to the shop's own customers; the median rule answers until it is ready, and every forecast names the
model that made it. The transformer stays a reproducible research result.

## Limits

The simulator draws intervals from a per-household cycle with lognormal noise, scaled by quantity, plus forgotten
purchases and a festival spike. Real shops will be noisier (stock-outs, travel, buying elsewhere), and a few months
of one shop's data may not be enough for the learned models.
