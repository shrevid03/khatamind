# Digital Twin Lab: which reminder strategy wins, and when

**SIMULATION on synthetic customers.** Each row is the mean over 20 paired runs (same random numbers for every strategy) with a 90% interval. Net profit = gross margin − message cost. Assumptions are in `khatamind/twin.py` and every one is a slider in the dashboard.

## Default assumptions

Overrides: `{}` · best: **history_cycle** · 2.5s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹587 [-939 … 1,626] | 2,496 | 19.1 | 22.3 |
| fixed_weekly | ₹1,023 [-488 … 2,416] | 2,479 | 17.2 | 21.9 |
| history_cycle | ₹1,062 [-66 … 1,822] | 1,544 | 7.7 | 16.2 |
| khatamind_v1 | ₹-4,949 [-6,689 … -2,991] | 3,575 | 86.2 | 32.5 |
| khatamind | ₹-1,056 [-2,118 … -227] | 1,606 | 10.4 | 19.2 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## Forecast error 1 day (better than measured)

Overrides: `{"forecast_mae": 1.0}` · best: **khatamind** · 2.4s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹587 [-939 … 1,626] | 2,496 | 19.1 | 22.3 |
| fixed_weekly | ₹1,023 [-488 … 2,416] | 2,479 | 17.2 | 21.9 |
| history_cycle | ₹1,062 [-66 … 1,822] | 1,544 | 7.7 | 16.2 |
| khatamind_v1 | ₹-2,374 [-3,979 … -768] | 4,303 | 90.8 | 31.1 |
| khatamind | ₹1,572 [175 … 2,707] | 1,770 | 10.2 | 17.6 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## Forecast error 8 days (much worse)

Overrides: `{"forecast_mae": 8.0}` · best: **history_cycle** · 2.5s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹587 [-939 … 1,626] | 2,496 | 19.1 | 22.3 |
| fixed_weekly | ₹1,023 [-488 … 2,416] | 2,479 | 17.2 | 21.9 |
| history_cycle | ₹1,062 [-66 … 1,822] | 1,544 | 7.7 | 16.2 |
| khatamind_v1 | ₹-4,551 [-6,390 … -3,097] | 2,891 | 62.3 | 29.4 |
| khatamind | ₹-1,676 [-2,812 … -765] | 1,327 | 9.6 | 18.1 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## Customers barely mind messages (fatigue 0.1)

Overrides: `{"fatigue_sensitivity": 0.1}` · best: **fixed_weekly** · 3.0s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹4,146 [2,396 … 5,309] | 2,634 | 5.8 | 9.2 |
| fixed_weekly | ₹4,306 [3,041 … 5,471] | 2,609 | 4.8 | 9.1 |
| history_cycle | ₹2,937 [2,039 … 3,773] | 1,593 | 3.5 | 8.2 |
| khatamind_v1 | ₹630 [-533 … 1,664] | 5,001 | 11.3 | 10.7 |
| khatamind | ₹1,139 [489 … 1,843] | 1,672 | 3.4 | 8.4 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## Cheap messages, low fatigue

Overrides: `{"msg_cost": 0.1, "fatigue_sensitivity": 0.3}` · best: **fixed_weekly** · 2.4s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹5,129 [3,562 … 6,720] | 2,611 | 6.9 | 12.3 |
| fixed_weekly | ₹5,461 [4,331 … 6,654] | 2,589 | 5.8 | 11.8 |
| history_cycle | ₹3,566 [2,491 … 4,400] | 1,583 | 3.8 | 10.6 |
| khatamind_v1 | ₹2,372 [1,212 … 3,486] | 4,767 | 20.6 | 17.7 |
| khatamind | ₹1,714 [936 … 2,465] | 1,659 | 3.9 | 11.2 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## Stock at 70% of demand

Overrides: `{"stock_level": 0.7}` · best: **history_cycle** · 3.1s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹-56 [-1,109 … 922] | 2,498 | 18.9 | 22.2 |
| fixed_weekly | ₹278 [-987 … 1,492] | 2,478 | 17.3 | 21.9 |
| history_cycle | ₹561 [-426 … 1,390] | 1,544 | 7.7 | 16.2 |
| khatamind_v1 | ₹-4,585 [-6,220 … -2,927] | 3,540 | 85.2 | 31.9 |
| khatamind | ₹-1,225 [-1,942 … -590] | 1,590 | 10.2 | 19.1 |
| discount | ₹-68,522 [-71,215 … -65,412] | 0 | 0.0 | 7.7 |

## Reminders barely help (uplift 0.05)

Overrides: `{"uplift": 0.05}` · best: **none** · 2.5s

| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |
|---|---|---|---|---|
| none | ₹0 [0 … 0] | 0 | 0.0 | 7.7 |
| broadcast | ₹-3,215 [-4,572 … -2,420] | 2,496 | 19.4 | 22.2 |
| fixed_weekly | ₹-2,828 [-4,207 … -1,916] | 2,478 | 17.4 | 21.9 |
| history_cycle | ₹-1,668 [-2,499 … -960] | 1,544 | 7.7 | 16.2 |
| khatamind_v1 | ₹-6,626 [-8,097 … -4,858] | 3,541 | 82.7 | 31.9 |
| khatamind | ₹-2,615 [-3,459 … -1,911] | 1,600 | 10.1 | 19.2 |
| discount | ₹-69,130 [-71,685 … -65,850] | 0 | 0.0 | 7.7 |

## What this says (read with the caveats)

* Under the default assumptions, **reminding at each customer's average cycle (history_cycle) beats KhataMind's forecast-timed reminders**. KhataMind's reminders only come out ahead when the forecast error is about 1 day; the measured error is 3.2 days (evals/FORECAST.md).
* **The twin found a flaw in our own first reminder rule (khatamind_v1)**: it reminded people about fast staples like milk after almost every purchase, sent the most messages and caused the most opt-outs. The live rule was changed (v2: only staples with a refill cycle of at least 5 days, at most one reminder per 7 days; `REMIND_MIN_CYCLE_DAYS`, `REMIND_GAP_DAYS`). v2 beats v1 in 6 of the 7 scenarios above (v1 wins only when messages are cheap and customers barely mind them), but v2 is still not the best under default assumptions. Both are reported.
* When customers barely mind messages, weekly messages win; when reminders barely help, sending nothing wins; a blanket discount loses heavily at a 15% margin.
* So the app does not hard-code a strategy: the owner picks one in the Twin Lab, and it is applied only after approval (`strategy_change`). The default stays `khatamind` only until the owner chooses; the lab recommends `history_cycle` for the default assumptions.

Caveats: synthetic customers, assumed effect sizes (uplift, fatigue, opt-out curve), 4 staples per customer, no seasonality. Message cost is an assumption; set your own.
