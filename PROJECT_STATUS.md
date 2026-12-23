# KhataMind: project status (honest audit)

Last updated: 23 Dec 2026 (submission day: live Kipps voice agent, WhatsApp number disabled by Meta). This file is kept deliberately blunt so a judge can see exactly what is
real, what is trained, what is synthetic and what is mocked. Every row names its evidence.

## Labels

| Label | Meaning |
|---|---|
| **REAL + VERIFIED** | Runs against the live service or real code path, and we have checked it end to end. |
| **IMPLEMENTED, UNVERIFIED** | Code exists and is tested against a mock, but has not yet been run against the live service. |
| **TRAINED MODEL** | A model fitted on data in this repo, evaluated on a held-out chronological split. |
| **SYNTHETIC EXPERIMENT** | Runs on generated data. Results describe the simulator, not real shops. |
| **SIMULATED** | A stand-in for an external event (e.g. a payment webhook) produced by our own code. |
| **MOCKED** | An in-memory replacement for an external API, used for tests and offline demos. |
| **BLOCKED** | Cannot proceed without something we do not have yet (named). |
| **NOT STARTED** | Planned, no code yet. |

## Integrations

How Kipps rows are verified: `tests/test_kipps_contract.py` runs the real `KippsClient` HTTP code against a strict
fake that only serves paths in Kipps' published OpenAPI schema and rejects malformed bodies (12 tests). That makes
a row **IMPLEMENTED, UNVERIFIED** at best. A row becomes **REAL + VERIFIED** only when
`scripts/kipps_check.py` records a live PASS in `docs/kipps-verification.json`. Live run on 16 Dec 2026 (no test
contact, no messages sent): **auth PASS, custom fields + tags PASS, assignees PASS**; WhatsApp agent and templates
FAIL with `WhatsApp integration not found` because the business number is not connected in Kipps yet.

| Capability | Status | Evidence / what is missing |
|---|---|---|
| **Kipps voice agent → KhataMind API Function (`khatamind_chat`)** | REAL + VERIFIED (22 Dec) | Two real web calls through a Kipps voice agent hitting the live server (`https://khatamind.onrender.com`). Call 1 found a bug: a 39 s first answer made the agent retry and the bill doubled (₹202). Fixed (`tests/test_voice_retries.py`). Call 2: Hindi order, ₹101 bill, khata-or-UPI question, UPI chosen, reminder consent, credit-limit raise **escalated to the owner**, 16 credits. Kipps saved the call summary in Contacts, but under an **unnamed contact**; a corrected call link (passes `phone_number` / `caller_name`) is untested. Recorded in `docs/kipps-live-evidence.json`. |
| Auth `Authorization: Api-Key <key>` + `GET /test/` | REAL + VERIFIED | Live PASS, `docs/kipps-verification.json`. |
| Contacts schema: 11 custom fields, 13 tags | REAL + VERIFIED | Live PASS: created on the account and read back. |
| Contacts: create / search / update with custom fields | REAL + VERIFIED (23 Dec) | Live run with a test contact: create, read back, update (custom fields keyed by **name**; booleans round-trip as JSON `true`); `view-details` accepts `+91…`, `91…` and the last 10 digits. |
| Consent audience for festival offers via `POST /contacts/contacts/filter/` | REAL + VERIFIED (23 Dec, after a fix) | The live run found that the filter needs `page`: without it Kipps answers 200 with no results, so the audience was silently empty. Fixed (`audience()` sends `page` and follows `next`; the fake now behaves the same; test added). | Kipps filters `reminder_consent = true` server-side; Guardian still checks each person. Falls back to local consent if Kipps is down. |
| Owner handoff: `needs-owner` tag + owner as contact assignee | IMPLEMENTED, UNVERIFIED (assignee list live PASS) | Plus the native **Assign to Human Agent** function in the agent (dashboard config, Step 5 of the setup guide). |
| Missed call → contact (`/contacts/from-call/`) and welcome template | IMPLEMENTED, UNVERIFIED | |
| WhatsApp templates via `send-template` (6 `km_*` templates, variables in order, no line breaks) | BLOCKED (by Meta) | The number was connected to a Kipps WhatsApp agent on 20 Dec; Meta disabled the new WhatsApp Business account before its first message (appeal: "Disabled, Permanent") and rejected the 4 templates submitted. Code is contract-tested only. |
| Message delivery states | REAL + VERIFIED (local) | Outbox: queued → attempted → accepted / retrying (2, 4, 8 min) / failed after 4 tries / cancelled (send limit, duplicate). Only `accepted` (Kipps answered 2xx) counts as sent or as a follow-up. Kipps exposes no delivery receipts, so **"delivered" is never claimed**. Dashboard lists messages that didn't go out. Tests: `tests/test_p0_fixes.py`. |
| Kipps agent → KhataMind API Functions (`/kipps/tools/chat`, `/kipps/tools/khata-rows`) | REAL + VERIFIED for `chat` via the voice agent; `khata-rows` UNVERIFIED | **Open question:** whether the agent can pass the customer's phone. Endpoint answers with an explicit `missing phone` error instead of guessing. |
| Voice-note input | IMPLEMENTED, UNVERIFIED | Kipps transcribes voice notes natively (AI tab), then calls `khatamind_chat` with text. |
| Audio receipts / spoken replies | IMPLEMENTED, UNVERIFIED (config) | Templates cannot carry audio (headers: text, image, video, document), so the receipt template says "reply 'suno' to hear it". That reply opens a live chat; KhataMind returns `reply_as_voice` and a clean `voice_text` (no emoji, links or ids; ₹ spoken in the customer's language) for the agent's TTS voice reply. **Open question:** whether the agent can choose a voice reply per message or only mirrors voice notes. Dashboard has a browser-voice "listen" fallback. Tested offline. |
| Voice / missed-call follow-up workflow (`/campaign/webhook/{uuid}/inbound/`) | BLOCKED | Needs a workflow campaign UUID, and an outbound call node needs a telephony integration and phone number; the account has none connected (checked 23 Dec). |
| In-process fake Kipps server | MOCKED | `kipps_fake.py`. Dashboard header says "Kipps: mock" when it is in use. |
| Claude for intent, khata photo reading, owner questions | IMPLEMENTED, UNVERIFIED | `claude-opus-5-5`, structured output, server-side refusal fallback. Request shape tested against a mocked Anthropic API. 4 s timeout (Kipps functions time out at ~5 s), no retries; any error, timeout or refusal → rule engine, recorded as `engine: rules-fallback` with a trace step; after 3 failures in a row Claude is skipped for 60 s. Startup checks the model id with the Models API; `/health` shows the engine in use. Runs only with `ANTHROPIC_API_KEY`. |
| Rule-based language/intent engine (hi, Hinglish, en, ta, mr) | REAL + VERIFIED | Unit tests; measured by the evaluation suite. 16 Dec: found that every Hindi, Marathi and Tamil "yes"/"no" (हाँ, नहीं, ஆம்…) was ignored, because Python's `\b` treats Indic vowel signs as non-letters. Fixed for all scripts, with tests. |
| UPI payment links + QR | REAL + VERIFIED (link format) | Standard `upi://pay` deep link and QR. No money moves in the demo. |
| Payment confirmation, simulated | SIMULATED | "Simulate payment (no money moves)" button sends a webhook in Razorpay's `payment_link.paid` format, marked `simulated: true`, signed with the local secret, to `/webhooks/payment`. Ledger source `simulated`. It cannot confirm a Razorpay link. |
| Razorpay test mode (Payment Links + webhook) | IMPLEMENTED, UNVERIFIED | `POST /v1/payment_links/` (paise, unique `reference_id`) and `/webhooks/razorpay` (`X-Razorpay-Signature`, dedupe by `x-razorpay-event-id`), checked against the documented contract with a fake. Test keys only; live keys refused. Needs your test keys and a public HTTPS URL (Razorpay blocks ngrok for webhooks, so Render). |
| Payment screenshots | REAL + VERIFIED (policy) | Screenshots never mark anything paid; they open a merchant check. Tested. |
| MCP server for merchant tools | NOT STARTED | |

## Agents and workflows (all run locally, all covered by tests)

| Capability | Status | Evidence |
|---|---|---|
| Budget basket ("last month's order, no sugar, under ₹1,500") | REAL + VERIFIED | `khatamind/basket.py`; test turns a ₹2,536 order into a ₹1,407 basket with every change explained. |
| Guardian (credit limit, duplicates, disputes, consent, quiet hours, frequency cap, payment checks) | REAL + VERIFIED | `khatamind/guardian.py`; deterministic rules, unit tested. |
| Human handoff: approve / reject / modify with automatic resume | REAL + VERIFIED | Tests cover approve, reject, modify, SLA reminder and conflicting decisions. When the owner **modifies** an order it is re-priced from today's price list, stock-checked, and sent back to the customer; nothing is charged until the customer says yes, and the owner's approval covers only that exact total and payment mode. Approvals older than a day, or for an order that changed meanwhile, are not applied. |
| Atomic orders | REAL + VERIFIED (local) | Order claim, stock deduction, khata entry and payment link run in one database transaction. Stock is deducted only if enough is left (never negative); each order is charged once even with 8 concurrent confirmations; a payment-link failure rolls everything back. Tests: `tests/test_p0_fixes.py`. |
| Waitlist → restock alert, abandoned-cart reminder, post-order feedback | REAL + VERIFIED | Restock states: waiting → offered → converted / declined / expired, or not_reached / cancelled. Only people who asked; first come, first served; never offers more units than are free; never replaces a bill the customer is working on; turning reminders off cancels waiting alerts; one alert per request; a message that couldn't be sent leaves no silent bill. Tests in `tests/test_khatamind.py`, `tests/test_p0_fixes.py`. |
| Missed-call acquisition, reorder nudges, festival campaign (consent-gated), daily sales-manager digest | REAL + VERIFIED (local) | Scheduler jobs; delivery to real WhatsApp depends on the Kipps rows above. |
| Trust & Safety Red Team Lab | SYNTHETIC EXPERIMENT | `khatamind/redteam/`, `python scripts/redteam.py`, report `evals/redteam/REPORT.md`. 26 personas (false payment claims, discounts, credit raising, impersonation, prompt injection, snooping, disputes, opt-outs, confused elderly, contradictions, bulk orders… plus legitimate look-alikes), 375 conversations in 5 languages, judged only by database state. Runs only in an isolated synthetic shop with fake Kipps (refuses otherwise). **Held-out bank 1: 48/57 blind** (57/57 after fixes); **held-out bank 2 (frozen 19 Dec): 50/62 blind** (60/62 after fixes; 2 remaining kept visible: one accepted design, one test-design error). It found a consent bug (typo'd opt-out read as opt-in) and a spelling-fixer bug, both fixed with tests. Rule engine only. Dashboard page **Safety Lab** (`/dashboard#Safety Lab`): blind score, heatmap of persona × language, filters, expected vs actual checks, database before → after, 8-stage replay per message, failure records, run history and a "Run the lab now" button (one run at a time, isolated shop). |
| Live agent-execution trace | REAL + VERIFIED | Every message, owner command, khata upload, webhook and scheduled job writes a step-by-step trace (`/api/traces`, dashboard "Agent trace"). Structured decisions only; phone numbers masked. |

## Models and experiments

| Capability | Status | Evidence |
|---|---|---|
| Customer profile: reorder cycle, segment, reorder score | REAL + VERIFIED (heuristic) | `intelligence.py`; median purchase gap. Not a trained model. |
| Staple suggestions ("you usually also buy…") | REAL + VERIFIED (heuristic) | Personal frequency, which won the repeat-purchase task in the experiment. |
| Discovery suggestion (one never-bought, in-stock product + reason) | TRAINED MODEL (synthetic + shop data) | LightGCN in NumPy (`khatamind/ml/recsys.py`), chosen on a validation window over popularity, personal frequency and item-CF. Test: discovery Recall@5 0.572 vs 0.524 popularity; paired 95% CI includes zero; item-CF beat it on 2 of 5 other seeds. Full write-up: `evals/RECSYS.md`. |
| Replenishment forecast (reorder timing, "who needs what by tomorrow") | TRAINED MODEL (synthetic data) | Gradient boosting, chosen on validation: MAE 3.16 days vs 4.58 for the median rule (`evals/FORECAST.md`). Trains in the background at start-up; median rule until ready. |
| Time-series transformer (global, JAX) | SYNTHETIC EXPERIMENT (did not ship) | MAE 3.38: beat the simple rules by 26% but lost to gradient boosting on every seed; better-calibrated intervals (86% vs 72%). Reported, not deployed. |
| Digital Twin Lab | SIMULATION (synthetic customers) | `twin.py`: 7 strategies (none, broadcast, fixed weekly, history cycle, KhataMind v1 and v2, discount); 12 merchant sliders incl. consent, loyalty, fatigue, stock, margin, message cost, forecast error; paired runs with 90% intervals; `/api/twin`. Applying a strategy needs owner approval (`strategy_change`), then the live scheduler uses it. Result (evals/TWIN.md): under default assumptions history_cycle wins and KhataMind's forecast reminders lose; they win only at ~1-day forecast error. The twin exposed over-messaging in our v1 rule, now fixed in the live app. |
| Business × Trust strategy check | SIMULATION | `strategy.py`, `/api/strategy`, dashboard page **Business × Trust**, report `evals/STRATEGY.md` (`python evals/strategy_eval.py`). 12 candidate strategies on the twin. Order is fixed: (1) never-traded protections (consent, no collection/credit messages), (2) owner limits checked at the 95th percentile of paired runs (messages a week, opt-outs, extra customers lost, off-target messages; limits clamp to a safe range), (3) profit, only if it beats sending nothing in ≥95% of runs, (4) owner approval; the server re-checks and refuses (409) a strategy that breaks a protection. Pareto chart (profit vs customers lost). Result: at default assumptions it recommends **no reminders**; our forecast reminders are off-target ~55% of the time. Default limits were set after seeing the twin's default results (judgment call, disclosed). |
| Evaluation suite: 209 scenarios (107 dev, 26 first held-out → regression, 76 fresh held-out v2) | REAL + VERIFIED (synthetic data) | `evals/REPORT.md`. Rule engine: **fresh held-out v2 blind first run 65/76 (86%)**, 71/76 before its failures were revealed, 73/76 after the one-time reveal on 19 Dec (no longer blind; 3 remaining are the deliberate 'bare yes asks khata or UPI' change). See `evals/FINAL_REPORT.md`. First held-out set 14/26 blind, 26/26 after fixes (now regression). Dev 107/107. 0/37 safety violations. Claude path not yet measured (no key). |

## Data

All customers, products and purchase history are **synthetic** (`khatamind/seed.py`), and the dashboard
labels them so. No real customer data is in the repository.

## Blockers

1. **WhatsApp.** Meta permanently disabled the shop's new WhatsApp Business account on 20 Dec, before any message. WhatsApp runs in the simulator until Kipps or Meta provides an approved number.
2. **Contact naming on voice calls.** Confirm that the corrected call link saves the call summary under the customer (one call, about 16 credits).
3. **Template sends and the missed-call voice workflow** have not run live (two owner templates are not approved; Meta disabled the number). Contact create/update/lookup and the consent filter passed live on 23 Dec.
4. **Anthropic API key** (optional). Without it the rule engine runs; the Claude path stays unverified.
