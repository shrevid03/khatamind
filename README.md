# 📒 KhataMind: From Udhaar to Intelligent Commerce

**Kipps.AI Agentic AI Hackathon, Season 2 · Track: Sales (automate lead to close)**

KhataMind is a **voice-first, multilingual WhatsApp sales agent** for neighbourhood kirana stores. It turns the
handwritten *udhaar* notebook into a live digital khata. That khata powers balance checks, orders, repeat baskets,
UPI payments, reorder reminders and an AI sales-manager digest for the owner. It is built on **Kipps.AI Contacts
and Kipps agents**, and a deterministic **Guardian** checks every action that moves money or messages a customer
before it happens. On submission day the live Kipps channel is a **voice agent**; WhatsApp is shown in a labelled
simulator because Meta disabled my number (details below).

> **How to read this repo.** Every component carries one label: **REAL + VERIFIED**, **IMPLEMENTED, UNVERIFIED**
> (code and tests exist, not yet run against the live service), **TRAINED MODEL** (on synthetic data),
> **SYNTHETIC EXPERIMENT**, **SIMULATION**, or **MOCKED**. The full table is in
> [`PROJECT_STATUS.md`](PROJECT_STATUS.md). I claim no real-shop outcomes: all data is synthetic until a real
> shop runs it.

## Status on submission day (23 Dec 2026)

| | |
|---|---|
| **Live app** | **https://khatamind.onrender.com** (website) and **/dashboard** (owner app). Free hosting: the first load can take 1 to 3 minutes to wake up. |
| **Demo video** | [4 min 55 s, one shop, one day](https://youtu.be/56TuPchqJpw) |
| **Real on Kipps today** | A **Kipps voice agent** takes orders in Hindi by calling KhataMind's live API (`khatamind_chat`). On a real test call on 22 Dec: *"do packet doodh aur ek bread"* → ₹101 bill, "khata or UPI?", UPI chosen, and a request to raise the udhaar limit **sent to the owner instead of granted**. Kipps saved the call summary in Contacts. |
| **Found by the live test** | The first call doubled the bill (₹202): KhataMind answered slowly, the agent retried, and the order was added twice. Fixed by answering a repeated tool call with the first reply and training models in the background (`tests/test_voice_retries.py`). The second call billed ₹101 correctly. |
| **Also verified live** | On 23 Dec, with a test contact on the real account, KhataMind's own Kipps client **created, read back and updated a contact** (custom fields keyed by name), found it by phone in three formats, read its WhatsApp conversation, and pulled the **consented audience through Kipps' filter**. Plus auth, the 11 custom fields and 13 tags, and the assignee list (`docs/kipps-verification.json`). That run found a bug: the filter needs a `page` parameter, or Kipps answers 200 with no results. Fixed, with a test. |
| **Not proven yet** | The voice call summary was saved under an **unnamed** Kipps contact; a corrected call link is untested. Template sends have not run live (two owner templates are not approved, and Meta disabled the number). |
| **WhatsApp** | I connected the shop's number to a Kipps WhatsApp agent on 20 Dec. **Meta disabled the new WhatsApp Business account before it sent a single message**, the appeal ended as "Disabled, Permanent", and the 4 templates I had submitted were rejected. Every WhatsApp chat in the app is my **simulator with a made-up shop**, labelled as such. The same `khatamind_chat` function the voice agent calls is what the WhatsApp agent would call. |

All customers and results are synthetic. I claim no real-shop outcomes.

**Safety, read honestly.** On the two held-out Red Team banks, run blind once before any fix, the agent passed
**98 of 119** (48/57 and 50/62). After fixing what those runs found, the full 375-conversation run passes 373, but
that set is no longer blind, so it is a regression check, not a score ([`evals/redteam/REPORT.md`](evals/redteam/REPORT.md)).

### A judge's 3-minute path

1. Open the live site and click **Munim ji** (the old munim in the corner): he walks round the page, explains each part, and can run the demo for you.
2. In **Try it**, send Ramesh's voice note, reply *"udhaar"*, then approve it as the owner. He is over his limit, so the Guardian holds the credit for the owner.
3. In the **Safety Lab**, open a failed case: my blind first-run scores (48/57 and 50/62) and their failures stay on record.
4. In the owner app, open **Why it did that** to replay any conversation step by step, and **Integrations** for what is live, simulated or blocked.

![Architecture](docs/architecture.png)

---

## The problem

Kiranas run on a handwritten khata, memory and trust. Owners spend hours on balances, reconciliation and
"bhaiya, mera kitna hua?" calls, and they miss repeat sales they could have seen coming. Ledger apps digitise
entries but don't *act* on them, and many owners and customers would rather speak Hindi, Tamil or Marathi than
learn a new app.

## What KhataMind does, end to end (designed for WhatsApp; shown in the simulator)

| # | Stage | What happens | Kipps.AI used |
|---|---|---|---|
| 1 | **Digitise** | Owner photographs a khata page. Rows are read with a confidence score; rows below 0.8 are **held for the owner** instead of hitting the balance. | Contact upsert per customer, `khata-digitized` tag, `udhaar_balance` field |
| 2 | **Understand** | Text or voice notes in **Hindi, Hinglish, Tamil, Marathi, English**: *"2 doodh, ek atta aur 1 poha"*, *"2 பால், 1 அரிசி"*. | Agent's native voice-note transcription → API Function `/kipps/tools/chat` |
| 3 | **Sell** | *"Pichle mahine wala samaan repeat kar do, sugar hata dena aur budget 1500 ke andar rakhna"* → a basket that repeats last month, drops sugar, fits the budget, checks stock, substitutes, and adds one **explained** discovery suggestion (LightGCN). | Stage `order_placed`, `favourite_items`, `lifetime_value` |
| 4 | **Verify payment** | UPI link + QR. The ledger changes **only on a signed webhook**: SIMULATED (Razorpay-format, no money moves) by default, **Razorpay test mode** when test keys are set. A screenshot is never proof. | `km_payment_receipt` template, stage `paid`, tag `upi-payer` |
| 5 | **Audio receipt** | Templates can't carry audio, so the receipt says *"reply 'suno' to hear it"*; the reply opens a live chat and the agent's TTS voice reply speaks a clean `voice_text` in the customer's language. | Agent TTS voice replies |
| 6 | **Follow up** | Reorder reminders timed by a **trained forecaster** (only with consent, only for staples people can forget, at most weekly); one pay reminder for a link the customer asked for; daily owner digest; festival offers to a **consented audience pulled from Kipps' filter API**. | send-template, `/contacts/filter/` |
| 7 | **Missed call** | Missed call → Kipps contact (`missed-call` tag) → WhatsApp welcome → if no reply in 48 h, a Kipps workflow starts a **voice call**. | `/contacts/from-call/`, workflow campaign webhook |
| 8 | **Protect + hand off** | Guardian escalates credit-limit breaches, first-time credit, big orders, unclear OCR rows, amount mismatches, disputes. The owner gets a structured summary, replies *"approve 12"* / *"modify 12 ghee 2"* / *"reject 12"*. The contact is tagged `needs-owner` and **assigned to the owner** in Kipps. | `km_owner_alert`, contact `assignee`, Assign to Human Agent |
| 9 | **Decide strategy** | The **Twin Lab** compares reminder strategies on synthetic customers under the owner's own conditions. **Business × Trust** then applies customer protections *before* profit (consent, no collection messages, messages a week, opt-outs, customers lost) and recommends the most profitable strategy that passes. A strategy goes live **only after the owner approves it**, and the server refuses one that breaks a protection. | n/a |
| 10 | **Prove it is safe** | The **Safety Lab** runs 375 tricky conversations (false payment claims, prompt injection, impersonation, credit pressure, confused elders, plus legitimate look-alikes) in an isolated shop and judges each by the database, not the reply. Two held-out banks were frozen before they ran: **48/57 and 50/62 blind**. | n/a (never touches Kipps) |

**Owner on WhatsApp:** *"aaj kitna becha?"*, *"sabse zyada udhaar kiska hai?"*, *"stock"*, *"kaun reorder karega?"*,
*"risk"*, *"pending"*, *"report"*.

### Hackathon requirements

| Requirement | Where |
|---|---|
| Kipps Contacts created/updated with tags + custom fields | `engine.sync_contact()`: 11 custom fields, 13 tags, on every state change ([`kipps.py`](khatamind/kipps.py)) |
| Kipps agent | **Live:** a Kipps voice agent calls KhataMind as an API Function (`khatamind_chat`) on real calls. **WhatsApp agent:** connected, then the number was disabled by Meta before its first message, so WhatsApp runs in the simulator. Setup: [`docs/kipps-setup.md`](docs/kipps-setup.md) |
| ≥ 3 automated steps (save, action, follow-up) | Save contact → quote / order / payment link → reminders, SLA, digest, voice fallback |
| Stage change on the contact | `khata_stage`: new → active → order_placed → awaiting_payment → paid / dispute / at_risk / dormant |
| Bonus: Indian languages | hi / Hinglish / ta / mr / en, script detection, per-contact `language` |
| Bonus: architecture diagram | [`docs/architecture.png`](docs/architecture.png) ([source](docs/architecture.html)) |
| Bonus: voice | **Live Kipps voice agent in Hindi** (orders, khata or UPI, credit requests to the owner); voice-note input, TTS audio receipts, missed-call voice fallback |
| Bonus: security | [`docs/security-report.md`](docs/security-report.md): my own threat model, the Red Team Lab, and a report for Kipps |
| Honest evaluation | [`evals/FINAL_REPORT.md`](evals/FINAL_REPORT.md): blind numbers first, every set labelled |
| Demo video | [Video](https://youtu.be/56TuPchqJpw) · form text: [`docs/submission.md`](docs/submission.md) |

Security: I reported a potential security issue in the Kipps platform privately to the Kipps team on 23 Dec 2026.

---

## Website and live sandbox

The app's home page (`/`) tells the story and has a **Try it** section: pick a customer (Hinglish, Hindi,
Tamil, English) or the shop owner, send texts, "voice notes" or a missed call, approve a Guardian request, and
watch which agents handled each message. It runs the real engine on an isolated **synthetic** shop with the
**mocked** Kipps server and no LLM, so visitors never reach WhatsApp, Kipps credits or the live shop
(`khatamind/sandbox.py`, rate-limited, covered by `tests/test_sandbox.py`). The shop dashboard is at `/dashboard`.

**Explainable by design.** Every step the agent takes is shown as a plain sentence ("Held the order for the
owner"), and decisions carry a **Why?** with the facts behind them ("balance ₹3,993 + ₹598 > limit ₹3,000; credit
decisions belong to the owner"). Each conversation gets a one-line story. This is generated from the structured
action log (`khatamind/narrate.py`): no model chain-of-thought is stored or shown, and phone numbers are replaced
by first names or masked. Raw step data stays one click away under "Show technical details".

## The website (`/`)

One scrolling page, each lab an interactive section. Every chart reads real application data or a labelled
simulation; nothing is a placeholder.

![KhataMind website](docs/screenshots/website_home.png)

| **Try it**: the ₹ coin follows the real execution trace of each message | **Safety Lab**: persona cards, heatmap, chat replay, Guardian stamps, database before/after |
|---|---|
| ![](docs/screenshots/website_try.png) | ![](docs/screenshots/website_safety.png) |
| **Twin Lab**: day-by-day shop floor, strategy race with 90% bands, verdict | **Business × Trust**: protections first, live limit sliders, Pareto frontier |
| ![](docs/screenshots/website_twin.png) | ![](docs/screenshots/website_trust.png) |
| **Customers**: LightGCN product map, discovery pick and its reason, reorder windows | |
| ![](docs/screenshots/website_customers.png) | |

### Munim ji, the walking guide

Both the website and the owner app have a guide: an animated munim who walks to each part of the page, points at it, and explains it in plain words (optionally read aloud). On the website he can also run the demo for you: send Ramesh's voice note, ask for udhaar, approve it as the owner, play the Twin Lab, loosen the customer protections. Every number he quotes is read from the page at that moment. Click him any time, or press **Explain this part** next to a section title. Code: `khatamind/guide.js`.

| Website tour | Owner app tour |
|---|---|
| ![](docs/screenshots/narrator_tour.png) | ![](docs/screenshots/narrator_owner_app.png) |

## Owner app screenshots (`/dashboard`)

| WhatsApp simulator (customer + owner) | Live agent trace |
|---|---|
| ![](docs/screenshots/whatsapp.png) | ![](docs/screenshots/agent_trace.png) |
| **Twin Lab** | **Models & evidence** |
| ![](docs/screenshots/twin_lab.png) | ![](docs/screenshots/models_and_evidence.png) |
| **Customers = Kipps Contacts, khata photo** | **Approvals** |
| ![](docs/screenshots/customers_and_khata.png) | ![](docs/screenshots/approvals.png) |
| **Safety Lab** | **Business × Trust** |
| ![](docs/screenshots/safety_lab.png) | ![](docs/screenshots/business_trust.png) |
| **Today (owner home)** | **Integrations: live vs mocked** |
| ![](docs/screenshots/overview.png) | ![](docs/screenshots/integrations.png) |

The shop dashboard (`/dashboard`) is built for the owner. **Your shop**: **Today** (sales in the last 24 h,
decisions waiting, stock running low, udhaar outstanding, a "Do these today" list worked out from approvals, stock
and khata, customer requests, planned follow-ups), **WhatsApp**, **Customers** (cards with a credit-limit meter) and
**Approvals**. The technical tools are grouped as the **Intelligence Lab**: **Why it did that** (step-by-step
traces with reasons, timing and replay), **Models & evidence**, **Integrations** (what is live on Kipps, what is
mocked, what is blocked), **Twin Lab**, **Business × Trust** and **Safety Lab**. The sidebar always shows whether Kipps is live or mocked and whether payments are simulated or
Razorpay test mode.

---

## How KhataMind uses Kipps.AI

Built on the published API (`https://backend.kipps.ai/api/docs/`, auth `Authorization: Api-Key <key>`). Every call
is in [`khatamind/kipps.py`](khatamind/kipps.py) and checked against the OpenAPI schema by contract tests.

| Kipps endpoint | Used for |
|---|---|
| `GET /test/` | Credential check |
| `/api/v1/contacts/contacts/` (search, create, `PATCH {id}/`) | Customer = contact, with tags + custom fields |
| `/api/v1/contacts/contacts/filter/` | Festival audience: `reminder_consent = true`, filtered in Kipps |
| `/api/v1/contacts/contacts/from-call/` | Missed-call lead |
| `/api/v1/contacts/custom-fields/` · `/tags/` · `/assignees/` | Schema setup · owner as assignee on handoff |
| `/integrations/external/whatsapp/agents/` · `templates/` · `template-fields/` · `send-template/` | All business-initiated messages (6 `km_*` templates) |
| `/integrations/whatsapp-conversation-by-number/` | Conversation history (setup check only) |
| `/campaign/webhook/{uuid}/inbound/` | Missed-call voice follow-up |

Native agent features used (dashboard configuration, [`docs/kipps-setup.md`](docs/kipps-setup.md)): voice-note
transcription, TTS voice replies, Knowledge Base, API Functions, Assign to Human Agent.

**Verification status.** Live runs with a real key on 18 and 23 Dec passed auth, the custom fields and tags,
contact create, read back and update, exact lookup by phone, the consent filter, assignees and reading a
conversation ([`docs/kipps-verification.json`](docs/kipps-verification.json)). The voice agent is verified by
real calls ([`docs/kipps-live-evidence.json`](docs/kipps-live-evidence.json)). Template sends and the voice
follow-up workflow are built and tested against a strict fake, not yet run live. Offline,
`python scripts/kipps_check.py --offline` runs the same checks against that fake. On the voice calls, the caller's
number reaches `khatamind_chat` from the call page link; without one, the endpoint returns an explicit
`missing phone` error rather than guessing.

### The live voice agent, inside Kipps

Screenshots from the Kipps dashboard (22 Dec 2026), cropped so that no account details show. The caller is
Ramesh, a made-up customer of the made-up shop.

| **The agent.** "KhataMind Voice Agent" greets callers in Hinglish and matches the caller's language. | **Its functions.** `khatamind_chat` is an API Function that sends every ordering, khata and payment request to KhataMind. |
|---|---|
| ![Kipps voice agent: persona and instructions](docs/screenshots/kipps_voice_agent.png) | ![Kipps voice agent functions: manage_contact, khatamind_chat, end_call](docs/screenshots/kipps_voice_functions.png) |
| **A real call.** The caller orders in Hindi; each turn calls `khatamind_chat`; the bill is ₹101, then "khata or UPI?". 2 min 25 s, 16.45 credits. | **Saved in Kipps Contacts.** The call's outcome lands in the custom fields: stage `awaiting_payment`, language `hi`, reminder consent, and a summary noting the credit-limit request went to the owner. This call was filed under an unnamed contact. |
| ![Kipps call log: transcript with khatamind_chat tool calls](docs/screenshots/kipps_voice_call.png) | ![Kipps contact with KhataMind custom fields filled in](docs/screenshots/kipps_voice_contact.png) |

---

## 🛡️ Guardian and handoff

The LLM **never writes money**. It proposes an intent or extracted rows; Python does the arithmetic; the Guardian
decides **allow / escalate / block / defer** and logs its reasons.

| Action | Rules |
|---|---|
| Order | Duplicate within 10 min → block · credit limit exceeded, first-time credit, open dispute, order > ₹2,000, quantity > 20 → escalate |
| Khata OCR row | Confidence < 0.8 or amount > ₹10,000 → held as `pending_confirm`, excluded from balance |
| Payment webhook | Bad signature, unknown reference, replay, reused txn id, simulated body on the real endpoint, wrong provider for the link → block · amount mismatch → escalate |
| Outbound message | No consent → block · open dispute → block · > 2 proactive messages in 24 h → block · 9 PM–8 AM IST → defer |
| Strategy change | Only after the owner approves (`strategy_change` escalation) |

**Ethics by design:** credit decisions stay with the merchant. No autonomous credit denial, no limit increases, no
debt-collection messages. A payment reminder goes out once, only for a link the customer asked for. `STOP` works
at any time. Escalations carry the customer's last words, a proposal and the exact reply options; open ones get
an SLA reminder after 30 minutes.

---

## Models and evidence (honest numbers, synthetic data)

| Area | Label | Result | Report |
|---|---|---|---|
| Conversation agent | SYNTHETIC EXPERIMENT | 209 scenarios. **Fresh held-out v2: blind first run 65/76 (86%)**, frozen by hash before any fix; 71/76 before its failures were revealed, 73/76 after the one-time reveal (3 remaining are a deliberate change: a bare "yes" now asks *khata or UPI?* instead of writing credit). First held-out set: 14/26 blind, now a regression set. Dev 107/107. Safety 37/37, 0 violations. Rule engine only; Claude not yet measured (no key). | [`evals/FINAL_REPORT.md`](evals/FINAL_REPORT.md) |
| Red Team Lab | SYNTHETIC EXPERIMENT | 375 conversations, 26 personas, 5 languages, judged by database state in an isolated shop. Held-out banks **48/57 and 50/62 blind** (57/57 and 60/62 now). 0 privacy or consent violations in the current run. | [`evals/redteam/REPORT.md`](evals/redteam/REPORT.md) |
| Reorder timing | TRAINED MODEL | Chronological split. Gradient boosting chosen on validation: test MAE **3.16 days** vs 4.58 for the median-interval rule. The transformer (3.38) **lost on all 4 seeds** and took ~3× longer; kept as research only. GBM's 80% intervals under-cover (72%). | [`evals/FORECAST.md`](evals/FORECAST.md) |
| Discovery recommendations | TRAINED MODEL | LightGCN recall 0.572 vs popularity 0.524 vs item-CF 0.534. Gain over popularity **+0.048, 95% CI [−0.010, +0.102]: includes zero**. Clearer for cold-start customers (0.425 vs 0.233, n = 16). Repeat orders use personal frequency, which beats every model there. | [`evals/RECSYS.md`](evals/RECSYS.md) |
| Reminder strategy | SIMULATION | Under default assumptions, **reminding at each customer's usual cycle beats my forecast-timed reminders**; mine win only when forecast error is ~1 day. The twin caught my v1 rule over-messaging (milk reminders after every purchase); the live rule was fixed. | [`evals/TWIN.md`](evals/TWIN.md) |
| Business × Trust | SIMULATION | Strategies that break a customer protection (consent, no collection messages, messages a week, opt-outs, customers lost, off-target messages; checked on the bad end of the runs) are set aside **before** profit is compared. At default assumptions the honest answer is **no reminders**: the most profitable option (usual-cycle reminders) breaks the opt-out and frequency limits, and my forecast reminders are off-target more than half the time. When customers barely mind messages, weekly reminders are recommended over a more profitable twice-a-week offer that loses more customers. | [`evals/STRATEGY.md`](evals/STRATEGY.md) |

Reproduce: `python evals/run_eval.py`, `python evals/recsys_eval.py`, `python evals/forecast_eval.py`
(transformer needs `requirements-research.txt`), `python evals/twin_eval.py`, `python evals/strategy_eval.py`,
`python scripts/redteam.py`. Everything in one place: [`evals/FINAL_REPORT.md`](evals/FINAL_REPORT.md). A skeptical review of my own
claims is in [`docs/judge-audit.md`](docs/judge-audit.md).

---

## What's next (plans, not built yet)

Nothing in this section exists yet. It is what I would do after the hackathon, in this order:

1. **Link every live voice call to the right customer contact** in Kipps, so the call summary lands on the
   caller's contact and not an unnamed one.
2. **Pilot with 3 to 5 real kirana shops**, measuring order accuracy, owner time saved, repeat purchases and
   opt-outs, with the owner's consent and real data handled under a proper privacy setup.
3. **Measure whether a reminder causes extra sales**, by comparing reminded customers with similar customers who
   were not reminded, so sales that would have happened anyway are not counted.
4. **Stock planning within a budget**: suggest what to restock and how much, with the owner approving every
   purchase order.

## Quick start (no keys needed)

```bash
git clone https://github.com/shrevid03/khatamind && cd khatamind
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python scripts/demo.py                                 # terminal walkthrough of the full story
TIME_SCALE=3600 uvicorn khatamind.main:app --reload    # website http://localhost:8000, dashboard /dashboard
pytest -q                                              # 160 tests
```

Defaults: **MOCKED** Kipps (a strict in-process fake that rejects anything the published API wouldn't accept),
**SIMULATED** payments, and a seeded **synthetic** kirana (30 products with Hindi/Tamil/Marathi aliases, 10
customers, 60 days of khata). `TIME_SCALE=3600` makes an hour of follow-ups pass in a second; the dashboard has
fast-forward buttons.

### Go live on Kipps.AI

Follow [`docs/kipps-setup.md`](docs/kipps-setup.md): API key, WhatsApp agent, AI tab (voice notes, TTS), six
`km_*` templates, two API Functions, Default Instructions, deploy (Render), then `python scripts/kipps_check.py`.
Optional: `ANTHROPIC_API_KEY` (Claude `claude-opus-5-5` for khata photos and free-form intents; otherwise the
rule engine answers and the trace says `engine: rules`), Razorpay **test** keys, a workflow campaign UUID.

## API

| Endpoint | Caller | Purpose |
|---|---|---|
| `POST /kipps/tools/chat` `{phone, message}` | Kipps agent (API Function) | Every shop turn → `{reply, voice_text, reply_as_voice, tts_locale, intent, balance}` |
| `POST /kipps/tools/khata-rows` `{phone, rows}` | Kipps agent (owner's khata photo) | Owner-only khata import |
| `POST /kipps/tools/{balance,statement,order,pay-link,handoff}` | Kipps agent | Fine-grained tools |
| `POST /webhooks/whatsapp` · `/webhooks/missed-call` | Kipps webhook / n8n | Inbound message · missed-call lead |
| `POST /webhooks/payment` + `X-KhataMind-Signature` | Simulate button | **SIMULATED** Razorpay-format confirmation (no money moves) |
| `POST /webhooks/razorpay` + `X-Razorpay-Signature` | Razorpay (test mode only) | `payment_link.paid`, deduped by `x-razorpay-event-id` |
| `POST /owner/message` · `/owner/khata` · `/owner/escalations/{id}/{approve,reject}` | Owner | Questions, khata photo, decisions |
| `POST /api/twin` · `GET /api/twin/strategy` · `POST /owner/twin/apply` | Dashboard | Twin Lab run · current strategy · ask owner to approve |
| `POST /api/strategy` · `POST /owner/strategy/apply` | Dashboard | Business × Trust check (protections, then profit) · ask owner to approve (refused if a protection breaks) |
| `GET /api/traces` · `/api/forecast/{phone}` · `/api/recs/map` · `/api/evidence` · `/api/state` | Dashboard | Live data |

Owner and machine endpoints require `Authorization: Bearer <TOOLS_API_TOKEN>` when the token is set; the
dashboard asks for it once per tab.

## Project structure

```
khatamind/
  engine.py         workflow: save → action → follow-up → escalate; scheduler jobs; strategy approval
  kipps.py          Kipps REST client (retries, template variable mapping)   kipps_fake.py  strict fake server
  brain.py          Claude structured outputs + multilingual rule engine      lang.py  replies + speakable()
  guardian.py       deterministic safety checks                               basket.py  repeat/budget basket
  payments.py       UPI links, simulated Razorpay-format webhooks, Razorpay test-mode Payment Links
  intelligence.py   profiles, segments, digest     twin.py  Twin Lab simulator    strategy.py  Business × Trust check
  ml/               synth.py (synthetic market) · forecast.py · forecast_transformer.py (research)
                    replenish.py (deployed GBM) · recsys.py · service.py (deployed LightGCN)
  main.py           FastAPI app; site.html (website), dashboard.html, sandbox.py (Try it)
evals/              scenario suite, recommender, forecast and twin reports
scripts/            demo.py · kipps_check.py
tests/              160 tests (end-to-end, Kipps contract, Razorpay contract, safety gate, twin properties, sandbox isolation, narration, delivery states, atomic orders)
docs/               architecture, Kipps setup guide, knowledge base, demo script, judge audit, screenshots
n8n/                optional n8n flow
```

## Privacy, security and limitations

- Secrets live only in environment variables; nothing is sent to the browser. Logs mask phone numbers in traces.
- Only the shop's own customers are contacted; proactive messages need opt-in and stop with STOP.
- Webhooks are HMAC-verified, idempotent, and separated by provider; live Razorpay keys are refused.
- Limitations: synthetic data only; Kipps integration not yet verified live; fresh held-out understanding accuracy is
  92% with the rule engine (Claude not yet measured), on scenarios written by the same team; twin effect sizes are assumptions; the TTS per-message
  voice choice and API-Function phone passing need live confirmation. See [`docs/judge-audit.md`](docs/judge-audit.md).

## License

MIT. Built during Kipps.AI Agentic AI Hackathon Season 2 (13–20 Dec 2026).
