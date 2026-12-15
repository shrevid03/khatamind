# KhataMind: 5-minute demo video script

**Before recording**
- Best: the deployed app with live Kipps (`Kipps: live` in the header) and a real phone running WhatsApp next to
  the screen. Fallback: local `TIME_SCALE=3600 uvicorn khatamind.main:app` on a fresh database (`Kipps: mock`).
  Say which one the video shows; never call a mock "live".
- Have a real handwritten khata page ready to photograph.
- Pre-warm: open **Models & evidence** once so the models are trained before you record.

| Time | Screen | Say (voice-over) |
|---|---|---|
| 0:00–0:20 | `docs/architecture.png` | "A kirana runs on a handwritten khata. KhataMind turns it into a WhatsApp sales agent built on Kipps.AI Contacts and the Kipps WhatsApp agent, with a Guardian that checks every action involving money." |
| 0:20–0:50 | **Customers & khata** → upload the photo | "The owner photographs the khata. Clear rows go into the ledger and onto each customer's Kipps contact. A smudged row is held, and the owner is asked on WhatsApp." Owner chat → `approve 1`. |
| 0:50–1:40 | **WhatsApp** → Ramesh: *"Pichle mahine wala samaan repeat kar do, sugar hata dena aur budget 1500 ke andar rakhna"* then **Agent trace** | "One sentence: repeat last month, no sugar, under ₹1,500. The basket planner does exactly that, checks stock and substitutes. The trace shows every agent step and every Kipps call, with decisions, not hidden reasoning." Point at the ✨ suggestion: "One new product, with its reason: customers with baskets like his often buy it." |
| 1:40–2:15 | Lakshmi: *"2 பால், 1 அரிசி"* → *"UPI"* → pay page → Simulate → *"கேள்"* | "Tamil in, Tamil out. The ledger changes only on a signed payment webhook. This one is **simulated**, in Razorpay's format, and labelled so; with Razorpay test keys it uses real test-mode links. A screenshot is never proof. The receipt invites 'suno', and the agent replies with a voice note." Play the 🔊 listen. |
| 2:15–2:50 | Sunita: *"5 ghee"* → *"उधार में लिख दो"*; owner: `modify 2 ghee 2` | "This would cross her credit limit, so the Guardian asks the owner with a summary and options. The owner trims it to two, and Sunita is told in Hindi. Credit decisions always stay with the merchant." |
| 2:50–3:20 | **Overview** → Fast-forward 48h; missed call from a new number; owner: *"report"* | "Follow-ups run themselves: reorder reminders timed by a trained forecaster, only with consent; the daily digest for the owner; and a missed call that gets no WhatsApp reply turns into a Kipps voice call." |
| 3:20–4:20 | **Twin Lab** → move *Message fatigue* and *Forecast error* → **Ask to apply** on the winner → owner `approve` | "Before changing how we message real people, the owner tests strategies on simulated customers. Honest result: under default assumptions, reminding at each customer's usual cycle beats our own forecast reminders. The twin also caught our first rule spamming milk reminders, so we fixed it. Nothing changes until the owner approves on WhatsApp." |
| 4:20–4:50 | **Models & evidence** | "What we can and can't claim: 107 of 107 dev scenarios, 16 of 26 held-out, zero safety violations; the transformer forecaster lost to gradient boosting; the graph recommender's gain isn't statistically established yet. All data is synthetic, and it's labelled everywhere." |
| 4:50–5:00 | Overview | "Digitise, sell, verify, follow up, protect, and decide with evidence, on WhatsApp, in the customer's language. That's KhataMind." |

**Recording tips:** 1440×900, bookmarks bar hidden, zoom 110% so Hindi and Tamil are readable. Keep
`python scripts/demo.py` ready as a backup.
