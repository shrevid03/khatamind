"""Terminal walkthrough of the whole KhataMind story on the mock Kipps client.
Useful for the demo video and as a smoke test:  python scripts/demo.py
"""
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from khatamind.brain import Brain  # noqa: E402
from khatamind.config import Settings  # noqa: E402
from khatamind.db import DB  # noqa: E402
from khatamind.engine import KhataMind  # noqa: E402
from khatamind.kipps import MockKipps  # noqa: E402
from khatamind.seed import seed  # noqa: E402
from khatamind.twin import Conditions, run_lab  # noqa: E402

s = Settings()
s.mock_kipps, s.time_scale = True, 3600
db = DB()
seed(db)
kipps = MockKipps(s)
km = KhataMind(s, db, kipps, Brain(s))
RAMESH, SUNITA, LAKSHMI = "+919810000101", "+919810000102", "+919810000103"


def scene(title):
    print("\n" + "═" * 78 + f"\n  {title}\n" + "═" * 78)


def cust(phone, text, **kw):
    name = (db.customer(phone) or {}).get("name", phone)
    print(f"\n👤 {name}: {text or '<' + kw.get('media_type', '') + '>'}")
    r = km.handle_customer_message(phone, text, **kw)
    print(textwrap.indent(f"🤖 [{r['intent']} via {r['engine']}]\n{r['reply']}", "   "))


def owner(text):
    print(f"\n🧑‍💼 Owner: {text}")
    print(textwrap.indent("🤖 " + km.handle_owner_message(text)["reply"], "   "))


def last_owner_alert():
    for m in reversed(kipps.sent):
        if m["to"] == s.owner_whatsapp:
            print(textwrap.indent("📲 to owner: " + m["text"], "   "))
            return


scene("1. DIGITISE: owner uploads a khata page")
page = ("Ramesh Gupta | 14/12 | atta, doodh | 450 | udhaar\n"
        "Pappu Yadav | 15/12 | biscuit, maggi | 120 | udhaar [0.55]\n"
        "Meena Joshi | 15/12 | - | 300 | jama")
print(km.ingest_khata(page.encode(), "text/plain")["owner_message"])
owner("approve 1")

scene("2. UNDERSTAND + RECONCILE: customers ask in their own language")
cust(RAMESH, "Mera balance kitna hai?")
cust(LAKSHMI, "என் நிலுவை எவ்வளவு?")
cust(RAMESH, "khata dikhao")

scene("3. SELL: order with stock check, bill, recommendation")
cust(RAMESH, "2 doodh, ek atta aur 1 poha")
cust(RAMESH, "aur 2 maggi")
cust(RAMESH, "udhaar mein likh do")
print(f"\n   📇 Kipps contact now: {kipps.find_contact(RAMESH)['custom_fields']}")

scene("4. VERIFY: UPI link + signed payment webhook (screenshots are not proof)")
cust(LAKSHMI, "2 பால், 1 அரிசி")
cust(LAKSHMI, "UPI")
cust(LAKSHMI, "", media_type="image/jpeg")
ref = db.one("SELECT ref FROM payments WHERE phone=?", (LAKSHMI,))["ref"]
body, sig = km.payments.sandbox_webhook_body(ref)
print("\n   💳 gateway webhook:", km.payment_webhook(body, sig))
print("   🔁 replayed webhook:", km.payment_webhook(body, sig))
print("   " + kipps.sent[-1]["text"])

scene("5. PROTECT + ESCALATE: Guardian")
cust(RAMESH, "2 doodh, ek atta, 2 maggi")
cust(RAMESH, "udhaar")
cust(SUNITA, "5 घी")
cust(SUNITA, "उधार में लिख दो")
last_owner_alert()
esc = db.one("SELECT id FROM escalations WHERE kind='order_approval' AND status='open'")["id"]
owner(f"approve {esc}")
cust(SUNITA, "मेरा हिसाब गलत है, 405 वाला सामान मैंने नहीं लिया")
last_owner_alert()

scene("6. FOLLOW-UPS: missed call, reorder nudges, digest (time fast-forwarded)")
km.missed_call("9876500000")
print("   📞 missed call ->", kipps.sent[-1]["text"][:120], "…")
km.bootstrap_schedules()
db.x("UPDATE jobs SET due_at = 0")
for j in km.run_due_jobs():
    print(f"   ⏰ {j['kind']:<22} {j['phone']:<15} → {j['outcome']}")
db.x("UPDATE jobs SET due_at = 0 WHERE kind='reorder_nudge'")
for j in km.run_due_jobs():
    print(f"   ⏰ {j['kind']:<22} {j['phone']:<15} → {j['outcome']}")
cust(RAMESH, "haan")

scene("7. OWNER ASKS THE BUSINESS")
owner("aaj kitna becha?")
owner("sabse zyada udhaar kiska hai?")
owner("report")

scene("8. SIMULATE: Digital Twin Lab, synthetic customers (300 × 90 days × 20 runs)")
lab = run_lab(Conditions())
print("   " + lab["label"])
for r in lab["strategies"]:
    d = r["net_profit_vs_none"]
    print(f"   {r['strategy']:<14} net profit ₹{r['net_profit']['mean']:>9,.0f}  vs none ₹{d['mean']:>7,.0f} "
          f"[{d['p5']:,.0f} … {d['p95']:,.0f}]  messages {r['messages']['mean']:>5,.0f}  opt-outs {r['opt_outs']['mean']:>4.1f}")
print(f"   best under these assumptions: {lab['best_by_net_profit']}")

scene("Evaluation metrics")
for k, v in sorted(db.metrics().items()):
    print(f"   {k:<36} {v:g}")
