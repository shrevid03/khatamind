# KhataMind: project status (honest audit)

Last updated: 16 Dec 2026. This file is kept deliberately blunt so a judge can see exactly what is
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

| Capability | Status | Evidence / what is missing |
|---|---|---|
| Kipps Contacts: create/update contact, tags, 11 custom fields | IMPLEMENTED, UNVERIFIED | `khatamind/kipps.py` uses only endpoints in Kipps' published OpenAPI schema (`/api/v1/contacts/contacts/`, `/custom-fields/`, `/tags/`). Live run **BLOCKED** on a Kipps API key. `scripts/kipps_check.py` will verify it in one command once the key is set. |
| Kipps missed call → contact (`/contacts/from-call/`) | IMPLEMENTED, UNVERIFIED | Same as above. |
| Kipps WhatsApp template send (`/integrations/external/whatsapp/send-template/`) | IMPLEMENTED, UNVERIFIED | Needs agent UUID + approved templates. Template names are configurable in `.env`. |
| Kipps WhatsApp agent calling our tools (`/kipps/tools/*`) | IMPLEMENTED, UNVERIFIED | Endpoints exist and are tested locally. How the Kipps dashboard wires a custom tool is not yet confirmed; `docs/kipps-setup.md` marks those UI steps as unverified. |
| Kipps voice fallback (`/campaign/webhook/{uuid}/inbound/`) | IMPLEMENTED, UNVERIFIED | Triggered when a missed-call customer never replies. Needs a voice campaign UUID. |
| In-memory Kipps client for tests/demo | MOCKED | `MockKipps` in `kipps.py`. The dashboard header says "Kipps: mock" whenever it is in use. |
| Claude for intent, khata photo reading, owner questions | IMPLEMENTED, UNVERIFIED | `khatamind/brain.py`, `claude-opus-5-5` with structured JSON output and server-side refusal fallback. Runs only when `ANTHROPIC_API_KEY` is set; otherwise the deterministic rule engine answers and the trace says `engine: rules`. |
| Rule-based language/intent engine (hi, Hinglish, en, ta, mr) | REAL + VERIFIED | 37 unit tests; evaluation suite (below) measures it. |
| UPI payment links + QR | REAL + VERIFIED (link format) | Standard `upi://pay` deep link and QR. No money moves in the demo. |
| Payment confirmation webhook | SIMULATED | HMAC-signed webhook in our own format, produced by the sandbox "Simulate payment" button. **Not** a Razorpay integration. A Razorpay-format adapter is planned and will be labelled simulated unless real Razorpay test keys are provided. |
| Payment screenshots | REAL + VERIFIED (policy) | Screenshots never mark anything paid; they open a merchant check. Tested. |
| Audio receipts to WhatsApp | NOT STARTED | Kipps' public schema exposes template sends (with `template_components`) but no free-form media send. Plan: hosted audio link inside an approved template, browser TTS in the dashboard as fallback. Will be labelled by what we can verify. |
| Voice-note input | IMPLEMENTED, UNVERIFIED | We accept transcribed text with `media_type=audio/*`. Whether Kipps forwards a transcript or raw audio is not yet confirmed. |
| MCP server for merchant tools | NOT STARTED | |

## Agents and workflows (all run locally, all covered by tests)

| Capability | Status | Evidence |
|---|---|---|
| Budget basket ("last month's order, no sugar, under ₹1,500") | REAL + VERIFIED | `khatamind/basket.py`; test turns a ₹2,536 order into a ₹1,407 basket with every change explained. |
| Guardian (credit limit, duplicates, disputes, consent, quiet hours, frequency cap, payment checks) | REAL + VERIFIED | `khatamind/guardian.py`; deterministic rules, unit tested. |
| Human handoff: approve / reject / modify with automatic resume | REAL + VERIFIED | Tests cover approve, reject, modify, SLA reminder and conflicting decisions. |
| Waitlist → restock alert, abandoned-cart reminder, post-order feedback | REAL + VERIFIED | Tests in `tests/test_khatamind.py`. |
| Missed-call acquisition, reorder nudges, festival campaign (consent-gated), daily sales-manager digest | REAL + VERIFIED (local) | Scheduler jobs; delivery to real WhatsApp depends on the Kipps rows above. |
| Live agent-execution trace | REAL + VERIFIED | Every message, owner command, khata upload, webhook and scheduled job writes a step-by-step trace (`/api/traces`, dashboard "Agent trace"). Structured decisions only; phone numbers masked. |

## Models and experiments

| Capability | Status | Evidence |
|---|---|---|
| Customer profile: reorder cycle, segment, reorder score | REAL + VERIFIED (heuristic) | `intelligence.py`; median purchase gap. Not a trained model. |
| Recommendations | REAL + VERIFIED (heuristic) | Own staples, then co-purchase counts. A graph model will replace it only if it beats baselines. |
| Graph recommender (LightGCN / GraphSAGE) vs popularity, frequency, item-CF | NOT STARTED | Chronological split, Recall/Precision/NDCG@K, coverage, cold start, latency. |
| Replenishment forecasting: global time-series transformer vs median, moving average, gradient boosting | NOT STARTED | Time-boxed research experiment; best model is deployed and losses are reported. |
| Digital twin | SYNTHETIC EXPERIMENT | `twin.py`: 3 strategies, 200 synthetic customers, fixed seed. To become the Twin Lab: 5+ strategies, merchant conditions, fatigue, inventory, profit, uncertainty intervals and an approval step. |
| Evaluation suite (100+ scenarios) | NOT STARTED | |

## Data

All customers, products and purchase history are **synthetic** (`khatamind/seed.py`), and the dashboard
labels them so. No real customer data is in the repository.

## Blockers

1. **Kipps API key + WhatsApp agent UUID + approved templates.** Every "IMPLEMENTED, UNVERIFIED" Kipps row moves to verified (or gets fixed) the same day these arrive.
2. **Anthropic API key** (optional). Without it the rule engine runs; the Claude path stays unverified.
3. **Public GitHub repo** `khatamind` (has to be created by the account owner).
