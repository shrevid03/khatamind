# 📒 KhataMind: From Udhaar to Intelligent Commerce

**Kipps.AI Agentic AI Hackathon, Season 2 · Track: Sales (automate lead to close)**

> Bringing AI-powered customer intelligence to Bharat's neighbourhood kiranas, one khata at a time.

KhataMind is a **voice-first, multilingual WhatsApp commerce agent** for kirana stores. It turns the handwritten
*udhaar* notebook into a live digital khata. That khata powers balance checks, orders, UPI payments, reorder
reminders and an AI sales-manager digest for the owner. All of it runs on **Kipps.AI Contacts + the Kipps
WhatsApp agent**, and a **Guardian** agent checks every action that moves money before it happens.

![Architecture](docs/architecture.png)

---

## The problem

Quick-commerce apps know what you buy, when you'll run out, and how to bring you back. India's neighbourhood kiranas run on a handwritten khata, memory and trust. Owners spend hours on balances,
reconciliation and "bhaiya, mera kitna hua?" calls, and they lose repeat sales they could have predicted.
Ledger apps digitise entries, but they don't *act* on them. Many owners and customers would also rather speak
Hindi, Tamil or Marathi than learn a new app.

## The solution: one continuous, autonomous workflow on WhatsApp

| # | Stage | What KhataMind does | Kipps.AI used |
|---|-------|---------------------|---------------|
| 1 | **Digitise** | The owner sends a photo of a khata page. Claude vision extracts name, date, items, amount, udhaar/jama and a per-row confidence. Rows below 0.8 confidence are **held for owner confirmation** on WhatsApp. | Contacts created or updated per customer (`khata-digitized` tag, `udhaar_balance`) |
| 2 | **Understand** | Customers text or send voice notes in **Hindi, Hinglish, Tamil, Marathi or English**. The AI layer extracts the intent and maps items to the catalogue, including *"2 doodh, ek atta aur 1 poha"* and *"2 பால், 1 அரிசி"*. | WhatsApp agent (voice → text), API Function → `/kipps/tools/chat` |
| 3 | **Reconcile** | *"Mera balance kitna hai?"* gets the balance. *"khata dikhao"* gets a statement. *"galat hai"* opens a dispute, and the entry is put on hold until the owner reviews it. | Contact stage → `dispute`, tag `needs-owner` |
| 4 | **Sell** | Builds a bill with a **stock check**, suggests the closest in-stock alternative, and recommends the customer's own staples that are missing from the basket. The order goes on the khata or is paid by UPI. | Contact stage → `order_placed`, `lifetime_value`, `favourite_items` |
| 5 | **Verify** | Sends a UPI deep link and QR page. The ledger updates **only on an HMAC-signed gateway webhook**, which is idempotent and checks the amount. A screenshot alone is never proof. | Receipt template, Contact stage → `paid`, tag `upi-payer` |
| 6 | **Follow up** | One reminder for a UPI link the customer asked for. **Reorder nudges** based on each customer's predicted purchase cycle (only with consent). Daily owner digest. **Voice-call fallback** after a missed call with no WhatsApp reply. | send-template API, Voice campaign inbound webhook |
| 7 | **Protect + escalate** | The Guardian blocks duplicate orders and replayed or forged payments. It escalates when credit limits are breached, for first-time credit, big orders, OCR rows it can't read clearly, and amount mismatches. The owner gets a structured summary and replies *"approve 12"* or *"reject 12"*. Unanswered escalations get an SLA reminder. | Owner alert template, Contact `assignee`, tag `needs-owner` |
| 8 | **Simulate** | A **digital twin** of 200 synthetic shoppers compares three recommendation strategies before any of them reaches real customers. | n/a |

**For the owner on WhatsApp:** *"aaj kitna becha?"*, *"sabse zyada udhaar kiska hai?"*, *"stock"*,
*"kaun reorder karega?"*, *"risk"*, *"pending"*, *"report"*.

**Missed-call ordering:** a customer gives the shop a missed call. A Kipps contact is created (`missed-call` tag),
the customer gets a WhatsApp welcome with today's offers, and if there's no reply in 48h a Kipps voice-bot
callback starts.

### Every submission requirement, checked

| Requirement | Where |
|---|---|
| Contact created/updated in Kipps with tags + custom fields | `engine.sync_contact()`: 11 custom fields, 13 tags, on every state change |
| At least 1 AI action (qualify, book, quote, collect) | Quote (bill), collect (UPI), qualify (credit Guardian), khata OCR |
| At least 2 automated follow-ups, time- or event-based | Pay reminder (24h), reorder nudge (per-customer cycle), escalation SLA (30 min), daily digest, missed-call voice fallback (48h) |
| A stage change on the contact | `khata_stage`: new → active → order_placed → awaiting_payment → paid / dispute / at_risk / dormant |
| Bonus: voice fallback | `_job_missed_call_followup` → Kipps voice campaign webhook |
| Bonus: Indian languages | Replies in hi / Hinglish / ta / mr / en, with script-based detection and a per-contact `language` field |
| Bonus: architecture image + video | `docs/architecture.png`, `docs/demo-script.md` |

---

## Screenshots

| WhatsApp simulator (customer + owner) | Digital-twin strategy comparison |
|---|---|
| ![](docs/screenshots/whatsapp.png) | ![](docs/screenshots/digitaltwin.png) |
| **Customers = Kipps Contacts** | **Live evaluation dashboard** |
| ![](docs/screenshots/customers.png) | ![](docs/screenshots/overview.png) |

---

## How KhataMind uses Kipps.AI

KhataMind is built on Kipps' published REST API (`https://backend.kipps.ai/api/docs/`). Every call is in
[`khatamind/kipps.py`](khatamind/kipps.py):

| Kipps endpoint | Used for |
|---|---|
| `POST/PATCH /api/v1/contacts/contacts/` · `GET ?search=` | Upsert every customer with tags + custom fields (the CRM view of the khata) |
| `POST /api/v1/contacts/contacts/from-call/` | Missed call → contact (when the call came through a Kipps number) |
| `GET/POST /api/v1/contacts/custom-fields/` · `/tags/` | One-time schema setup (`scripts/kipps_check.py`) |
| `POST /integrations/external/whatsapp/send-template/` | Owner alerts, digest, receipts, reminders, reorder nudges, festival offers |
| `GET /integrations/whatsapp-conversation-by-number/` | Reading conversation history |
| `GET /integrations/external/whatsapp/agents/` · `/templates/` | Setup validation |
| `POST /campaign/webhook/{campaign_uuid}/inbound/` | Voice-call fallback through a Kipps voice campaign |

The Kipps WhatsApp agent stays the conversational front door, handling voice notes, the Knowledge Base,
small talk and human takeover. For anything about money or orders it calls one API Function,
`POST /kipps/tools/chat {phone, message}`, and speaks the returned `reply`. See
[`docs/kipps-setup.md`](docs/kipps-setup.md) and the n8n alternative in [`n8n/khatamind-flow.json`](n8n/khatamind-flow.json).

### Customer custom fields kept in sync

`khata_stage` · `udhaar_balance` · `credit_limit` · `language` · `reminder_consent` · `favourite_items` ·
`reorder_cycle_days` · `next_reorder_date` · `lifetime_value` · `customer_segment` (champion / regular / new /
at_risk / dormant) · `last_ai_summary`

---

## 🛡️ Guardian: deterministic safety before every consequential action

The LLM **never writes money**. It proposes an intent or extracted rows. Python does the arithmetic, and the
Guardian decides whether to **allow**, **escalate**, **block** or **defer**. Every decision is logged with its
reasons.

| Action | Rules |
|---|---|
| Order | Duplicate within 10 min → **block** · credit limit exceeded, first-time credit, open dispute, order > ₹2,000, quantity > 20 → **escalate** |
| Khata OCR row | Confidence < 0.8 or amount > ₹10,000 → **escalate** (held as `pending_confirm`, excluded from balance) |
| Payment webhook | Bad HMAC signature, unknown reference, replay, reused txn id → **block** · amount mismatch → **escalate** |
| Outbound message | Reorder or festival nudge without consent → **block** · open dispute → **block** · more than 2 proactive messages in 24h → **block** · 9 PM to 8 AM IST → **defer** |

**Ethics by design:** no unsolicited debt collection. Payment reminders only go out for a UPI link the customer
asked for, and only once. Anyone can send `STOP` at any time to switch off reminders.

## Escalation and handoff design

1. The Guardian (or the customer's *"owner se baat karni hai"*) opens an escalation with a **structured summary**:
   who, what, the amount, the current balance, and why it was escalated.
2. The owner gets it on WhatsApp (`khata_owner_alert` template) and on the dashboard. The Kipps contact is tagged
   `needs-owner`.
3. The owner replies `approve 12` or `reject 12`. KhataMind finishes the action: it commits the order, removes
   the disputed entry, confirms the OCR row or accepts the payment. Then it tells the customer in their language.
4. **SLA:** if the escalation is still open after 30 minutes, the owner gets a reminder and the breach is counted
   on the evaluation dashboard.
5. A rejected credit order becomes a UPI offer, so the sale isn't lost.

## Digital twin: test strategies before deploying

`khatamind/twin.py` simulates 200 synthetic shoppers for 90 days. Each has personal staples and consumption
cycles, responsiveness, a tolerance for irrelevant messages (they opt out when annoyed) and a churn hazard. Every
strategy runs on the same random seed:

| Strategy | Revenue | Lift | Opt-outs | Satisfaction |
|---|---|---|---|---|
| Generic weekly broadcast | ₹5,69,236 | baseline | 186 | 0.55 |
| Purchase-history weekly | ₹5,76,440 | +1.3% | 80 | 0.72 |
| **Context-aware agent (KhataMind)** | **₹7,06,232** | **+24.1%** | **0** | **0.97** |

The live system uses the same context-aware approach: it nudges only when a staple is predicted to run out, with
consent and a frequency cap.

## Live evaluation dashboard

The dashboard at `http://localhost:8000` tracks:
- autonomous task completion
- orders and payments completed by the agent
- Guardian blocks (prevented unauthorised actions)
- escalations, and how many the owner approved (a proxy for unnecessary escalations)
- SLA breaches
- khata rows digitised
- recommendation acceptance
- intent-fallback rate
- Kipps contact syncs

It also has a full audit timeline and a log of every Kipps API call.

---

## Quick start (5 minutes, no keys needed)

```bash
git clone https://github.com/shrevid03/khatamind && cd khatamind
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python scripts/demo.py                                 # terminal walkthrough of the full story
TIME_SCALE=3600 uvicorn khatamind.main:app --reload    # dashboard at http://localhost:8000
pytest -q                                              # 28 end-to-end tests
```

By default it runs on a **mock Kipps client** with seeded synthetic kirana data: 30 products with
Hindi/Tamil/Marathi aliases, and 10 customers with 60 days of khata history. `TIME_SCALE=3600` makes one hour of
follow-ups pass in one second, and the dashboard has *Fast-forward 24h / 48h / 7 days* buttons.

### Go live on Kipps.AI

1. In `.env`, set `MOCK_KIPPS=false`, `KIPPS_API_KEY`, `KIPPS_WHATSAPP_AGENT_UUID`, `OWNER_WHATSAPP`,
   `PUBLIC_BASE_URL` (an ngrok URL or your deployment) and `TOOLS_API_TOKEN`.
2. Run `python scripts/kipps_check.py`. It checks auth, lists agents and templates, and creates the custom
   fields and tags.
3. Create the WhatsApp templates and the API Function in Kipps, as described in
   [`docs/kipps-setup.md`](docs/kipps-setup.md).
4. Optional: set `ANTHROPIC_API_KEY` to use Claude for khata photos, free-form intents and owner questions.
   Without it, a deterministic multilingual rule engine is used, and `.txt` khata transcriptions still work.

## API

| Endpoint | Caller | Purpose |
|---|---|---|
| `POST /kipps/tools/chat` `{phone, message}` | Kipps WhatsApp agent (API Function) | Every customer turn; returns `{reply, intent, balance}` |
| `POST /kipps/tools/{balance,statement,order,pay-link,handoff}` | Kipps agent | Fine-grained tools |
| `POST /webhooks/whatsapp` `{phone, text, media_type}` | Kipps webhook / n8n | Inbound message; reply is pushed via template |
| `POST /webhooks/missed-call` `{phone, call_id}` | Telephony / Kipps | Missed-call lead capture |
| `POST /webhooks/payment` + `X-KhataMind-Signature` | "Simulate payment" button | SIMULATED Razorpay-format confirmation (no money moves) |
| `POST /webhooks/razorpay` + `X-Razorpay-Signature` | Razorpay (test mode only) | Real test-mode `payment_link.paid`, deduped by event id |
| `POST /owner/khata` (multipart) | Owner / dashboard | Khata photo or `.txt` → ledger |
| `POST /owner/message` `{text}` | Owner WhatsApp | Questions + `approve/reject <id>` |
| `POST /campaigns/festival` | Owner | Consent-filtered festival offer |
| `GET /pay/{ref}` | Customer | UPI deep link + QR (sandbox "simulate payment") |
| `GET /api/state` · `/api/sim` · `/api/chat/{phone}` | Dashboard | Live data |

## Project structure

```
khatamind/
  engine.py        workflow: SAVE → ACTION → FOLLOW-UP → ESCALATE, scheduler jobs
  kipps.py         Kipps.AI REST client + in-memory mock
  brain.py         Claude structured outputs (intents, khata vision, owner queries) + rule fallback
  guardian.py      deterministic safety checks
  payments.py      UPI links, HMAC webhook verification
  intelligence.py  purchase cycles, segments, recommendations, digest
  twin.py          digital-twin strategy simulator
  lang.py          language detection + reply catalogue (hi, hinglish, en, ta, mr)
  seed.py          synthetic kirana dataset
  main.py          FastAPI app; dashboard.html
scripts/demo.py    full story in the terminal · scripts/kipps_check.py  Kipps setup check
tests/             28 end-to-end tests
docs/              architecture, Kipps setup, demo video script, screenshots
n8n/               optional n8n flow
```

## Privacy, security and limitations

- Only the shop's own customers are contacted. Proactive messages need opt-in consent and can be stopped with STOP.
- Tool endpoints support a bearer token. Payment webhooks are HMAC-verified and idempotent.
- The hackathon build uses **synthetic data**. Payments are **simulated** (Razorpay-format webhook, no money moves)
  unless Razorpay **test-mode** keys are set; live keys are refused. Each payment is labelled with its source.
- Customer-initiated udhaar settlement through UPI should be confirmed against Kipps/WhatsApp commerce policies
  before going live.
- Roadmap: audio bills (TTS), graph-based recommendations, an MCP server for the owner, and multi-shop support.

## License

MIT. Built during Kipps.AI Agentic AI Hackathon Season 2 (13–20 Dec 2026).
