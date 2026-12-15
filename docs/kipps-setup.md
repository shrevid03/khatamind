# Connecting KhataMind to Kipps.AI

KhataMind talks to Kipps through its REST API (`https://backend.kipps.ai/api/docs/`). The Kipps WhatsApp agent
calls KhataMind as a tool. The menu names below describe the Kipps dashboard during the hackathon and may differ
slightly.

## 1. Keys and IDs → `.env`

| Variable | Where to find it |
|---|---|
| `KIPPS_API_KEY` | Kipps dashboard → Settings / API keys. It is sent as the `Authorization` header. If your key needs a prefix, set `KIPPS_AUTH_PREFIX` (for example `Bearer`). |
| `KIPPS_WHATSAPP_AGENT_UUID` | `python scripts/kipps_check.py` lists your WhatsApp agents (`GET /integrations/external/whatsapp/agents/`) |
| `KIPPS_VOICE_CAMPAIGN_UUID` | Create a voice campaign whose workflow starts with an **API/Webhook trigger** node. Copy the campaign UUID from the URL. |
| `KIPPS_OWNER_ASSIGNEE_ID` | `GET /api/v1/contacts/contacts/assignees/` |
| `PUBLIC_BASE_URL` | Where KhataMind is reachable, for example `ngrok http 8000` → `https://xxxx.ngrok-free.app` |
| `TOOLS_API_TOKEN` | Any long random string. Kipps must send it as `Authorization: Bearer <token>`. |

Then run:

```bash
python scripts/kipps_check.py --test-contact +91XXXXXXXXXX
```

This checks auth, lists templates, creates KhataMind's 11 custom fields and 13 tags on Contacts, and upserts a
test contact.

## 2. WhatsApp templates (business-initiated messages)

Create these templates in your Kipps WhatsApp agent and get them approved. Each has **one body variable**, which
KhataMind fills with the full localised message. The variable is passed as the `message` parameter. Check the
exact field name with `GET /integrations/external/whatsapp/template-fields/` and adjust if needed.

| Template | Category | Example body |
|---|---|---|
| `khata_owner_alert` | Utility | `KhataMind alert: {{1}}` |
| `khata_owner_digest` | Utility | `Aaj ka hisaab: {{1}}` |
| `khata_receipt` | Utility | `Payment receipt: {{1}}` |
| `khata_pay_reminder` | Utility | `Payment link reminder: {{1}}` |
| `khata_reorder_nudge` | Marketing | `{{1}}` |
| `khata_welcome` | Marketing | `{{1}}` |
| `khata_festival_offer` | Marketing | `{{1}}` |
| `khata_message` | Utility | `{{1}}` (used only when pushing replies outside the agent session) |

## 3. Let the WhatsApp agent call KhataMind (API Function)

In the agent's **Flow Builder / API Functions**, add a function:

- **Name:** `khatamind_chat`
- **Method / URL:** `POST {PUBLIC_BASE_URL}/kipps/tools/chat`
- **Headers:** `Authorization: Bearer {TOOLS_API_TOKEN}`, `Content-Type: application/json`
- **Body:** `{"phone": "{{customer_phone}}", "message": "{{last_user_message}}"}`
- **Response:** use the `reply` field

Add this to the agent's instructions:

> You are the WhatsApp assistant of {shop}. For ANY message about balance, udhaar, khata/hisaab, ordering items,
> payment/UPI, a wrong entry, reminders/STOP, or talking to the owner, call `khatamind_chat` with the customer's
> exact message and reply with its `reply` text **verbatim**. For voice notes, pass the transcription. For other
> questions, such as shop timings or delivery area, answer from the Knowledge Base.

Put the shop's catalogue, timings, delivery area and credit policy in the **Knowledge Base**.

**Owner's number:** messages from `OWNER_WHATSAPP` are routed to the owner assistant automatically. The owner can
ask *"aaj kitna becha?"* or reply *"approve 12"*. To digitise a khata page, the owner sends the photo, or uses the
dashboard's *Khata photo* tab, which posts to `/owner/khata`.

## 4. Alternative: n8n

Import `n8n/khatamind-flow.json`. A Webhook node receives the inbound message, an HTTP Request node posts it to
`/kipps/tools/chat`, and the reply goes back in the webhook response. A Cron node calls `/admin/tick` every
minute, which is useful when the server runs serverless.

## 5. Missed calls

If the shop number is on Kipps telephony, point its missed-call webhook to `POST /webhooks/missed-call` with
`{"phone": "...", "call_id": "..."}`. KhataMind then calls `contacts/from-call/`. With any other IVR or
missed-call provider (Exotel, Knowlarity), send just the phone number.
