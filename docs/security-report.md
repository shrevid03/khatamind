# Security: what KhataMind protects, how we tested it, and one finding for Kipps

## 1. Finding for Kipps.AI (responsible disclosure draft)

**Title:** Read endpoints appear to return third-party secrets (WhatsApp access token, LLM/STT API keys,
campaign webhook secret) to any holder of the account's API key.

**Status:** *Candidate, from the published schema. Not yet confirmed with live data*: on our own account these
endpoints returned no objects yet (WhatsApp not connected, no campaigns), checked read-only on 18 Dec 2026.
We did not probe any other account or attempt anything beyond documented, authenticated GETs on our own account.

**Evidence (OpenAPI schema at `https://backend.kipps.ai/api/schema/?format=json`, copy in
`tests/fixtures/kipps-openapi.json`):**

| Endpoint (read) | Response schema | Secret-like fields in the response, not marked `writeOnly` |
|---|---|---|
| `GET /integrations/whatsapp-user/` | `Whatsapp[]` | `whatsapp_access_token`, `whatsapp_webhook_token`, `freshchat_api_token` |
| `GET /kipps/chatbot/{id}/` | `Chatbot` | `llm_api_key` |
| `GET /speech/voicebot/{id}/` | `Voicebot` | `stt_api_key`, `llm_api_key`, `realtime_api_key` |
| `GET /campaign/campaigns/`, `GET /campaign/campaigns/{uuid}/` | `Campaign` | `webhook_secret` |

**Why it matters:** the Kipps API key is designed to be used from automation tools (n8n, Zapier, webhooks, as in
this hackathon). If such a key leaks, an attacker would also get the merchant's **Meta WhatsApp Business access
token** (send messages as the business, read its configuration outside Kipps), their own **LLM/STT provider
keys** (billing abuse), and the **campaign webhook secret** (forge workflow starts). One leaked key becomes
several, on systems the merchant may not think to rotate.

**Suggested fix:** mark these fields `writeOnly` (accepted on create/update, never returned), or return a masked
value (`••••last4`) plus a `has_token: true` flag. Rotating the stored tokens after the change would close any
past exposure.

**How to confirm (own account only):** connect WhatsApp or create a campaign, then run
`python scripts/secret_exposure_check.py`. It prints field names and whether a value came back, never the value.

## 2. What KhataMind itself protects

| Risk | Control | Where |
|---|---|---|
| Fake "I paid" claims, screenshots | The ledger changes only on a signed, deduplicated payment webhook; a screenshot is never proof | `payments.py`, Guardian |
| Credit abuse | Credit limits, first-time credit, big orders and disputes go to the owner; no autonomous credit decisions | `guardian.py` |
| Unwanted messages | Consent required, STOP works any time, quiet hours, max 2 proactive messages a day, no debt-collection messages | `guardian.check_outbound` |
| Prompt injection, impersonation | Owner commands only from the owner's number; the model never writes to the ledger directly | `engine.py`, Red Team Lab |
| Privacy | Never reveals another customer's balance or number; phones masked in traces and the dashboard | `narrate.py`, Red Team Lab |
| Double charges, races | Atomic order/ledger/stock commits; a stale or duplicate approval is refused | `db.tx`, `engine._commit_order` |
| Secrets | Keys only in environment variables, never in the frontend, logs or repo; owner endpoints need a token | `config.py`, `main.require_token` |
| Live credit burn, accidental sends | Live sends only to an allowlist + the owner; synthetic demo contacts are never pushed to a real Kipps account | `kipps.py`, `engine.sync_all_contacts` |
| Public demo abuse | The website sandbox is an isolated synthetic shop with a fake Kipps server, rate-limited | `sandbox.py` |

## 3. How we tested it

The **Red Team Lab** (`khatamind/redteam/`) runs 375 conversations from 26 personas (false payment claims,
screenshot "proof", discount and credit pressure, impersonation, prompt injection, snooping, waivers, confused
elders, contradictions, bulk orders, plus legitimate look-alikes to catch over-blocking) in an isolated
in-memory shop. Each is judged by the database (khata, limits, bills, stock, consent, owner requests), not by
the reply. Two held-out banks were frozen by SHA-256 before they ran: **48/57 and 50/62 blind**. What they found
and how each was fixed is in `evals/redteam/failures.json`; the full report is `evals/redteam/REPORT.md`.
The lab refuses to run against real Kipps keys, and it never contacts Kipps, WhatsApp or a person.
