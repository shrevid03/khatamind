# KhataMind: 5-minute demo video script

**Setup before recording:**
- Run `TIME_SCALE=3600 uvicorn khatamind.main:app` from a fresh database (`rm khatamind.db`).
- Open the dashboard at `http://localhost:8000`.
- Optional: open your real Kipps WhatsApp agent on a phone, next to the screen.
- Have a real handwritten khata page ready to photograph. It looks more authentic than a typed sample.

| Time | Screen | Say (voice-over) |
|---|---|---|
| 0:00–0:25 | Title slide → `docs/architecture.png` | "Quick-commerce apps know exactly when you'll run out of milk. India's neighbourhood kirana has a handwritten khata. KhataMind turns that khata into an autonomous WhatsApp sales agent, built on Kipps.AI Contacts and the Kipps WhatsApp agent." |
| 0:25–1:00 | **Khata photo** tab → upload photo (or *Use sample page*) | "Step 1: Digitise. The owner just photographs the notebook. AI reads every row with a confidence score. Clear rows go straight into the ledger and onto the customer's Kipps contact. A smudged row is held, and the owner gets a WhatsApp asking to confirm it." Switch to **WhatsApp** → owner chat → `approve 1`. |
| 1:00–1:40 | **WhatsApp** tab, customer Ramesh | Click *Mera balance kitna hai?* → *khata dikhao*. Switch to Lakshmi → *என் நிலுவை எவ்வளவு?* "Customers ask in their own language: Hinglish, Hindi, Tamil, Marathi. Voice notes work the same way through the Kipps agent." |
| 1:40–2:30 | Ramesh: *2 doodh, ek atta aur 1 poha* → *aur 2 maggi* → *udhaar mein likh do* | "Step 2: Sell. It checks stock, says poha is out and suggests an alternative, builds the bill, and recommends his usual items. He puts it on the khata, and stock, ledger and his Kipps contact all update." Show **Customers** tab: balance, stage `order_placed`, segment. |
| 2:30–3:10 | Lakshmi: *2 பால், 1 அரிசி* → *UPI* → open link → *Simulate UPI success* | "Step 3: Verify. KhataMind sends a UPI link. The ledger only changes when the payment gateway's signed webhook arrives. A screenshot is never treated as proof, and replays are blocked." Show the receipt in Tamil. |
| 3:10–3:50 | Sunita: *5 ghee* → *उधार में लिख दो*; owner chat shows the alert → `approve 2` | "Step 4: Protect. The Guardian checks every money action. This order would cross Sunita's credit limit, so it goes to the owner with a structured summary. One WhatsApp reply approves it. Duplicates are blocked, and disputes freeze marketing to that customer." |
| 3:50–4:25 | **Overview** → *Fast-forward 48h*; WhatsApp: missed call from a new number | "Step 5: Follow up, automatically. Reorder nudges go out when each customer's staples are predicted to run out, only with consent. There's a one-time reminder for UPI links customers asked for, a daily owner digest, and a missed call that gets no WhatsApp reply triggers a Kipps voice-bot callback." Owner chat: *report*. |
| 4:25–4:50 | **Digital twin** tab | "Before using a strategy on real people, we test it on 200 digital-twin shoppers. The context-aware agent earns 24% more than broadcasts, with zero opt-outs." |
| 4:50–5:00 | **Overview** KPIs | "Digitise, understand, sell, verify, follow up, protect, all on WhatsApp in the customer's language. That's KhataMind." |

**Recording tips:**
- Record at 1440×900. Hide the browser bookmarks bar.
- Zoom to 110% so the Hindi and Tamil text is readable.
- Keep `python scripts/demo.py` running in a terminal as a backup if the browser hiccups.
