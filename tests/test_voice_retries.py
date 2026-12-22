"""Found on the first real Kipps voice call (22 Dec 2026): a slow first order, a retried request, a doubled bill."""
import threading
import time

from fastapi.testclient import TestClient

R = "+919810000101"
ORDER = "दो पैकेट दूध और एक ब्रेड चाहिए।"


def _draft(km):
    return km.pending_order(R)


def test_same_order_repeated_does_not_double_the_bill(km):
    km.handle_customer_message(R, ORDER, deliver=False)
    km.handle_customer_message(R, "do packet doodh aur ek bread", deliver=False)
    assert _draft(km)["total"] == 101
    km.handle_customer_message(R, "aur 2 maggi", deliver=False)   # a real addition still adds
    assert _draft(km)["total"] == 129


def test_one_more_of_a_single_item_still_adds(km):
    km.handle_customer_message(R, "1 bread", deliver=False)
    km.handle_customer_message(R, "aur 1 bread", deliver=False)
    assert _draft(km)["total"] == 90


def test_tool_retry_gets_the_first_answer(km, monkeypatch):
    from khatamind import main
    monkeypatch.setattr(main, "km", km)
    monkeypatch.setattr(main, "_tool_last", {})
    monkeypatch.setattr(main.settings, "tools_api_token", "")
    calls, real = [], km.handle_customer_message

    def slow(*a, **k):
        calls.append(a)
        time.sleep(0.3)
        return real(*a, **k)
    monkeypatch.setattr(km, "handle_customer_message", slow)
    client, out = TestClient(main.app), []

    def send():
        out.append(client.post("/kipps/tools/chat", json={"phone": R, "message": ORDER}).json())
    ts = [threading.Thread(target=send) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and out[0] == out[1] and "101" in out[0]["voice_text"]


def test_orders_never_wait_for_recommender_training(km, monkeypatch):
    from khatamind.ml import service
    if not km.recs:
        return
    started = threading.Event()

    def slow_model():
        started.set()
        time.sleep(1.5)
    monkeypatch.setattr(km.recs, "model", slow_model)
    km.recs._last, km.recs_wait = None, False
    t = time.time()
    r = km.handle_customer_message(R, ORDER, deliver=False)
    assert "101" in r["voice_text"] and time.time() - t < 1 and started.wait(1)
    assert service.MAX_AGE_S > 0
