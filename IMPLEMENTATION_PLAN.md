# KhataMind: implementation plan, phase 3 (16 to 20 Dec 2026)

Submission: 20 Dec 2026, 11:59 PM IST. Internal finish: 20 Dec, 6 PM IST. The morning of 20 Dec is for recording.
This file is updated as work lands; `PROJECT_STATUS.md` records what is verified.

## Priorities (in order)

| # | Work | Why it ranks here | Status |
|---|---|---|---|
| P0-1 | Live Kipps verification (WhatsApp number, templates, API Functions, live chat) | A judge's first question. Blocked on dashboard setup (owner's WhatsApp number, Meta template review) | BLOCKED on setup |
| P0-2 | Delivery correctness: an outbox with states (queued, attempted, accepted, failed, retrying, cancelled), retries with backoff, dedupe, failures never counted as follow-ups | `_say()` swallowed delivery errors and still logged the message as sent | in progress |
| P0-3 | Merchant-modified orders need customer reconfirmation; revalidate price, stock, budget, credit | `resolve_escalation(modify)` committed the changed order immediately | planned |
| P0-4 | Atomic order commit: stock check + deduction + ledger + status in one transaction, order-state claim, stale approvals rejected | stock could go negative, double confirmation could double-deduct | planned |
| P0-5 | Restock waitlist: consent, stock, delivery result, state transitions, dedupe | review against the same delivery rules | planned |
| P0-6 | Model configuration: verify model id, fallback to rules on any LLM error, report the engine per request | an invalid id silently broke the LLM path | planned |
| P1-1 | Conversation generalisation: fix causes of the 10 held-out failures (not the sentences), move them to regression, write and freeze a **fresh** held-out set before tuning | 16/26 held-out is the weakest number we publish | planned |
| P1-2 | Trust & Safety Red Team Lab: 15+ synthetic personas, 150+ seeded scenarios, state-based invariant checks, severity, metrics by language/persona/length, version history | flagship: evaluates behaviour, not just replies | planned |
| P1-3 | Red Team Lab UI: run, filter, heatmap, replay, expected vs actual, DB before/after | makes P1-2 visible to judges | planned |
| P1-4 | Business x Trust strategy evaluation: hard safety constraints first, then profit; trade-off chart; owner approval | signature idea: the most profitable strategy is not recommended if it breaks customer protections | done |
| P1-5 | Twin upgrades: festival/seasonal demand, budget sensitivity, product affinity, counterfactual presets, new metrics | extends what exists | done (presets; 300 customers default; 90% intervals) |
| P1-6 | Integration health page (per-capability status from `docs/kipps-verification.json`) | honest status at a glance | done (dashboard Integrations page) |
| P2-1 | Trace: per-step duration and status, replay of a finished workflow | polish on an existing feature | done (timing bars, status, replay) |
| P2-2 | MCP server (typed tools, token, audit log) | off the critical path; cut first if time runs out | planned |
| P2-3 | Demo script, screenshots of every journey, README refresh | needed for submission | planned |

## Decisions and pushback

* **Delivered status.** The public Kipps API has no delivery-receipt endpoint or webhook in its schema. We record
  `accepted` (Kipps returned 2xx) and show "delivered" as *not supported by the API*, instead of inventing it.
* **LLM-backed evaluation** needs an Anthropic API key and costs money per run. Without a key we report the rule
  engine only and say so. LLM-as-judge is optional and secondary; deterministic state checks decide pass/fail.
* **Fresh held-out set** is written and hashed *before* any generalisation work, then never tuned on. The old
  26 held-out scenarios become regression tests once they have informed fixes. Original results stay in
  `evals/results.first_run.json`.
* **Scenario count.** 150 is a target, not a goal in itself: every scenario must check a business invariant in the
  database (ledger, orders, stock, consent, escalations, outbox), not only reply wording.
* **Red teaming stays inside the synthetic sandbox** (in-memory database, fake Kipps server, no network). Nothing is
  run against Kipps or any external service.
* **Cut order if time runs short:** MCP client demo → LLM-as-judge → historical regression UI → twin extras.

## Schedule

| When (IST) | Work |
|---|---|
| 16 Dec night | P0-2 to P0-6 with regression tests |
| 17 Dec | Fresh held-out set (frozen), generalisation fixes, Red Team scenarios + harness |
| 18 Dec | Red Team Lab UI, Business x Trust evaluation, integration health page; live Kipps checks once WhatsApp is connected |
| 19 Dec | Twin upgrades, trace replay, MCP (if time), demo script, browser screenshots of every journey |
| 20 Dec | Buffer, rehearsal, recording, submission |
