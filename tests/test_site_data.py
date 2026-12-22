"""Data behind the website's Twin Lab animation and customer graph."""
from fastapi.testclient import TestClient

from khatamind import twin
from khatamind.twin import Conditions


def _small():
    return Conditions(customers=60, days=30, reps=4, seed=3).clamp()


def test_recording_does_not_change_the_simulation():
    c = _small()
    for s in ("none", "khatamind", "history_cycle", "broadcast"):
        a = twin._run_once(s, c, 11)
        b = twin._run_once(s, c, 11, record=True)
        for k in ("net_profit", "messages", "opt_outs", "churned"):
            assert a[k] == b[k], (s, k)


def test_replay_matches_the_paired_lab_results():
    c = _small()
    lab = twin.run_lab(Conditions(**c.__dict__))
    rep = twin.replay(Conditions(**c.__dict__))
    by = {r["strategy"]: r for r in lab["strategies"]}
    for s, v in rep["strategies"].items():
        race = v["race"]
        assert len(race["mean"]) == c.days and all(lo <= m <= hi for lo, m, hi in zip(race["p5"], race["mean"], race["p95"]))
        assert abs(race["mean"][-1] - v["final"]["vs_none"]) < 1
        assert abs(by[s]["net_profit_vs_none"]["mean"] - v["final"]["vs_none"]) < 1
    assert rep["strategies"]["none"]["final"]["vs_none"] == 0
    assert "SIMULATION" in rep["label"]


def test_site_endpoints_and_no_phone_numbers_in_graph():
    from khatamind import main
    with TestClient(main.app) as c:
        g = c.get("/api/graph")
        assert g.status_code == 200
        d = g.json()
        assert d["customers"] and d["products"] and "SYNTHETIC" in d["label"]
        assert "+91" not in g.text and "phone" not in g.text
        for cu in d["customers"]:
            assert " " not in cu["name"]          # first names only
            for f in cu["forecast"]:
                assert f["window"][0] <= f["due_in_days"] <= f["window"][1] + 1e-6
        r = c.post("/api/twin/replay", json={"customers": 40, "days": 20, "reps": 3})
        assert r.status_code == 200 and set(r.json()["strategies"]) >= {"none", "khatamind", "history_cycle"}
        s1 = c.post("/api/strategy", json={"conditions": {"customers": 40, "days": 20}, "limits": {}}).json()
        s2 = c.post("/api/strategy", json={"conditions": {"customers": 40, "days": 20}, "limits": {"max_optout_pct": 10}}).json()
        assert [r["net_gain"] for r in s1["rows"]] == [r["net_gain"] for r in s2["rows"]]   # cached runs, re-judged
        assert "Try it · live sandbox" in c.get("/").text


def test_guide_script_served_and_wired_into_both_pages():
    from khatamind import main
    with TestClient(main.app) as client:
        r = client.get("/guide.js")
        assert r.status_code == 200 and "javascript" in r.headers["content-type"]
        assert "KMGuide" in r.text
        for page in ("/", "/dashboard"):
            html = client.get(page).text
            assert '<script src="/guide.js"></script>' in html and "KMGuide.init(" in html


def test_integrations_show_hand_recorded_kipps_evidence():
    from khatamind import main
    with TestClient(main.app) as client:
        rows = {r["key"]: r for r in client.get("/api/integrations").json()["rows"]}
    assert rows["voice_agent"]["label"] == "LIVE AND VERIFIED"
    assert "unnamed contact" in rows["voice_agent"]["unblock"]          # the open gap stays visible
    assert rows["whatsapp_agent"]["label"] == "BLOCKED" and "Meta" in rows["whatsapp_agent"]["note"]
    assert rows["whatsapp_templates"]["label"] == "BLOCKED"
