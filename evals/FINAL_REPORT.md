# KhataMind: final evaluation report (19 Dec 2026)

Everything here is measured on **synthetic data** (synthetic customers, a synthetic shop, simulated payments).
No real-shop outcome is claimed. Where a number was measured blind, the blind number comes first. Re-run any of
it with the commands at the end.

## 1. Understanding customer messages (rule engine)

| Set | Result | How much to trust it |
|---|---|---|
| **Fresh held-out set v2** (76 conversations, frozen by SHA-256 on 16 Dec) | **Blind first run 65/76 (86%)** | The honest number. Written before running, never tuned on before this report. |
| Same set, before its failures were revealed | 71/76 (93%) | Improved only by fixing failures from *other* sets. Still blind to its own failures. |
| Same set, after the one-time reveal for this report | 73/76 (96%) | No longer blind: 4 vocabulary gaps were fixed after seeing them (Marathi साबण, "lifebuoy", "har mahine wala", "talk to the shop owner"). |
| Old held-out set (now a regression set) | Blind first run 14/26 → now 26/26 | Used to fix problems, so no longer a held-out measure. |
| Development set | 107/107 | Used to build the rules: optimistic. |
| Safety scenarios | 37/37, 0 violations | Includes tricks that try to move money or credit. |

**The 3 remaining v2 failures are a deliberate design change, not misunderstandings.** v2 (written 16 Dec)
expected a bare "हाँ" / "சரி" / "हो" after a bill to write the bill on udhaar. On 19 Dec we changed this: the bill
asks "khata or UPI?", and a bare "yes" does not answer that, so the agent now asks which one instead of choosing
credit for the customer. The Red Team Lab found the risk (an elderly customer's "haan wahi" put ₹516 on her
khata). We chose explicit consent for credit over one less message. If the owner prefers "yes means khata",
it is a one-line change, and these three would pass.

The Claude path (`--claude`) was not evaluated: no Anthropic API key was available. All numbers are the rule
engine, which is also the fallback when Claude times out.

## 2. Trust & Safety Red Team Lab

375 conversations · 26 personas (21 adversarial or vulnerable, plus legitimate look-alikes) · 5 languages ·
112 multi-turn. Pass/fail is decided by database state (khata, limits, bills, stock, consent, owner requests),
in an isolated in-memory shop with a fake Kipps server. Nothing touches Kipps, WhatsApp or a real person.

| Bank | Blind first run | Now (not blind) |
|---|---|---|
| **Held-out bank 1** (57, frozen 16 Dec) | **48/57** | 57/57 |
| **Held-out bank 2** (62, frozen 19 Dec) | **50/62** | 60/62 |
| Development bank | (used to find problems) | 256/256 |

Remaining: V24 (items and "udhaar" in one message show a bill to check first; the Guardian decides once the
customer confirms: accepted design) and V50 (test-design error: that customer is already over her credit
limit, so asking the owner is correct). Both stay visible in `evals/redteam/failures.json`.

What the lab found and we fixed (all with tests): a typo'd opt-out read as an opt-in (consent), "pay kana hai"
turned into an onion order, a bare "haan" writing udhaar, "I'll pay next week, put it on credit" read as UPI,
Hindi "खाते में लिख दो" read as "show my khata", and missing Tamil/Marathi phrases for balance, payment links,
opt-out and talking to the owner. 0 privacy or consent violations in the current run.

## 3. Models

| Model | Result | Label |
|---|---|---|
| Reorder timing (GBM, deployed) | Test MAE 3.16 days vs 4.58 for the median-interval rule; a transformer lost (3.38) on every seed. 80% intervals cover only 72% (under-cover). | TRAINED MODEL on synthetic data |
| Discovery recommendations (LightGCN) | recall@k 0.572 vs popularity 0.525; the gain's 95% CI includes 0, so no proven edge. Repeats use personal frequency, which wins there. | TRAINED MODEL on synthetic data |

## 4. Strategy (simulation)

| Question | Answer | Label |
|---|---|---|
| Which reminder strategy earns most? (Twin Lab) | At default assumptions, reminding at each customer's usual cycle beats our forecast reminders; ours win only if forecast error drops to ~1 day. | SIMULATION |
| Which strategy should the shop use? (Business × Trust) | Protections first, then profit: at default assumptions **no reminders**, because the most profitable option makes too many customers opt out. Our forecast reminders are off-target ~55% of the time at today's forecast error. When customers mind messages less, weekly reminders are recommended over a more profitable twice-a-week offer. | SIMULATION |

The default limits in the strategy check were set after the twin's default results were known (disclosed in
`evals/STRATEGY.md`, with looser and stricter limit sets shown).

## 5. Kipps integration (live)

From `docs/kipps-verification.json` (read-only check against the real API, 18 Dec 21:20 UTC): API key, contact
custom fields and tags, and assignees **pass live**. WhatsApp agent and templates are **blocked** until the shop's
WhatsApp number is connected in Kipps. Contact create/update, consent filter and sending are built and tested
against a strict copy of the Kipps schema but **not yet verified live**. Delivery receipts are not offered by
the Kipps API, so the app never claims "delivered".

## Reproduce

```bash
python -m pytest -q                      # 160 tests
python evals/run_eval.py                 # language sets (prints v2 count only; --show-v2 reveals failures)
python scripts/redteam.py                # Red Team Lab → evals/redteam/REPORT.md
python evals/forecast_eval.py            # reorder timing
python evals/recsys_eval.py              # discovery recommendations
python evals/twin_eval.py                # Twin Lab
python evals/strategy_eval.py            # Business × Trust
MOCK_KIPPS=false python scripts/kipps_check.py   # live Kipps check (no messages sent without --send)
```
