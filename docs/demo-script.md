# KhataMind: 5-minute demo video script

**One shop, one day.** Everything happens at Sharma Kirana Store, a synthetic shop. Say so on screen: the
"Synthetic demo data" badge stays visible in every shot.

## Before recording

- **Mock or live, say which.** If WhatsApp is connected in Kipps and the templates are approved, record with
  `Kipps: live` in the header and a real phone beside the screen. Otherwise run locally with
  `MOCK_KIPPS=true uvicorn khatamind.main:app` on a fresh database and say "Kipps is mocked in this recording".
  Never call a mock "live". The **Integrations** page shows exactly what is verified.
- **Deployed app:** Render's free plan sleeps. Open `/health` a minute before recording.
- **Warm the models:** open **Models & evidence** once so the forecaster and recommender are trained.
- **Screen:** 1440×900, bookmarks bar hidden, browser zoom 110% so Hindi and Tamil are readable.
- **Backup:** keep `python scripts/demo.py` ready. It replays the same day in the terminal.
- **Customers answer the bill with "udhaar" or "UPI"**, not a bare "haan". A bare yes now gets "khata or UPI?"
  back, on purpose (see 2:50).
- Have a real handwritten khata page ready to photograph.

## Script

| Time | Screen | Do | Say (voice-over) |
|---|---|---|---|
| 0:00–0:20 | `docs/architecture.png` | Hold still. | "A kirana runs on a handwritten khata and WhatsApp. KhataMind turns that khata into a WhatsApp sales agent built on Kipps.AI Contacts and the Kipps WhatsApp agent. Every action that touches money goes through a Guardian, and every credit decision stays with the shop owner." |
| 0:20–0:45 | **Customers** | Upload the khata photo. | "The owner photographs the khata. Clear rows go into the ledger and onto each customer's Kipps contact. A smudged row is held and the owner is asked, instead of guessed." |
| 0:45–1:30 | **WhatsApp** as Ramesh | Type *"Pichle mahine wala saman bhej do, sugar hata dena, 1500 ke andar"*, then *"udhaar"*. | "One sentence in Hinglish: repeat last month, no sugar, under ₹1,500. The basket planner does exactly that, checks stock and swaps what's missing. He chooses udhaar, so the bill waits for the owner." |
| 1:30–1:55 | **Today** → Needs you | Click **Allow** on Ramesh's udhaar. | "The owner sees one card: who, how much, his limit, his history. One tap. The agent never extends credit on its own." |
| 1:55–2:25 | **WhatsApp** as Lakshmi | Type *"2 பால்"*, then *"UPI"*, open the pay page, **Simulate payment**. | "Tamil in, Tamil out. The ledger changes only on a signed payment webhook. This payment is simulated and labelled that way. A screenshot of a payment is never proof." |
| 2:25–2:50 | **Why it did that** | Open Ramesh's conversation, press **Replay**, then **Timing**. | "Every step in plain words, with a 'Why?' under each one, and how long it took. These are decisions and tool calls, not hidden model reasoning, and phone numbers stay hidden." |
| 2:50–3:40 | **Safety Lab** | Point at the two blind scores, then open the elderly customer's "haan wahi" failure. | "We attacked our own agent with synthetic customers: fake payment claims, limit tricks, vulnerable people. Every verdict is checked against the database. On two banks we never looked at while building, it passed 48 of 57 and then 50 of 62 the first time. One failure mattered: an elderly customer said 'haan wahi' and ₹516 went on her khata. So now a plain 'yes' never means credit. The agent asks: khata or UPI?" |
| 3:40–4:35 | **Business × Trust**, then **Twin Lab** | Show the recommendation at default settings. In Twin Lab drag *Message fatigue* down to 0.1, then reopen Business × Trust. | "Should the shop send reorder reminders at all? Protections come first, then the owner's limits, then profit. At default assumptions the honest answer is no reminders: our own forecast reminders are off-target about half the time. When customers mind messages less, it picks one weekly reminder over a more profitable twice-a-week blast. Nothing changes until the owner approves." |
| 4:35–4:50 | **Integrations** | Scroll once. | "What is live on Kipps, what is mocked, and what is blocked, row by row. Kipps has no delivery receipts, so we never say 'delivered'." |
| 4:50–5:00 | **Today** | Hold. | "Read the khata, sell on WhatsApp in the customer's language, check every rupee, and let the owner decide. That's KhataMind." |

## If time runs short

Cut in this order: Integrations (4:35), the khata photo (0:20), the Timing toggle. Never cut the Safety Lab
failure story. It is the strongest proof that the evaluation is honest.

## Numbers you may say

All measured on synthetic data; details in [`evals/FINAL_REPORT.md`](../evals/FINAL_REPORT.md).

- Red Team held-out banks, blind first run: **48/57** and **50/62**.
- Language understanding, fresh held-out set, blind first run: **65/76**.
- Reorder forecaster: test error **3.16 days** vs 4.58 for the simple rule. The transformer lost.
- Business × Trust at default assumptions: **no reminders**.

Do not say market-size figures, real-shop results, "delivered", or a perfect safety score.
