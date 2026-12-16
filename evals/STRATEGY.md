# Business × Trust: which strategy the protections-first rule picks, and what it costs

**SIMULATION on synthetic customers.** Rule (khatamind/strategy.py): drop strategies that break a customer protection (checked on the bad end of 20 paired runs, not the average), keep the ones the live app can run, then recommend the most profitable one that beats sending nothing in ≥95% of runs; otherwise recommend no reminders. The owner approves before anything changes.

Default limits were written down on 16 Dec 2026 *after* the twin's default results were known: a judgment call, not a pre-registration. That is why the looser and stricter sets are shown too.

| Scenario | Limits | Recommended | Most profitable overall | Profit given up | People kept per 100 |
|---|---|---|---|---|---|
| Default assumptions | Default limits | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Default assumptions | Looser | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Default assumptions | Stricter | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Forecast error 1 day (better than measured) | Default limits | **No reminders** (₹0) | KhataMind forecast, ≥7 days apart (current rule) | ₹1,572 | 9.6 |
| Forecast error 1 day (better than measured) | Looser | **KhataMind forecast, ≥7 days apart (current rule)** (₹1,572) | KhataMind forecast, ≥7 days apart (current rule) | — | — |
| Forecast error 1 day (better than measured) | Stricter | **No reminders** (₹0) | KhataMind forecast, ≥7 days apart (current rule) | ₹1,572 | 9.6 |
| Forecast error 8 days (much worse) | Default limits | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Forecast error 8 days (much worse) | Looser | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Forecast error 8 days (much worse) | Stricter | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹1,062 | 7.78 |
| Customers barely mind messages (fatigue 0.1) | Default limits | **Weekly reminder (own weekday)** (₹4,306) | Offers twice a week (Mon + Thu) | ₹3,938 | 4.75 |
| Customers barely mind messages (fatigue 0.1) | Looser | **Weekly reminder (own weekday)** (₹4,306) | Offers twice a week (Mon + Thu) | ₹3,938 | 4.75 |
| Customers barely mind messages (fatigue 0.1) | Stricter | **No reminders** (₹0) | Offers twice a week (Mon + Thu) | ₹8,244 | 7.77 |
| Cheap messages, low fatigue | Default limits | **Weekly reminder (own weekday)** (₹5,461) | Offers twice a week (Mon + Thu) | ₹4,374 | 8.69 |
| Cheap messages, low fatigue | Looser | **Weekly reminder (own weekday)** (₹5,461) | Offers twice a week (Mon + Thu) | ₹4,374 | 8.69 |
| Cheap messages, low fatigue | Stricter | **No reminders** (₹0) | Offers twice a week (Mon + Thu) | ₹9,835 | 13.47 |
| Stock at 70% of demand | Default limits | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹561 | 7.8 |
| Stock at 70% of demand | Looser | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹561 | 7.8 |
| Stock at 70% of demand | Stricter | **No reminders** (₹0) | Reminder at usual shopping cycle | ₹561 | 7.8 |
| Reminders barely help (uplift 0.05) | Default limits | **No reminders** (₹0) | No reminders | — | — |
| Reminders barely help (uplift 0.05) | Looser | **No reminders** (₹0) | No reminders | — | — |
| Reminders barely help (uplift 0.05) | Stricter | **No reminders** (₹0) | No reminders | — | — |

## Default assumptions, default limits: every strategy

| Strategy | Net profit vs nothing (90%) | Beats nothing | Lost per 100 reachable | Off-target msgs | Passes? |
|---|---|---|---|---|---|
| No reminders | ₹0 [₹0 … ₹0] | — | 0.0 | 0% | yes |
| Weekly offer to everyone (Mondays) | ₹587 [−₹939 … ₹1,626] | 80% | 16.2 | 19% | no: Customers who opt out; Extra customers lost vs sending nothing |
| Offers twice a week (Mon + Thu) | −₹585 [−₹2,703 … ₹1,833] | 40% | 48.7 | 18% | no: Customers who opt out; Extra customers lost vs sending nothing |
| Weekly reminder (own weekday) | ₹1,023 [−₹487 … ₹2,416] | 85% | 15.1 | 19% | no: Customers who opt out; Extra customers lost vs sending nothing |
| Reminder at usual shopping cycle | ₹1,062 [−₹66 … ₹1,821] | 90% | 7.8 | 15% | no: Messages per customer per week; Customers who opt out |
| KhataMind forecast, ≥4 days apart | −₹1,868 [−₹3,245 … −₹706] | 0% | 18.0 | 58% | no: Customers who opt out; Extra customers lost vs sending nothing; Messages about nothing they needed |
| KhataMind forecast, ≥7 days apart (current rule) | −₹1,056 [−₹2,118 … −₹227] | 0% | 10.5 | 55% | no: Customers who opt out; Extra customers lost vs sending nothing; Messages about nothing they needed |
| KhataMind forecast, ≥10 days apart | −₹813 [−₹1,953 … ₹233] | 15% | 8.4 | 55% | no: Customers who opt out; Messages about nothing they needed |
| KhataMind forecast, ≥14 days apart | −₹459 [−₹1,325 … ₹216] | 20% | 5.7 | 54% | no: Messages about nothing they needed |
| KhataMind v1 (old rule, no spacing) | −₹4,949 [−₹6,689 … −₹2,991] | 0% | 53.2 | 41% | no: Messages per customer per week; Customers who opt out; Extra customers lost vs sending nothing |
| Permanent 5% discount | −₹28,215 [−₹29,314 … −₹26,628] | 0% | 0.0 | 0% | yes |
| Permanent 10% discount | −₹69,130 [−₹71,685 … −₹65,850] | 0% | 0.0 | 0% | yes |

## What this says (read before quoting any number)

* Results are under assumed effect sizes (uplift, fatigue, opt-out curve). They rank strategies; they do not forecast a real shop.
* KhataMind's forecast reminders are often off-target: with the measured 3.2-day forecast error, more than half of them arrive when nothing they name is due (see the off-target column). Better timing, not more messages, is the lever; the 1-day-error scenario shows what changes if forecasts improve.
* When the rule recommends *no reminders*, that is a real outcome, not a failure of the tool: under those assumptions nothing beat silence reliably without breaking a protection.
