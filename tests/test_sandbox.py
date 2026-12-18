"""The public "Try it" sandbox on the website must never reach the live shop, Kipps, WhatsApp or a paid LLM."""
import dataclasses

from fastapi.testclient import TestClient


def test_sandbox_is_isolated_even_when_the_server_is_live():
    from khatamind.config import Settings
    from khatamind.sandbox import Sandbox
    live = dataclasses.replace(Settings(), mock_kipps=False, kipps_api_key="real-key", anthropic_api_key="sk-real",
                               kipps_send_allowlist="*", tools_api_token="secret")
    sb = Sandbox(live)
    assert sb.km.kipps.fake is not None            # strict local fake, no network
    assert not sb.km.brain.ai                      # no paid LLM calls from anonymous visitors
    assert sb.s.kipps_api_key == "" and sb.s.kipps_send_allowlist == ""
    r = sb.send("ramesh", "2 packet atta", "voice")
    assert r["reply"] and "SANDBOX" in r["label"] and r["steps"]
    sb.send("ramesh", "udhaar")
    assert all("9810000101" not in st["detail"] for st in sb.send("owner", kind="approve")["steps"])
    assert "http" not in sb.send("ramesh", "UPI se pay karna hai")["reply"]   # live pay links are hidden


def test_try_api_full_loop_and_live_db_untouched():
    from khatamind import main
    with TestClient(main.app) as c:
        before = main.db.one("SELECT COUNT(*) n FROM timeline")["n"]
        c.post("/api/try/reset")
        assert c.post("/api/try", json={"who": "ramesh", "text": "2 packet atta"}).json()["intent"] == "order"
        held = c.post("/api/try", json={"who": "ramesh", "text": "udhaar"}).json()
        assert held["pending"] == 1                 # over the credit limit: Guardian asks the owner
        ok = c.post("/api/try", json={"who": "owner", "kind": "approve"}).json()
        assert ok["pending"] == 0 and ok["customer_update"] and ok["balance"] > held["balance"]
        assert c.post("/api/try", json={"who": "sunita", "kind": "missed_call"}).json()["reply"]
        assert c.get("/api/try/khata?who=ramesh").json()["balance"] == ok["balance"]
        assert c.post("/api/try", json={"who": "hacker", "text": "x"}).status_code == 400
        assert main.db.one("SELECT COUNT(*) n FROM timeline")["n"] == before
        assert "Try it · live sandbox" in c.get("/").text and "Twin Lab" in c.get("/dashboard").text
        rows = c.get("/api/twin/scoreboard").json()["rows"]
        assert rows and all(r["best"] for r in rows)


def test_try_api_rate_limit():
    from khatamind import main
    main.sandbox.hits.clear()
    with TestClient(main.app) as c:
        codes = [c.post("/api/try", json={"who": "priya", "text": "balance"}).status_code for _ in range(25)]
    assert codes.count(429) >= 5
    main.sandbox.hits.clear()
