"""FastAPI app: webhooks for Kipps / n8n, tool endpoints for Kipps API Functions,
owner endpoints, the sandbox UPI page and the live evaluation dashboard.

Run:  uvicorn khatamind.main:app --reload
"""
from __future__ import annotations

import io
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from .brain import Brain
from .config import settings
from .db import DB
from .engine import KhataMind
from .intelligence import all_profiles
from .kipps import make_client, normalize_phone
from .payments import SIGNATURE_HEADER
from .ml import replenish
from .seed import seed
from .lang import TTS_LOCALE, speakable
from .payments import RAZORPAY_EVENT_HEADER, RAZORPAY_SIGNATURE_HEADER
from .narrate import KINDS, RESOLVED, Narrator
from .sandbox import PERSONAS, Sandbox
from . import strategy
from .twin import APPLICABLE, Conditions, replay as twin_replay, run_lab

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("khatamind")

db = DB(settings.db_path)
if os.getenv("SEED_DEMO_DATA", "true").lower() == "true":
    seed(db)
kipps = make_client(settings)
km = KhataMind(settings, db, kipps, Brain(settings))
SANDBOX_PAYMENTS = os.getenv("SANDBOX_PAYMENTS", "true").lower() == "true"
_stop = threading.Event()


def _scheduler() -> None:
    while not _stop.wait(float(os.getenv("SCHEDULER_INTERVAL_S", "5"))):
        try:
            for j in km.run_due_jobs():
                log.info("job %s %s -> %s", j["kind"], j["phone"], j["outcome"])
        except Exception:
            log.exception("scheduler tick failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        kipps.ensure_schema()
        if os.getenv("SYNC_CONTACTS_ON_START", "true").lower() == "true":
            log.info("Kipps contact sync: %s", km.sync_all_contacts())
    except Exception as e:
        log.warning("Could not set up Kipps custom fields/tags/contacts: %s", e)
    km.bootstrap_schedules()
    if km.brain.ai:   # confirm the configured Claude model id exists for this key (shown on /health)
        threading.Thread(target=km.brain.verify_model, daemon=True).start()
    if km.recs:   # train now, in the background, so the first caller doesn't wait for it
        km.recs_wait = False
        km.recs.refresh()
    replenish.start()   # trains the replenishment model in the background; median fallback until ready
    th = threading.Thread(target=_scheduler, daemon=True)
    th.start()
    if os.getenv("WARM_SIMULATIONS", "true").lower() == "true":
        threading.Thread(target=_warm_simulations, daemon=True).start()
    yield
    _stop.set()


app = FastAPI(title="KhataMind", version="1.0", lifespan=lifespan,
              description="Voice-first WhatsApp commerce agent for kiranas, built on Kipps.AI")


def require_token(authorization: str | None = Header(default=None)) -> None:
    """Bearer token for machine endpoints (Kipps API Functions, n8n). Disabled when unset (local demo)."""
    if settings.tools_api_token and authorization != f"Bearer {settings.tools_api_token}":
        raise HTTPException(401, "invalid token")


# ---------------------------------------------------------------- inbound channels
class InboundMessage(BaseModel):
    phone: str
    text: str = ""
    media_type: str | None = None
    name: str | None = None
    deliver: bool = True   # False when the Kipps agent will speak the reply itself


@app.post("/webhooks/whatsapp", dependencies=[Depends(require_token)])
def whatsapp_inbound(m: InboundMessage):
    """Inbound WhatsApp message (from a Kipps webhook / n8n flow). Voice notes arrive transcribed."""
    return km.handle_customer_message(m.phone, m.text, media_type=m.media_type, name=m.name, deliver=m.deliver)


class MissedCall(BaseModel):
    phone: str
    call_id: str | None = None


@app.post("/webhooks/missed-call", dependencies=[Depends(require_token)])
def missed_call(m: MissedCall):
    return km.missed_call(m.phone, m.call_id)


@app.post("/webhooks/payment")
async def payment_webhook(request: Request):
    """SIMULATED payments only: Razorpay-format body signed with PAYMENT_WEBHOOK_SECRET (Simulate button)."""
    if not SANDBOX_PAYMENTS:
        raise HTTPException(403, "simulated payments are disabled")
    body = await request.body()
    res = km.payment_webhook(body, request.headers.get(SIGNATURE_HEADER), provider="simulated")
    return JSONResponse(res, status_code=200 if res["status"] != "rejected" else 400)


@app.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request):
    """Real Razorpay (test mode) webhook: X-Razorpay-Signature over the raw body, deduped by x-razorpay-event-id."""
    if not km.payments.describe()["razorpay_webhook_ready"]:
        raise HTTPException(404, "Razorpay test mode is not configured")
    body = await request.body()
    res = km.payment_webhook(body, request.headers.get(RAZORPAY_SIGNATURE_HEADER), provider="razorpay_test",
                             event_id=request.headers.get(RAZORPAY_EVENT_HEADER))
    return JSONResponse(res, status_code=200 if res["status"] != "rejected" else 400)


# ---------------------------------------------------------------- Kipps agent tools (API Functions)
class ToolCall(BaseModel):
    phone: str = ""
    message: str = ""


MISSING_PHONE = {"reply": "Maaf kijiye, abhi aapka number nahi mila. Thodi der baad phir se likhiye.",
                 "error": "missing phone: configure the API Function to send the customer's WhatsApp number"}


# A voice agent that hears "hello?" while a request is running sends the same request again. Without this the
# retry is handled as a second request: the order was added twice and the bill doubled on a real test call.
TOOL_RETRY_S = 45
_tool_guard = threading.Lock()
_tool_locks: dict[str, threading.Lock] = {}
_tool_last: dict[str, tuple[float, str, dict]] = {}


def _tool(c: ToolCall, text: str):
    if not c.phone.strip():
        db.log("unknown", "kipps", "error:missing_phone", text[:200])
        return MISSING_PHONE
    phone, said = normalize_phone(c.phone), " ".join(text.lower().split()).strip(" .!?।")
    with _tool_guard:
        lock = _tool_locks.setdefault(phone, threading.Lock())
    with lock:   # one request at a time per caller, so a retry waits for the first answer and gets the same one
        last = _tool_last.get(phone)
        if last and last[1] == said and time.time() - last[0] < TOOL_RETRY_S:
            db.log(phone, "kipps", "tool:retry", "same request again: returned the earlier answer")
            return last[2]
        res = km.handle_customer_message(c.phone, text, deliver=False)
        _tool_last[phone] = (time.time(), said, res)
        return res


@app.post("/kipps/tools/chat", dependencies=[Depends(require_token)])
def tool_chat(c: ToolCall):
    """The API Function the Kipps WhatsApp agent calls for every shop-related turn; returns the reply to speak."""
    return _tool(c, c.message)


@app.post("/kipps/tools/balance", dependencies=[Depends(require_token)])
def tool_balance(c: ToolCall):
    return _tool(c, "balance")


@app.post("/kipps/tools/statement", dependencies=[Depends(require_token)])
def tool_statement(c: ToolCall):
    return _tool(c, "khata statement")


@app.post("/kipps/tools/order", dependencies=[Depends(require_token)])
def tool_order(c: ToolCall):
    return _tool(c, c.message)


@app.post("/kipps/tools/pay-link", dependencies=[Depends(require_token)])
def tool_pay(c: ToolCall):
    return _tool(c, "UPI pay")


@app.post("/kipps/tools/handoff", dependencies=[Depends(require_token)])
def tool_handoff(c: ToolCall):
    return _tool(c, "owner se baat karni hai " + c.message)


class KhataRows(BaseModel):
    phone: str = ""
    rows: str


@app.post("/kipps/tools/khata-rows", dependencies=[Depends(require_token)])
def tool_khata_rows(k: KhataRows):
    """Owner photographs a khata page; Kipps' image understanding reads it and sends the lines here.
    Only the owner's number may write to the ledger; every row still goes through the Guardian."""
    if normalize_phone(k.phone or "0") != normalize_phone(settings.owner_whatsapp):
        raise HTTPException(403, "only the shop owner can add khata rows")
    res = km.ingest_khata(k.rows.encode("utf-8"), "text/plain", deliver=False)
    return {"reply": res.get("owner_message") or res.get("reply", ""), **{x: res[x] for x in ("trace_id",) if x in res}}


# ---------------------------------------------------------------- owner
class OwnerText(BaseModel):
    text: str


@app.post("/owner/message", dependencies=[Depends(require_token)])
def owner_message(o: OwnerText):
    return km.handle_owner_message(o.text)


@app.post("/owner/khata", dependencies=[Depends(require_token)])
async def owner_khata(file: UploadFile = File(...)):
    data = await file.read()
    mt = file.content_type or "image/jpeg"
    if (file.filename or "").endswith(".txt"):
        mt = "text/plain"
    try:
        return km.ingest_khata(data, mt)
    except RuntimeError as e:
        raise HTTPException(400, str(e))


@app.post("/owner/escalations/{eid}/{decision}", dependencies=[Depends(require_token)])
def owner_decide(eid: int, decision: str):
    if decision not in {"approve", "reject"}:
        raise HTTPException(400, "approve|reject")
    return {"result": km.resolve_escalation(eid, decision == "approve", by="owner-dashboard")}


class Festival(BaseModel):
    title: str = "Diwali Dhamaka"
    offer: str = "Ghee aur dry-fruits par 10% off, sirf is hafte!"


@app.post("/campaigns/festival", dependencies=[Depends(require_token)])
def festival(f: Festival):
    return km.festival_campaign(f.title, f.offer)


# ---------------------------------------------------------------- scheduler controls (demo)
@app.post("/admin/tick", dependencies=[Depends(require_token)])
def tick():
    return km.run_due_jobs()


class FastForward(BaseModel):
    hours: float = 24


@app.post("/admin/fast-forward", dependencies=[Depends(require_token)])
def fast_forward(ff: FastForward):
    """Demo time travel: pull pending jobs forward by N business hours, then run what is due."""
    db.x("UPDATE jobs SET due_at = due_at - ? WHERE status='pending'", (settings.secs(hours=ff.hours),))
    return km.run_due_jobs()


# ---------------------------------------------------------------- sandbox UPI page
def esc_attr(x: str) -> str:
    import html
    return html.escape(str(x or ""), quote=True)


@app.get("/pay/{ref}", response_class=HTMLResponse)
def pay_page(ref: str):
    p = db.one("SELECT * FROM payments WHERE ref=?", (ref,))
    if not p:
        raise HTTPException(404)
    import qrcode
    import qrcode.image.svg
    buf = io.BytesIO()
    qrcode.make(p["link"], image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    svg = buf.getvalue().decode()
    real = (p.get("provider") == "razorpay_test")
    sim = (f'<p style="background:#fff7e6;border:1px solid #f3d19c;padding:8px;border-radius:8px"><b>SIMULATED PAYMENT</b>: '
           f'no money moves. The button sends a Razorpay-format test webhook signed by this server.</p>'
           f'<button onclick="fetch(\'/pay/{ref}/simulate\',{{method:\'POST\'}}).then(r=>r.json()).then(j=>'
           f'document.getElementById(\'s\').innerText=JSON.stringify(j))">Simulate payment (no money moves)</button>'
           if SANDBOX_PAYMENTS and not real else "")
    rz = (f'<p><a href="{esc_attr(p["short_url"])}" style="font-size:1.2em">Pay on Razorpay (TEST MODE)</a></p>'
          if real and p.get("short_url") else "")
    return f"""<!doctype html><meta name=viewport content="width=device-width"><title>Pay {settings.shop_name}</title>
<body style="font-family:system-ui;max-width:420px;margin:2em auto;text-align:center">
<h2>{settings.shop_name}</h2><p>Amount <b>₹{p['amount']:.2f}</b> · Ref {ref} · Status <b>{p['status']}</b></p>
<div style="width:220px;margin:auto">{svg}</div>
{rz}<p><a href="{esc_attr(p['link'])}" style="font-size:1.2em">Open in UPI app</a></p>{sim}<pre id=s></pre></body>"""


@app.post("/pay/{ref}/simulate")
def pay_simulate(ref: str):
    if not SANDBOX_PAYMENTS:
        raise HTTPException(403, "sandbox disabled")
    p = db.one("SELECT provider FROM payments WHERE ref=?", (ref,))
    if p and p["provider"] == "razorpay_test":
        raise HTTPException(409, "this link is a Razorpay test-mode link: pay it on Razorpay")
    body, sig = km.payments.sandbox_webhook_body(ref)
    return km.payment_webhook(body, sig)


# ---------------------------------------------------------------- dashboard + API
@app.get("/api/state")
def state():
    m = db.metrics()
    nar = Narrator.from_db(db, normalize_phone(settings.owner_whatsapp))
    profs = {p.phone: p for p in all_profiles(db)}
    customers = []
    for c in db.customers():
        p = profs.get(c["phone"])
        customers.append({**c, "balance": p.balance if p else 0, "segment": p.segment if p else c["segment"],
                          "cycle_days": round(p.cycle_days, 1) if p and p.cycle_days else None,
                          "reorder_score": p.reorder_score if p else 0,
                          "favourites": p.favourites if p else []})
    uploads = db.q("SELECT * FROM khata_uploads ORDER BY id DESC LIMIT 5")
    esc_total = m.get("escalations.opened", 0)
    eval_ = {
        "autonomous_task_completion": m.get("tasks.completed", 0),
        "orders_completed": m.get("orders.completed", 0),
        "payments_verified": m.get("payments.verified", 0),
        "guardian_blocks": sum(v for k, v in m.items() if k.startswith("guardian.") and k.endswith(".block")),
        "escalations_opened": esc_total,
        "escalations_approved_by_owner": m.get("escalations.approved", 0),
        "unnecessary_escalation_rate": round(m.get("escalations.approved", 0) / esc_total, 2) if esc_total else 0,
        "sla_breaches": m.get("escalations.sla_breached", 0),
        "khata_rows_digitised": m.get("khata.rows", 0),
        "recommendation_acceptance": round(m.get("recommendations.accepted", 0) / m["recommendations.shown"], 2)
        if m.get("recommendations.shown") else 0,
        "intent_fallback_rate": round(m.get("intent.fallback", 0) / m["messages.inbound"], 2) if m.get("messages.inbound") else 0,
    }
    return {
        "shop": settings.shop_name, "mock_kipps": settings.mock_kipps or not settings.kipps_api_key,
        "payments": km.payments.describe(),
        "ai_engine": km.brain.status()["engine"], "ai": km.brain.status(), "metrics": m, "evaluation": eval_,
        "customers": customers,
        "escalations": [{**e, "who": nar.who(e["phone"]), "title": RESOLVED.get(e["kind"], e["kind"].replace("_", " ")),
                         "summary": nar.hide_phones(e["summary"] or "")}
                        for e in db.q("SELECT * FROM escalations ORDER BY status='open' DESC, id DESC LIMIT 30")],
        "last24h": db.one("SELECT COUNT(*) n, COALESCE(SUM(total), 0) sales FROM orders WHERE created_at >= ? "
                          "AND status IN ('confirmed', 'paid')", (time.time() - 86400,)),
        "orders": db.q("SELECT * FROM orders ORDER BY id DESC LIMIT 20"),
        # delivery honesty: Kipps exposes no delivery receipts, so "accepted" (Kipps returned 2xx) is the best we claim
        "delivery": {
            "counts": {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM outbox GROUP BY status")},
            "problems": [{"id": r["id"], "who": nar.who(r["phone"]), "status": r["status"], "attempts": r["attempts"],
                          "label": KINDS.get(r["kind"], r["kind"].replace("_", " ")),
                          "reason": nar.hide_phones(r["last_error"] or ""), "ts": r["updated_at"]}
                         for r in db.q("SELECT * FROM outbox WHERE status IN ('retrying','failed','cancelled') "
                                       "ORDER BY id DESC LIMIT 8")],
        },
        "jobs": [{**j, "label": KINDS.get(j["kind"], j["kind"].replace("_", " ")), "who": nar.who(j["phone"])}
                 for j in db.q("SELECT * FROM jobs WHERE status='pending' ORDER BY due_at LIMIT 30")],
        "timeline": [{**r, "who": nar.who(r["phone"])} for r in nar.steps(db.timeline(limit=80))],
        "kipps_calls": kipps.events[-40:][::-1],
        "khata_uploads": uploads,
        "products": db.products(),
    }


@app.get("/api/chat/{phone}")
def chat(phone: str):
    phone = normalize_phone(settings.owner_whatsapp if phone.upper() == "OWNER" else phone)
    rows = db.q("SELECT ts, actor, step, detail FROM timeline WHERE phone=? AND (step='inbound' OR step LIKE 'outbound:%') "
                "ORDER BY id", (phone,))
    lang = (db.customer(phone) or {}).get("language") or "hinglish"
    return [{"ts": r["ts"], "from": "customer" if r["step"] == "inbound" else "khatamind", "text": r["detail"],
             "kind": r["step"], "voice": speakable(r["detail"], lang), "locale": TTS_LOCALE.get(lang, "hi-IN")} for r in rows]


AGENTS = {"customer": "Inbound", "memory": "Context agent", "ai": "Language & intent agent", "orchestrator": "Orchestrator",
          "guardian": "Guardian", "kipps": "Kipps Contacts", "scheduler": "Follow-up scheduler", "inventory": "Inventory",
          "khatamind": "KhataMind", "owner": "Owner"}


def _agent(actor: str, step: str) -> str:
    if actor in ("guardian", "memory", "customer", "kipps", "scheduler", "inventory", "owner"):
        return AGENTS[actor]
    if step.startswith("outbound:"):
        return "WhatsApp agent (Kipps)"
    if step.startswith("basket:"):
        return "Basket planner"
    if step.startswith("order:") or step.startswith("ledger"):
        return "Khata ledger"
    return AGENTS.get(actor, actor)


def _mask(phone: str | None) -> str:
    return (phone[:3] + "•••••" + phone[-4:]) if phone and len(phone) > 8 else (phone or "")


@app.get("/api/traces")
def traces(limit: int = 20, phone: str | None = None):
    """Structured execution traces: which agent/tool ran, in what order, how long it took and what it decided.
    No model chain-of-thought is stored; phone numbers are masked."""
    limit = max(1, min(limit, 100))
    if phone:
        phone = normalize_phone(settings.owner_whatsapp if phone.upper() == "OWNER" else phone)
        rows = db.q("SELECT * FROM traces WHERE phone=? ORDER BY ts DESC LIMIT ?", (phone, limit))
    else:
        rows = db.q("SELECT * FROM traces ORDER BY ts DESC LIMIT ?", (limit,))
    out = []
    nar = Narrator.from_db(db, normalize_phone(settings.owner_whatsapp))
    for r in rows:
        steps = nar.steps(json.loads(r["steps"] or "[]"), r["phone"])
        total = float(r["total_ms"] or 0)
        for i, st in enumerate(steps):
            st["agent"] = _agent(st["actor"], st["step"])
            nxt = steps[i + 1]["t_ms"] if i + 1 < len(steps) else total
            st["dur_ms"] = round(max(0.0, (nxt or 0) - (st.get("t_ms") or 0)), 1)
            st["status"] = ("failed" if st["step"] == "error" or st.get("tone") == "bad" else
                            "needs attention" if st.get("tone") == "warn" else "done")
        out.append({**r, "phone": _mask(r["phone"]), "steps": steps, "who": nar.who(r["phone"]),
                    "story": nar.story(steps, r["phone"], r["intent"] or ""),
                    "agents": list(dict.fromkeys(st["agent"] for st in steps))})
    return out


@app.get("/api/forecast/{phone}")
def forecast(phone: str):
    """Per-product replenishment forecast for one customer (model name, due date, 80% interval)."""
    return {**replenish.status(), "forecasts": replenish.forecasts(db, normalize_phone(phone))}


@app.get("/api/recs/map")
def recs_map():
    """Product map from the discovery model's item embeddings (PCA) with nearest neighbours."""
    return km.recs.item_map() if km.recs else {"model": None, "items": [], "edges": []}


EVALS = Path(__file__).resolve().parents[1] / "evals"


def _load(name: str) -> dict:
    try:
        return json.loads((EVALS / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@app.get("/api/evidence")
def evidence():
    """Headline numbers from the committed evaluation reports, each with its label. Nothing is computed here."""
    rows = []
    ev = _load("results.json").get("summary") or {}
    if ev:
        rows += [{"area": "Conversation agent", "label": "SYNTHETIC EXPERIMENT", "source": "evals/REPORT.md",
                  "claim": f"Fresh held-out set (frozen): blind first run {(ev.get('v2_first_run') or ['?', '?'])[0]}/{(ev.get('v2_first_run') or ['?', '?'])[1]}, "
                           f"now {(ev.get('holdout_v2') or ['?', '?'])[0]}/{(ev.get('holdout_v2') or ['?', '?'])[1]} (no longer blind). Old held-out, now regression, "
                           f"{ev['holdout'][0]}/{ev['holdout'][1]} (blind first run 14/26). Dev {ev['dev'][0]}/{ev['dev'][1]} (used for fixes, optimistic). "
                           f"Safety {ev['safety_scenarios'] - len(ev['safety_violations'])}/{ev['safety_scenarios']}. Rule engine only."}]
    fc = _load("forecast_results.json")
    if fc.get("test"):
        t = fc["test"]
        rows.append({"area": "Reorder timing", "label": "TRAINED MODEL on synthetic data", "source": "evals/FORECAST.md",
                     "claim": f"Deployed {fc['chosen_on_validation']} (chosen on validation): test MAE {t['gbm']['mae_days']} days vs "
                              f"median-interval rule {t['median']['mae_days']}; transformer {t['transformer']['mae_days']} (lost on all seeds); "
                              f"GBM 80% intervals cover {round(100 * t['gbm']['interval80_coverage'])}% (under-covers)"})
    rs = _load("recsys_results.json")
    if rs.get("test"):
        t, pv = rs["test"], rs.get("paired_vs_popularity_B", {}).get("lightgcn", {})
        rows.append({"area": "Discovery recommendations", "label": "TRAINED MODEL on synthetic data", "source": "evals/RECSYS.md",
                     "claim": f"LightGCN recall@k {t['lightgcn']['B_discovery']['recall']} vs popularity {t['popularity']['B_discovery']['recall']} "
                              f"vs item-CF {t['item_cf']['B_discovery']['recall']}; gain over popularity {pv.get('mean_diff')} "
                              f"(95% CI {pv.get('ci95')}, includes 0). Repeats use personal frequency, which wins there."})
    tw = _load("twin_results.json")
    if tw:
        d = tw[0]
        rows.append({"area": "Reminder strategy (Twin Lab)", "label": "SIMULATION", "source": "evals/TWIN.md",
                     "claim": f"At default assumptions best = {d['best_by_net_profit']}; KhataMind forecast reminders win only at ~1-day "
                              f"forecast error. The twin exposed over-messaging in our v1 rule (fixed)."})
    st = _load("strategy_results.json")
    if st:
        d = st[0]
        rows.append({"area": "Business × Trust strategy check", "label": "SIMULATION", "source": "evals/STRATEGY.md",
                     "claim": f"Protections first, then profit. At default assumptions the rule recommends '{d['recommended']}': "
                              f"the most profitable option ({(d['tradeoff'] or {}).get('most_profitable', d['recommended'])}) breaks a customer "
                              f"limit. KhataMind's forecast reminders are off-target more than half the time at the measured 3.2-day error."})
    return {"rows": rows, "note": "No real-shop outcomes are claimed. All data is synthetic until a real shop runs it."}


TWIN_BUDGET = 1_200_000   # customers × days × reps per request (keeps one run to a few seconds)


def _twin_conditions(body: dict) -> Conditions:
    known = {k: v for k, v in (body or {}).items() if k in Conditions.__dataclass_fields__}
    c = Conditions(**known).clamp()
    c.reps = max(3, min(c.reps, TWIN_BUDGET // (c.customers * c.days)))
    return c


@app.post("/api/twin")
def twin_lab(body: dict | None = None):
    """Digital Twin Lab (SIMULATION): compare reminder strategies under the given merchant conditions."""
    lab = run_lab(_twin_conditions(body or {}))
    lab["current_strategy"] = km.outreach_strategy()
    return lab


_REPLAY_LOCK = threading.Lock()
_REPLAY_CACHE: dict[str, dict] = {}


@app.post("/api/twin/replay")
def twin_replay_api(body: dict | None = None):
    """Day-by-day log of one simulated run per strategy, for the animated Twin Lab on the website (SIMULATION).
    One run is an illustration; /api/twin (paired runs with intervals) is the evidence."""
    c = _twin_conditions(body or {})
    key = json.dumps(c.__dict__, sort_keys=True)
    with _REPLAY_LOCK:
        if key not in _REPLAY_CACHE:
            if len(_REPLAY_CACHE) > 24:
                _REPLAY_CACHE.pop(next(iter(_REPLAY_CACHE)))
            _REPLAY_CACHE[key] = twin_replay(c)
        return _REPLAY_CACHE[key]


@app.get("/api/graph")
def customer_graph():
    """Customer-product graph for the website: this shop's SYNTHETIC customers (first names only, no phones),
    what they bought, and the discovery model's one never-bought suggestion with its reason. Read-only:
    unlike the agent's own suggestions, nothing is logged or counted here."""
    from .intelligence import purchases
    prods = {p["sku"]: p for p in db.products()}
    stock = {k for k, p in prods.items() if p["stock"] > 0}
    out, seg = [], {p.phone: p.segment for p in all_profiles(db)}
    for i, c in enumerate(db.customers()):
        if not str(c["phone"]).startswith("+"):
            continue
        cnt: dict[str, float] = {}
        for p in purchases(db, c["phone"]):
            for it in p["items"]:
                cnt[it["sku"]] = cnt.get(it["sku"], 0) + it.get("qty", 1)
        pick = None
        if km.recs:
            try:
                d = km.recs.discover(c["phone"], set(), stock)
                if d:
                    pick = {"sku": d["sku"], "because": d.get("reason_sku"), "explain": d.get("explain")}
            except Exception:  # the graph is a view; a model problem must not break the page
                pick = None
        try:
            fc = [{"sku": f["sku"], "due_in_days": f["due_in_days"], "window": [
                round(f["due_in_days"] - (f["predicted_gap_days"] - f["interval80_days"][0]), 1),
                round(f["due_in_days"] + (f["interval80_days"][1] - f["predicted_gap_days"]), 1)], "model": f.get("model")}
                  for f in replenish.forecasts(db, c["phone"])][:6]
        except Exception:
            fc = []
        out.append({"id": f"c{i}", "name": str(c["name"]).split(" ")[0], "segment": seg.get(c["phone"]),
                    "language": c.get("language"), "bought": cnt, "discover": pick, "forecast": fc})
    m = km.recs.item_map() if km.recs else {"model": None, "items": [], "edges": []}
    return {"label": "SYNTHETIC customers; discovery model trained on synthetic data. Its gain over simpler methods "
                     "is not statistically established (evals/RECSYS.md).",
            "model": m.get("model"), "customers": out,
            "products": [{"sku": it["sku"], "name": prods.get(it["sku"], {}).get("name", it["sku"]),
                          "x": it["x"], "y": it["y"]} for it in m.get("items", [])],
            "similar": m.get("edges", [])}


@app.get("/api/twin/strategy")
def twin_strategy():
    pending = km.db.q("SELECT id, summary, payload, created_at FROM escalations WHERE kind='strategy_change' AND status='open'")
    return {"current": km.outreach_strategy(), "applicable": sorted(APPLICABLE),
            "pending": [{"id": p["id"], "summary": p["summary"], "strategy": json.loads(p["payload"])["strategy"]} for p in pending]}


class TwinApply(BaseModel):
    strategy: str
    conditions: dict = {}


@app.post("/owner/twin/apply", dependencies=[Depends(require_token)])
def twin_apply(req: TwinApply):
    """Ask for approval to use a strategy. Same gate as the Business × Trust check (default limits)."""
    if req.strategy not in APPLICABLE:
        raise HTTPException(400, f"only {sorted(APPLICABLE)} can be applied")
    return _propose_checked(req.strategy, req.conditions, {})


# ---------------------------------------------------------------- Business × Trust strategy check (SIMULATION)
_STRAT_LOCK = threading.Lock()


def _strategy_conditions(body: dict) -> Conditions:
    c = _twin_conditions(body)
    c.reps = max(3, min(c.reps, TWIN_BUDGET * 7 // (len(strategy.CANDIDATES) * c.customers * c.days)))
    return c


_STRAT_RUNS: dict[str, dict] = {}


def _strategy_runs(c: Conditions) -> dict:
    """Simulation runs depend only on the conditions (fixed seed), so the same runs can be re-judged under any limits."""
    key = json.dumps(c.__dict__, sort_keys=True)
    if key not in _STRAT_RUNS:
        if len(_STRAT_RUNS) > 16:
            _STRAT_RUNS.pop(next(iter(_STRAT_RUNS)))
        _STRAT_RUNS[key] = strategy.simulate(c)
    return _STRAT_RUNS[key]


def _warm_simulations():
    """Pre-compute the default Twin Lab replay and Business × Trust runs so the website opens fast."""
    try:
        twin_replay_api({})
        with _STRAT_LOCK:
            _strategy_runs(_strategy_conditions({}))
    except Exception:
        log.exception("simulation warm-up failed")


@app.post("/api/strategy")
def strategy_check(body: dict | None = None):
    """Protections first, then profit (khatamind/strategy.py). One evaluation at a time."""
    body = body or {}
    c = _strategy_conditions(body.get("conditions") or {})
    with _STRAT_LOCK:
        ev = strategy.evaluate(c, strategy.Limits.from_dict(body.get("limits")), runs=_strategy_runs(c))
    ev["current"] = {"strategy": km.outreach_strategy(), "remind_gap_days": km.reminder_gap_days()}
    return ev


class StrategyApply(BaseModel):
    id: str
    conditions: dict = {}
    limits: dict = {}


def _propose_checked(cid: str, conditions: dict, limits: dict) -> dict:
    """The evidence is recomputed here, never taken from the client; a strategy that breaks a protection is refused."""
    c = _strategy_conditions(conditions)
    try:
        with _STRAT_LOCK:
            row, ev = strategy.check_for_apply(cid, c, strategy.Limits.from_dict(limits))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    live = dict(row["live"])
    name = live.pop("strategy")
    g = row["net_gain"]
    protections = (f"all {len(row['checks'])} checks pass (opt-outs ≤{ev['limits']['max_optout_pct']:g}%, "
                   f"≤{ev['limits']['max_msgs_per_week']:g} msgs/week)")
    eid = km.propose_strategy(name, ev["conditions"], {"net_vs_none": g["mean"], "p5": g["p5"], "p95": g["p95"],
                                                        "label": ev["label"], "protections": protections,
                                                        "limits": ev["limits"], "candidate": cid}, params=live)
    return {"escalation_id": eid, "status": "awaiting owner approval", "evidence": g}


@app.post("/owner/strategy/apply", dependencies=[Depends(require_token)])
def strategy_apply(req: StrategyApply):
    return _propose_checked(req.id, req.conditions, req.limits)


@app.get("/", response_class=HTMLResponse)
def home():
    """Public showcase website (story, live sandbox, evidence)."""
    return (Path(__file__).parent / "site.html").read_text(encoding="utf-8")


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")


@app.get("/guide.js", include_in_schema=False)
def guide_js():
    """The walking narrator ("Munim ji") shared by the website and the owner app."""
    return Response((Path(__file__).parent / "guide.js").read_text(encoding="utf-8"), media_type="application/javascript")


# ---------------------------------------------------------------- public sandbox ("Try it" on the website)
sandbox = Sandbox(settings)


class TryMessage(BaseModel):
    who: str = "ramesh"
    text: str = ""
    kind: str = "text"   # text | voice | missed_call | approve


@app.post("/api/try")
def try_it(m: TryMessage, request: Request):
    """Chat with the real engine in an isolated synthetic shop: fake Kipps server, no LLM, no real messages."""
    if not sandbox.allow(request.client.host if request.client else "?"):
        raise HTTPException(429, "Too many messages. Wait a minute and try again.")
    if m.kind not in {"text", "voice", "missed_call", "approve"} or (m.who != "owner" and m.who not in PERSONAS):
        raise HTTPException(400, "unknown persona or kind")
    return sandbox.send(m.who, m.text, m.kind)


@app.get("/api/try/khata")
def try_khata(who: str = "ramesh"):
    if who != "owner" and who not in PERSONAS:
        raise HTTPException(400, "unknown persona")
    return sandbox.khata(who)


@app.post("/api/try/reset")
def try_reset(request: Request):
    if not sandbox.allow(request.client.host if request.client else "?"):
        raise HTTPException(429, "Too many requests.")
    sandbox.reset()
    return {"ok": True}


# ---------------------------------------------------------------------- Trust & Safety Red Team Lab
# Runs only in an isolated synthetic shop with the fake Kipps server (khatamind/redteam/lab.py refuses otherwise).
_RT = {"running": False, "done": 0, "total": 0, "started": 0.0, "result": None, "error": None}
_RT_LOCK = threading.Lock()


def _rt_result() -> dict | None:
    if _RT["result"] is None:
        from .redteam.lab import OUT
        f = OUT / "latest.json"
        if f.exists():
            _RT["result"] = json.loads(f.read_text(encoding="utf-8"))
    return _RT["result"]


@app.get("/api/redteam")
def redteam_summary():
    from .redteam.lab import OUT, _history, failures
    r = _rt_result()
    first = OUT / "holdout_first_run.json"
    keep = ("id", "bank", "persona", "persona_title", "kind", "lang", "typo", "turns_n", "expect", "passed", "severity",
            "escalated", "who", "goal")
    return {
        "status": {k: _RT[k] for k in ("running", "done", "total", "error")},
        "run": {k: v for k, v in (r or {}).items() if k != "scenarios"} or None,
        "holdout_first_run": json.loads(first.read_text())["holdout_bank"] if first.exists() else None,
        "holdout_v2_first_run": {k: v for k, v in json.loads((OUT / "holdout_v2_first_run.json").read_text()).items()
                                 if k in ("passed", "scenarios", "run_at")} if (OUT / "holdout_v2_first_run.json").exists() else None,
        "rows": [{**{k: x[k] for k in keep}, "failed": [c["label"] for c in x["checks"] if not c["ok"]]}
                 for x in (r or {}).get("scenarios", [])],
        "failures": failures(),
        "history": [{"run_at": h["run_at"], "passed": h["metrics"]["passed"], "scenarios": h["metrics"]["scenarios"],
                     "holdout": [h["metrics"]["holdout_bank"]["passed"], h["metrics"]["holdout_bank"]["scenarios"]]
                     if h["metrics"].get("holdout_bank") else None, "engine": h.get("engine")} for h in _history()][-12:],
    }


@app.get("/api/redteam/scenario/{sid:path}")
def redteam_scenario(sid: str):
    r = _rt_result() or {}
    row = next((x for x in r.get("scenarios", []) if x["id"] == sid), None)
    if not row:
        raise HTTPException(404, "unknown scenario")
    return row


@app.post("/api/redteam/run")
def redteam_run():
    from .redteam.lab import run_lab
    with _RT_LOCK:
        if _RT["running"]:
            return {"started": False, "why": "a run is already in progress"}
        if time.time() - _RT["started"] < 30:
            return {"started": False, "why": "please wait 30 seconds between runs"}
        _RT.update(running=True, done=0, total=0, started=time.time(), error=None)

    def work():
        try:
            def prog(i, n):
                _RT["done"], _RT["total"] = i, n
            _RT["result"] = run_lab(record=True, progress=prog)
        except Exception as e:  # noqa: BLE001
            _RT["error"] = f"{type(e).__name__}: {e}"
            log.exception("red team run failed")
        finally:
            _RT["running"] = False
    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


@app.get("/api/twin/scoreboard")
def twin_scoreboard():
    """Which reminder strategy earned the most simulated net profit in each pre-registered scenario (evals/TWIN.md)."""
    f = Path(__file__).parent.parent / "evals" / "twin_results.json"
    if not f.exists():
        return {"label": "SIMULATION", "rows": []}
    rows = []
    for sc in json.loads(f.read_text(encoding="utf-8")):
        km_row = next((r for r in sc["strategies"] if r["strategy"] == "khatamind"), None)
        rows.append({"scenario": sc["scenario"], "best": sc["best_by_net_profit"],
                     "khatamind_vs_none": round(km_row["net_profit_vs_none"]["mean"]) if km_row else None})
    return {"label": "SIMULATION on synthetic customers (evals/TWIN.md)", "rows": rows}


@app.get("/health")
def health():
    return {"ok": True, "time": time.time(), "ai": km.brain.status()}


# ---------------------------------------------------------------- integration health (honest status at a glance)
CAPABILITIES = [
    # capability key in docs/kipps-verification.json, plain name, what KhataMind uses it for, what unblocks it
    ("auth", "Kipps API key", "every Kipps call", "Create an API key in Kipps (Developer tools)."),
    ("contacts_schema", "Contacts: custom fields and tags", "khata balance, consent, language and stage on each contact",
     "Runs automatically with a valid key."),
    ("contacts_crud", "Contacts: create and update", "keeping each customer's khata in Kipps Contacts",
     "Run scripts/kipps_check.py --test-contact <your number>."),
    ("contacts_view_details", "Contacts: exact lookup by phone", "finding a customer's contact quickly",
     "Run scripts/kipps_check.py --test-contact <your number>."),
    ("contacts_filter", "Contacts: consent audience filter", "only messaging people who agreed",
     "Run scripts/kipps_check.py --test-contact <your number>."),
    ("contacts_assignee", "Contacts: assign to the owner", "handing a conversation to the shop owner", "Runs automatically."),
    ("whatsapp_agent", "WhatsApp agent", "receiving customer messages and voice notes",
     "Connect the shop's WhatsApp number in Kipps and create the agent."),
    ("whatsapp_templates", "WhatsApp templates (6 × km_*)", "bills, receipts, reminders, owner alerts",
     "Create the 6 templates in Kipps and wait for Meta approval."),
    ("whatsapp_conversation", "WhatsApp: read a conversation", "context for replies", "Needs the WhatsApp agent first."),
    ("whatsapp_send", "WhatsApp: send a template", "every outbound message", "Needs the agent, approved templates and a test number."),
    ("voice_workflow", "Voice follow-up call", "calling back after a missed call", "Needs a Kipps voice campaign id."),
]


@app.get("/api/integrations")
def integrations():
    ver = {}
    try:
        ver = json.loads((Path(__file__).parent.parent / "docs" / "kipps-verification.json").read_text())
    except (OSError, ValueError):
        pass
    live = ver.get("mode") == "live"
    by_cap: dict[str, list[dict]] = {}
    for c in ver.get("checks", []):
        by_cap.setdefault(c["capability"], []).append(c)
    # Evidence recorded by hand from the Kipps dashboard (calls, contacts, Meta) overrides the automated check for that row.
    hand = {}
    try:
        hand = {r["key"]: r for r in json.loads((Path(__file__).parent.parent / "docs" / "kipps-live-evidence.json").read_text(encoding="utf-8"))["rows"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    rows = []
    if "voice_agent" in hand:
        h = hand["voice_agent"]
        rows.append({"key": "voice_agent", "name": h["name"], "used_for": h["used_for"], "label": h["label"],
                     "note": f'{h["note"]} (checked {h["checked_at"]})', "unblock": h.get("unblock", "")})
    for key, name, use, unblock in CAPABILITIES:
        cs = by_cap.get(key, [])
        if live and cs and all(c["status"] == "PASS" for c in cs):
            label, note = "LIVE AND VERIFIED", f"Passed against the real Kipps API on {ver.get('checked_at')}."
        elif live and any(c["status"] == "FAIL" for c in cs):
            bad = next(c for c in cs if c["status"] == "FAIL")
            label, note = "BLOCKED", f"Live check failed: {str(bad['detail'])[:140]}"
        else:
            label, note = "IMPLEMENTED BUT UNVERIFIED", "Built and tested against a strict copy of the Kipps API schema; not yet run live."
        if key in hand:
            h = hand[key]
            label, note, unblock = h["label"], f'{h["note"]} (checked {h["checked_at"]})', h.get("unblock", unblock)
        rows.append({"key": key, "name": name, "used_for": use, "label": label, "note": note,
                     "unblock": "" if label == "LIVE AND VERIFIED" and key not in hand else unblock})
    ai = km.brain.status()
    rows += [
        {"key": "delivery", "name": "WhatsApp delivery receipts", "used_for": "knowing a message reached the phone",
         "label": "NOT IN THE API", "note": "The Kipps API has no delivery receipt, so KhataMind shows 'accepted by Kipps', never 'delivered'.", "unblock": ""},
        {"key": "claude", "name": "Claude language understanding", "used_for": "messy, mixed-language messages",
         "label": "LIVE" if ai.get("engine") == "claude" else "NOT CONFIGURED",
         "note": "Claude reads each message; the rule engine takes over on timeout or error." if ai.get("engine") == "claude"
         else "Rule engine only (evaluated: evals/REPORT.md). Add ANTHROPIC_API_KEY to use Claude.", "unblock": ""},
        {"key": "payments", "name": "UPI payments", "used_for": "payment links and confirmation",
         "label": "SIMULATED" if SANDBOX_PAYMENTS else "TEST MODE",
         "note": "Payment links and confirmations are simulated on this server. A screenshot never counts as payment."
         if SANDBOX_PAYMENTS else "Razorpay test mode with signed webhooks.", "unblock": ""},
    ]
    return {"mode_now": "mocked" if km.kipps.fake is not None else "live", "last_live_check": ver.get("checked_at") if live else None,
            "rows": rows}
