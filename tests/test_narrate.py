"""Plain-language narration: every step a person sees is a sentence, decisions carry a reason, no raw phone numbers."""
import time


def test_every_logged_step_is_narrated_without_phone_numbers(km):
    from khatamind.narrate import Narrator
    R, S, P = "+919810000101", "+919810000102", "+919810000106"
    for ph, t in [(R, "2 packet atta aur 1 doodh"), (R, "udhaar"), (S, "UPI"), (S, "ye galat hai"), (P, "repeat my last order"),
                  (P, "khata"), (P, "remind me"), (R, "owner se baat karni hai")]:
        km.handle_customer_message(ph, t)
    km.missed_call("+919811113333", "c1")
    km.handle_owner_message("report")
    for e in km.db.q("SELECT id FROM escalations WHERE status='open'"):
        km.resolve_escalation(e["id"], True)
    km.run_due_jobs(now=time.time() + 3 * 86400)
    nar = Narrator.from_db(km.db, km.s.owner_whatsapp)
    rows = km.db.q("SELECT * FROM timeline ORDER BY id")
    events = [nar.event(r["actor"], r["step"], r["detail"], r["phone"]) for r in rows]
    for r, e in zip(rows, events):
        assert e["text"] and "{" not in e["text"], (r["step"], e["text"])
        assert "9810000" not in e["text"] + e["why"] and "9811113333" not in e["text"] + e["why"], e
    by_step = {r["step"]: e for r, e in zip(rows, events)}
    held = by_step["order:escalate"]
    assert held["tone"] == "warn" and "limit" in held["why"] and "owner" in held["why"]
    assert by_step["understand:order"]["text"].startswith("Understood: Ramesh wants to place an order: 2 × Aashirvaad Atta")
    assert by_step["context"]["minor"] and not by_step["order:escalate"]["minor"]


def test_trace_api_has_story_and_plain_steps():
    from fastapi.testclient import TestClient
    from khatamind import main
    with TestClient(main.app) as c:
        c.post("/webhooks/whatsapp", json={"phone": "+919810000105", "text": "2 maggi"})
        t = c.get("/api/traces?limit=1").json()[0]
        assert t["story"].startswith("Mohd. wanted to place an order") or "wanted to place an order" in t["story"]
        assert all(st["text"] for st in t["steps"])
        feed = c.get("/api/state").json()["timeline"]
        assert all("text" in r and "icon" in r for r in feed)
