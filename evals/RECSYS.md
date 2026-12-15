# Recommender experiment (synthetic data)

Data: 400 simulated households, 240 days, 122,974 item purchases, 35 products
(`khatamind/ml/synth.py`, seed 2026). **These numbers describe the simulator, not real shops.**
Chronological split: models train on everything before the last 30 days and are scored on those days.
LightGCN settings ({'dim': 32, 'epochs': 60, 'l2': 0.0001}) and the deployed model for each task were chosen on an earlier
validation window; the test window was scored once.

## Findings

* **Repeat purchases:** personal frequency wins clearly (Recall@5 0.349 vs LightGCN 0.258). The graph model adds nothing for reorders, so KhataMind does not use it there.
* **Discovery:** LightGCN was best on validation and on the test window (0.572 vs popularity 0.524, item-CF 0.534). The paired difference against popularity is +0.048; its 95% interval includes zero.
* **Robustness:** on 5 other simulated neighbourhoods LightGCN beat popularity 5 times, but plain item-CF beat LightGCN 2 times.
* **Verdict:** LightGCN is used for the single discovery line because it won on validation and never lost to popularity. Its edge over simple item-CF is small and not established; we say so instead of claiming it.

## A. Next 30 days (repeat purchases count): used for reorder reminders
Users: 393

| Model | Recall@5 [95% CI] | Precision@5 | NDCG@5 | Catalogue coverage |
|---|---|---|---|---|
| popularity | 0.251 [0.244, 0.258] | 0.728 | 0.743 | 0.14 |
| personal_frequency | 0.349 [0.342, 0.357] | 0.995 | 0.997 | 1.00 |
| item_cf | 0.220 [0.212, 0.228] | 0.649 | 0.591 | 0.34 |
| lightgcn | 0.258 [0.251, 0.265] | 0.754 | 0.753 | 0.97 |

Chosen on validation: **personal_frequency**

## B. Discovery (only products the customer has never bought): used for the one "you may also like" line
Users with at least one new product in the window: 291

| Model | Recall@5 [95% CI] | Precision@5 | NDCG@5 | Catalogue coverage |
|---|---|---|---|---|
| popularity | 0.524 [0.478, 0.573] | 0.177 | 0.347 | 1.00 |
| personal_frequency | 0.524 [0.478, 0.573] | 0.177 | 0.347 | 1.00 |
| item_cf | 0.534 [0.485, 0.585] | 0.180 | 0.367 | 1.00 |
| lightgcn | 0.572 [0.524, 0.619] | 0.192 | 0.376 | 1.00 |

Chosen on validation: **lightgcn**

Paired difference in discovery Recall@5 against popularity (same customers, 2,000 bootstrap resamples):

| Model | Mean difference | 95% CI | Customers better / worse |
|---|---|---|---|
| item_cf | +0.010 | [-0.040, +0.059] | 53 / 49 |
| lightgcn | +0.048 | [-0.010, +0.102] | 73 / 56 |

Robustness: the same comparison on 5 more simulated neighbourhoods (different seeds, same settings):
LightGCN beats popularity on discovery Recall@5 in 5 of 5,
by +0.016 on average.

| Seed | popularity | item_cf | lightgcn |
|---|---|---|---|
| 11 | 0.505 | 0.491 | 0.514 |
| 22 | 0.489 | 0.533 | 0.498 |
| 33 | 0.496 | 0.522 | 0.518 |
| 44 | 0.523 | 0.546 | 0.559 |
| 55 | 0.554 | 0.531 | 0.557 |

### Cold start (customers first seen in the 30 days before the cut; 16 customers, so intervals are wide)

| Model | Recall@5 [95% CI] | Precision@5 | NDCG@5 | Catalogue coverage |
|---|---|---|---|---|
| popularity | 0.233 [0.117, 0.360] | 0.250 | 0.284 | 0.51 |
| personal_frequency | 0.233 [0.117, 0.360] | 0.250 | 0.284 | 0.51 |
| item_cf | 0.333 [0.201, 0.495] | 0.325 | 0.408 | 0.51 |
| lightgcn | 0.425 [0.278, 0.596] | 0.375 | 0.458 | 0.71 |

## Cost

| Model | Fit time (s) | Scoring (ms per customer) |
|---|---|---|
| popularity | 0.0 | 0.0001 |
| personal_frequency | 0.0 | 0.0001 |
| item_cf | 0.0 | 0.0002 |
| lightgcn | 0.679 | 0.0001 |

## How this is used in KhataMind

* Reorder reminders use the replenishment model plus the customer's own staples (task A).
* The single discovery suggestion uses the model chosen on validation for task B, with a plain-language reason
  (for example "customers who buy Tea often also buy Parle-G"). If that model is not better than popularity on
  validation, KhataMind falls back to the simpler model.
* Limits: synthetic data with built-in household types; a real shop would need months of its own data, or
  anonymised data pooled across shops, before these numbers mean anything.
