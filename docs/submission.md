# Submission form text (copy and paste)

Updated 23 Dec 2026 for the live Kipps voice agent and the WhatsApp ban. Fields in square brackets still need you.

**Project name**
KhataMind: From Udhaar to Intelligent Commerce

**Track**
Sales (automate lead to close)

**One-line pitch**
A voice-first, multilingual sales agent on Kipps.AI for kirana stores: customers order and ask about their udhaar
by voice in Hindi, and every credit decision stays with the shop owner.

**GitHub repository**
https://github.com/shrevid03/khatamind

**Demo video (5 minutes or less)**
[paste the YouTube link]

**Live demo**
https://khatamind.onrender.com (website and live sandbox) and https://khatamind.onrender.com/dashboard (owner app).
Free hosting, so the first load can take 1 to 3 minutes to wake up.

**Description (short)**
Kirana stores run on a handwritten udhaar khata and phone calls. KhataMind is the agent behind the counter. A
customer calls the shop's Kipps voice agent and says "do packet doodh aur ek bread chahiye". The agent passes it to
KhataMind, which prices it from the shop's own list, reads back the ₹101 bill, asks "khata or UPI?", and records the
order. When the customer asks to raise their udhaar limit, a deterministic Guardian sends it to the owner instead
of agreeing. The agent never extends credit, raises a limit or chases a debt on its own. The same engine reads a
photographed khata page, builds budget baskets ("last month's order, no sugar, under ₹1,500"), changes the ledger
only on a signed payment webhook (never a screenshot), and sends follow-ups only to customers who agreed.

We also built tools to check our own claims. A Red Team Lab attacks the agent with 375 synthetic conversations and
judges each by the database: 48/57 and 50/62 on two held-out sets, run blind once. A Twin Lab and a Business ×
Trust check decide whether reminders are worth sending, with customer protections before profit. At default
assumptions the honest answer was "send no reminders".

**How it uses Kipps.AI**
- Voice agent (live): a Kipps voice agent calls KhataMind's `khatamind_chat` API Function on every turn. Two real
  test calls on 22 Dec. The first found a real bug (a slow first answer made the agent retry and the bill doubled);
  we fixed it the same night and the second call billed correctly. Kipps saved the call summary in Contacts.
- Contacts: 11 custom fields (balance, credit limit, language, stage, consent and more) and 13 tags, created on
  the live account. The stage moves new → active → order_placed → awaiting_payment → paid / dispute / at_risk /
  dormant.
- Automated steps: save the customer and order → bill, khata or UPI link, owner approval for credit → reminders,
  owner digest, and a missed-call welcome followed by a voice call.
- WhatsApp agent: built and connected to the shop's number on 20 Dec, but Meta disabled the new WhatsApp
  Business account before its first message (appeal: "Disabled, Permanent") and rejected our templates. So the
  WhatsApp conversations in the demo run in our own simulator with a made-up shop, clearly labelled. They use the
  same `khatamind_chat` function as the live voice agent.

**Indian languages**
Hindi, Hinglish, Tamil, Marathi and English, detected per message and saved on the contact. The live voice agent
speaks Hindi.

**Bonus items**
- Voice: live Kipps voice agent in Hindi.
- Architecture diagram: `docs/architecture.png`
- Security report: `docs/security-report.md` (our threat model, the Red Team Lab, and a disclosure draft for Kipps
  about API read endpoints whose schema returns secret fields)
- Honest evaluation: `evals/FINAL_REPORT.md`, blind numbers first.

**What is verified and what is not**
Verified live on Kipps: the voice agent calling KhataMind on real calls; and, on 23 Dec with a test contact,
KhataMind's own Kipps client creating, reading back and updating a contact, finding it by phone, and pulling the
consented audience through Kipps' filter (that run found and we fixed a bug: the filter needs a `page`
parameter); plus API authentication, custom fields, tags and assignees. Not yet proven: the voice call summary was
saved under an unnamed contact (a fix is untested); template sends and the missed-call flow have not run live;
WhatsApp is blocked by Meta. Payments are simulated in Razorpay's format. All customers and results are synthetic: we claim
no real-shop outcomes. The Integrations page in the app shows each row's status.

**Results (all on synthetic data)**
- Red Team held-out banks, blind first run: 48/57 and 50/62.
- Language understanding, fresh held-out set, blind first run: 65/76.
- Reorder forecaster: 3.16 days average error vs 4.58 for a simple rule. A transformer we tried lost.
