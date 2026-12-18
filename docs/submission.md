# Submission form text (copy and paste)

Fields in square brackets still need you before you submit.

**Project name**
KhataMind: From Udhaar to Intelligent Commerce

**Track**
Sales (automate lead to close)

**One-line pitch**
A voice-first, multilingual WhatsApp sales agent for kirana stores that turns the handwritten udhaar khata into
orders, verified payments and follow-ups, while every credit decision stays with the shop owner.

**GitHub repository**
https://github.com/shrevid03/khatamind

**Demo video (5 minutes or less)**
[paste the video link]

**Live demo**
[paste the Render URL, or write "Run locally: see README → Quick start"]

**Description (short)**
Kirana stores run on a handwritten khata and WhatsApp. KhataMind reads a photographed khata page into Kipps
Contacts, then sells on WhatsApp in Hindi, Hinglish, Tamil, Marathi or English. A customer can say "pichle mahine
wala saman bhej do, sugar hata dena, 1500 ke andar" and get a basket that repeats last month, drops sugar, fits
the budget and checks stock. Payments change the ledger only on a signed webhook, never on a screenshot. Reorder
reminders go only to customers who agreed, and a missed call becomes a Kipps voice call if WhatsApp gets no reply.
A deterministic Guardian sends every credit question to the owner: the agent never extends credit, raises a limit
or chases a debt on its own.

We also built tools to check our own claims. A Red Team Lab attacks the agent with 375 synthetic conversations and
judges each by the database. A Twin Lab and a Business × Trust check decide whether reminders are worth sending,
with customer protections applied before profit. At default assumptions the honest answer was "no reminders".

**How it uses Kipps.AI**
- Contacts: every customer is created and updated with 13 tags and 11 custom fields (balance, credit limit,
  language, stage, consent). The stage moves new → active → order_placed → awaiting_payment → paid / dispute /
  at_risk / dormant.
- WhatsApp agent: the Kipps agent calls KhataMind as an API Function and uses its own voice-note transcription and
  voice replies. KhataMind sends approved templates through the send-template API.
- Missed calls: `/contacts/from-call/`, then a workflow campaign starts a voice call after 48 hours with no reply.
- Automated steps: save the contact → quote, order or payment link → reminders, owner digest and voice fallback.

**Indian languages**
Hindi, Hinglish, Tamil, Marathi and English, detected per message and saved on the contact.

**Bonus items**
- Architecture diagram: `docs/architecture.png`
- Security report: `docs/security-report.md` (our threat model, the Red Team Lab, and a disclosure draft for
  Kipps about API read endpoints whose schema returns secret fields)
- Honest evaluation: `evals/FINAL_REPORT.md`, blind numbers first

**What is verified and what is not**
Verified live on Kipps: API authentication, custom fields, tags and assignees. [Update after WhatsApp is connected:
WhatsApp agent and templates.] Payments are simulated in Razorpay's format unless test keys are set. All customers
and results are synthetic; we claim no real-shop outcomes. The Integrations page in the app shows each row's
status.

**Results (all on synthetic data)**
- Red Team held-out banks, blind first run: 48/57 and 50/62.
- Language understanding, fresh held-out set, blind first run: 65/76.
- Reorder forecaster: 3.16 days average error vs 4.58 for a simple rule. A transformer we tried lost.
