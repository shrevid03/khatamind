# Connecting KhataMind to Kipps.AI

Sources checked on 16 Dec 2026: the Kipps API reference (`https://backend.kipps.ai/api/docs/`, OpenAPI schema
copied to `tests/fixtures/kipps-openapi.json`), the Developer API page, and the WhatsApp agent pages for AI
settings, API Function, WhatsApp Function, built-in functions and templates on `docs.kipps.ai`. Dashboard names
below are quoted from those pages. Anything the docs do not state is marked **(verify)**.

## How the pieces fit

```
Customer WhatsApp ──► Kipps WhatsApp AI Agent ──(API Function: khatamind_chat)──► KhataMind /kipps/tools/chat
   text / voice note      native STT for voice notes                               Guardian, khata, orders,
   photo                  native TTS voice replies (audio receipts)                basket planner, ledger
                          native "Assign to Human Agent" handoff                         │
                                                                                         ▼
KhataMind ──► Kipps REST API: Contacts (+11 custom fields, tags, assignee), send-template (alerts, receipts,
              reminders), contact filter (consented audiences), workflow webhook (missed-call / voice follow-up)
```

* In a live chat, the **Kipps agent speaks KhataMind's reply** (as text, or as a voice note when TTS is on).
* Messages KhataMind starts itself (owner alerts, receipts, reminders, digests) go out as **approved templates**
  through `POST /integrations/external/whatsapp/send-template/`. Kipps' public API has no free-form send endpoint,
  and WhatsApp needs a template outside the 24-hour window anyway.
* Every proactive message passes the Guardian first (consent, open disputes, quiet hours, frequency cap).

## What is live on submission day: the voice agent

Meta disabled the shop's WhatsApp Business account on 20 Dec, before its first message, so the live Kipps channel
is a **voice agent** that calls the same API Function. To reproduce it:

1. In Kipps, create a voice agent (no phone number is needed for web calls). Set a Hindi voice and a short call
   limit (we use 5 minutes) to protect credits.
2. Add the API Function `khatamind_chat` exactly as in Step 5, with the header
   `Authorization: Bearer <TOOLS_API_TOKEN>` (the value from your server's environment; never commit it).
3. Paste the instructions from Step 6, adjusted for speech: read the `reply` field aloud, keep amounts exactly as
   returned, never say a link was sent unless the reply says so, and send credit or limit requests to the owner.
4. Start a web call from the agent's call page. Pass the customer's number in the page link (`phone_number`,
   `caller_id`) and their name (`caller_name`), so KhataMind knows who is calling and Kipps can file the call
   summary under that contact **(verify: our second call was filed under an unnamed contact; the corrected link is
   untested)**.
5. Wake the server first on free hosting (open `/health`), because a slow first answer makes the agent retry.
   KhataMind answers a repeated identical tool call with its first reply, so a retry no longer doubles an order.

## Step 1. Developer API key (5 minutes)

1. Kipps dashboard → **Developer** → **Access Developer Tools** → copy the key. It is shown only once.
2. Send it privately (not in a public channel or the repo). KhataMind sends it as `Authorization: Api-Key <key>`.
3. Check: `curl -H "Authorization: Api-Key $KIPPS_API_KEY" https://backend.kipps.ai/test/` should return
   `{"message": "Credentials are valid."}`.

## Step 2. WhatsApp number + agent (needs Meta, start now)

1. Dashboard → **Integration** → **WhatsApp Business** card → **Integrate** → finish the Meta authorisation.
2. On the same card, **Add Payment** (template messages fail without credits).
3. Create a **WhatsApp AI Agent**. In **WhatsApp settings** pick the number, name it "KhataMind", **Save**.
4. Make sure the number is in **LIVE** mode (Profile page).
5. Tell me the agent name. KhataMind finds its UUID through `GET /integrations/external/whatsapp/agents/`.

## Step 3. AI tab of the agent

* **Default Instructions:** paste the block in Step 6.
* **LLM provider and model:** any. Anthropic is available if you want Claude.
* **Voice notes:** turn on (AI Model Transcription, 1 credit per 30 s). Turn on **TTS voice replies**
  (ElevenLabs, Cartesia or OpenAI voice) so receipts and balances can be heard, not just read.
* **Enable image understanding:** on (owner can photograph a khata page).
* **Knowledge Base:** upload `docs/kipps-knowledge-base.md` (shop timings, delivery area, credit policy), then **Train**.
* **Save.**

## Step 4. Templates (Meta review, start now)

Agent sidebar → **Template** → **+ Create Template**. Language **English (US)** unless noted. KhataMind fills
the variables in order; it never puts line breaks in a variable (WhatsApp rejects them).

| Name | Category | Body |
|---|---|---|
| `km_order_update` | UTILITY | `Hi {{1}}, here is an update from {{2}}: {{3}}. Reply to this message if you need help.` |
| `km_payment_receipt` | UTILITY | `Hi {{1}}, {{2}} has received your payment. {{3}}. Thank you!` |
| `km_reminder` | MARKETING | `Hi {{1}}, a quick note from {{2}}: {{3}}. Reply STOP to stop these messages.` |
| `km_welcome` | UTILITY | `Thanks for calling {{1}}! You can order, check your khata balance or pay right here on WhatsApp. Send a text or a voice note in Hindi, English, Tamil or Marathi.` |
| `km_owner_alert` | UTILITY | `KhataMind alert for {{1}}: {{2}}. Reply here with approve, reject or modify.` |
| `km_owner_digest` | UTILITY | `Daily summary for {{1}}: {{2}}. Reply "report" any time for the latest numbers.` |

WhatsApp rejects templates that start or end with a variable, so every body ends with fixed text.
Sample values for review: `Ramesh`, `Sharma Kirana Store`, `Order #12 for Rs 1,407 is confirmed on your khata`.
If a template stays `PENDING` after Meta approves it, press **Sync with Meta**.

## Step 5. API Functions (the agent calls KhataMind)

KhataMind must be reachable on HTTPS first (Step 7). Agent sidebar → **Functions** → **+ Add Function** →
**API Function**. Header for every function: `Authorization: Bearer <TOOLS_API_TOKEN>` (I will send you the value).

| Function Name | Method + URL | Payload schema | Description (paste as is) |
|---|---|---|---|
| `khatamind_chat` | `POST {BASE}/kipps/tools/chat` | `phone: string (required)`, `message: string (required)` | Call this for EVERY customer or owner message about balance, udhaar, khata, hisaab, ordering items, repeating an order, budgets, payment, UPI, a wrong entry, reminders or STOP. Pass the exact message text (the transcript for voice notes) and the customer's WhatsApp number. Reply with the `reply` field exactly, without changing amounts. |
| `khatamind_khata_rows` | `POST {BASE}/kipps/tools/khata-rows` | `phone: string (required)`, `rows: string (required)` | Call this when the shop owner sends a photo of a handwritten khata page. Read each line and pass it as `Name | date | items | amount | udhaar or jama`, one line per entry. Reply with the `reply` field. |

Also add the built-in **Assign to Human Agent** (Assignment Mode: Specific Person → the owner). Description:
"Use when KhataMind's reply says the owner will take over, or the customer insists on a human."

**(verify) Customer phone number in API Functions.** The docs say WhatsApp functions use the active session's
number automatically but do not say whether an API Function can receive it. The first live chat test checks
this (KhataMind logs a `missing phone` error in the trace if it arrives empty). If
the agent cannot fill `phone`, the fallback is to put `{{phone_number}}` in Default Instructions (a documented
placeholder for voice agents and WhatsApp function parameters) **(verify)**.

## Step 6. Default Instructions (paste into the AI tab)

```
You are the WhatsApp assistant of {{shop name}}, a neighbourhood kirana store.
For anything about balance, udhaar, khata or hisaab, ordering, repeating last month's order, a budget,
payment or UPI, a wrong entry, reminders or STOP, call khatamind_chat with the customer's exact words and
their WhatsApp number, then reply with the returned `reply` text exactly. Never invent prices, balances,
discounts or credit decisions: only KhataMind's reply may state money amounts.
For shop timings, delivery area or general questions, answer from the Knowledge Base.
Reply in the customer's language (Hindi, Hinglish, English, Tamil or Marathi).
If the customer sent a voice note, or khatamind_chat returns reply_as_voice = true (for example the customer
wrote "suno" after a receipt), reply with a voice note that says the returned `voice_text`.
```

**Audio receipts, how they reach WhatsApp.** WhatsApp templates (the only way to message a customer outside a
live chat) cannot carry audio; Kipps template headers allow text, image, video or document only. So the payment
receipt goes out as the `km_payment_receipt` template with the line "🔊 reply 'suno' to hear it". When the
customer replies, a live chat is open, KhataMind answers with `reply_as_voice: true` and a plain `voice_text`
(no emoji, links or transaction ids; ₹ spoken as rupaye/rupees), and the agent's TTS voice replies speak it.
**(verify)** whether the agent can choose a voice reply per message from the tool result, or only mirrors voice
notes; if only mirroring, the receipt is still sent as text and the dashboard has a browser-voice fallback.

## Step 7. Make KhataMind reachable (pick one)

* **Render (recommended for judging):** after the GitHub repo exists, New → Web Service → the repo →
  build `pip install -r requirements.txt`, start `uvicorn khatamind.main:app --host 0.0.0.0 --port $PORT`,
  add the `.env` values as environment variables. Gives a stable `https://…onrender.com` URL.
* **ngrok (fastest for testing):** `ngrok http 8000` on your laptop. The URL changes on each restart.

## Step 8. Optional services

| Service | Needed for | What to send me |
|---|---|---|
| Anthropic API key | Claude for intent and khata photos on the KhataMind side (rules engine works without it) | the key, privately |
| Razorpay **test mode** | Real test-mode payment links + signed webhooks (otherwise payments stay SIMULATED) | Key ID (`rzp_test_...`), Key Secret, and the webhook secret (below) |
| Workflow campaign (Kipps) | Missed-call follow-up: WhatsApp welcome, then a voice call if no reply | campaign UUID of a Workflow campaign that starts with an **API/Webhook trigger** node **(verify UI name)** |

**Razorpay test mode, step by step (optional).** 1. Sign up at razorpay.com and stay in **Test Mode** (toggle at
the top of the dashboard). 2. Account & Settings → API Keys → Generate Test Key; copy Key ID and Key Secret (the
secret is shown once). 3. After KhataMind is on Render (Razorpay blocks ngrok URLs for webhooks): Account &
Settings → Webhooks → Add New Webhook, URL `{BASE}/webhooks/razorpay`, type a secret, tick **payment_link.paid**,
save (test mode asks for OTP `754081`). 4. Send me the three values privately. Live keys are refused by the code.

## Step 9. Verify

```bash
cp .env.example .env    # fill KIPPS_API_KEY, MOCK_KIPPS=false
python scripts/kipps_check.py --test-contact +91XXXXXXXXXX
```

It runs each check, prints PASS or FAIL with the HTTP status, and writes `docs/kipps-verification.json`.
PROJECT_STATUS.md only moves a capability to **REAL + VERIFIED** when that file shows a pass.

1. Auth (`GET /test/`, then `/tenant/user-profile/`)
2. WhatsApp agents and templates are listed, and template fields are read for every `km_*` template
3. Custom fields and tags are created (idempotent)
4. Test contact created, read back with its custom fields, updated
5. Consent audience via `POST /api/v1/contacts/contacts/filter/`
6. One `km_order_update` template sent to the test number (only with `--send`)
7. Workflow webhook (only with `--voice`)
