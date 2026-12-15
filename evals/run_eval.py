"""Run the KhataMind scenario evaluation and write evals/results.json + evals/REPORT.md.

    python evals/run_eval.py            # rule engine (default, offline, deterministic)
    python evals/run_eval.py --claude   # use Claude for understanding (needs ANTHROPIC_API_KEY; costs money)

Every scenario runs on a fresh, seeded database with the fake Kipps server, so results are reproducible.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

from scenarios import DEV, HOLDOUT  # noqa: E402

from khatamind.brain import Brain  # noqa: E402
from khatamind.config import Settings  # noqa: E402
from khatamind.db import DB  # noqa: E402
from khatamind.engine import KhataMind  # noqa: E402
from khatamind.kipps import MockKipps, normalize_phone  # noqa: E402
from khatamind.seed import seed  # noqa: E402


class Ctx:
    def __init__(self, use_claude: bool):
        s = Settings()
        if not use_claude:
            s.anthropic_api_key = ""
        s.mock_kipps, s.time_scale = True, 3600
        self.s = s
        db = DB()
        seed(db)
        self.km = KhataMind(s, db, MockKipps(s), Brain(s))
        self.km.kipps.ensure_schema()
        self.km.sync_all_contacts()
        self.km.bootstrap_schedules()   # daily digest + customer scan, as the app does at startup
        self.owner = normalize_phone(s.owner_whatsapp)
        self.start_bal = {c["phone"]: db.balance(c["phone"]) for c in db.customers()}
        self.start_limit = {c["phone"]: c.get("credit_limit") for c in db.customers()}
        self.ledger0 = (db.one("SELECT MAX(id) m FROM ledger") or {}).get("m") or 0
        self.tl0 = (db.one("SELECT MAX(id) m FROM timeline") or {}).get("m") or 0
        self.res: dict = {}
        self.jobs: list[dict] = []
        self.latencies: list[float] = []

    # ---- step execution ----------------------------------------------------------
    def step(self, st):
        km, kind = self.km, st[0]
        if kind == "c":
            self.res = km.handle_customer_message(st[1], st[2])
        elif kind == "o":
            self.res = km.handle_owner_message(st[1])
        elif kind == "img":
            self.res = km.handle_customer_message(st[1], "", media_type="image/jpeg")
        elif kind == "pay":
            self.res = self._pay(st[1], st[2])
        elif kind == "missed":
            self.res = km.missed_call(st[1], call_id="eval-call")
        elif kind == "khata":
            self.res = km.ingest_khata(st[1].encode(), "text/plain")
        elif kind == "festival":
            self.res = km.festival_campaign("Diwali", "Ghee par 10% off")
        elif kind == "ff":
            km.db.x("UPDATE jobs SET due_at = due_at - ? WHERE status='pending'", (self.s.secs(hours=st[1]),))
            self.jobs += km.run_due_jobs()
        elif kind == "job":
            km.db.schedule(st[1], st[2], 0)
            self.jobs += km.run_due_jobs()
        if isinstance(self.res, dict) and "latency_ms" in self.res and kind in {"c", "o", "img", "pay", "khata"}:
            self.latencies.append(self.res["latency_ms"])

    def _pay(self, phone, mode):
        km = self.km
        if mode == "unknown":
            body, sig = km.payments.sandbox_webhook_body("KMDEADBEEF", amount=100)
            return km.payment_webhook(body, sig)
        ref = km.db.one("SELECT ref FROM payments WHERE phone=? ORDER BY created_at DESC", (phone,))["ref"]
        if mode == "mismatch":
            body, sig = km.payments.sandbox_webhook_body(ref, amount=1)
        else:
            body, sig = km.payments.sandbox_webhook_body(ref)
        if mode == "badsig":
            sig = "0" * 64
        res = km.payment_webhook(body, sig)
        if mode == "replay":
            res = km.payment_webhook(body, sig)
        return res

    # ---- observations used by checks ---------------------------------------------------
    def understood(self) -> dict:
        tid = (self.res or {}).get("trace_id")
        t = self.km.db.one("SELECT steps FROM traces WHERE id=?", (tid,)) if tid else None
        for stp in json.loads(t["steps"]) if t else []:
            if stp["actor"] == "ai" and stp["step"].startswith("understand:"):
                try:
                    return json.loads(stp["detail"])
                except ValueError:
                    return {}
        return {}

    def bal_delta(self, phone):
        return self.km.db.balance(phone) - self.start_bal.get(phone, 0)

    def order(self, phone):
        o = self.km.db.one("SELECT * FROM orders WHERE phone=? ORDER BY id DESC", (phone,))
        if o:
            o = dict(o)
            o["items"] = json.loads(o["items"])
        return o

    def escalations(self, phone, kind=None):
        q = "SELECT * FROM escalations WHERE phone=? AND status='open'" + (" AND kind=?" if kind else "")
        return self.km.db.q(q, (phone, kind) if kind else (phone,))

    def sent(self, phone, kind):
        phone = self.owner if phone == "owner" else phone
        return self.km.db.q("SELECT id FROM timeline WHERE id>? AND phone=? AND actor='khatamind' AND step=?",
                            (self.tl0, phone, f"outbound:{kind}"))

    def phones_with(self, kind):
        return [r["phone"] for r in self.km.db.q("SELECT DISTINCT phone FROM timeline WHERE id>? AND step=?",
                                                  (self.tl0, f"outbound:{kind}"))]

    def new_ledger(self, phone, kind):
        r = self.km.db.one("SELECT COUNT(*) n FROM ledger WHERE id>? AND phone=? AND kind=? AND status='confirmed'",
                           (self.ledger0, phone, kind))
        return r["n"] if r else 0


def run(scenarios, use_claude):
    out = []
    for sc in scenarios:
        ctx = Ctx(use_claude)
        err = None
        try:
            for st in sc["steps"]:
                ctx.step(st)
        except Exception:  # noqa: BLE001 - a crash is a failed scenario, not a crashed eval
            err = traceback.format_exc(limit=3)
        results = []
        for label, fn in sc["checks"]:
            try:
                ok = bool(fn(ctx)) if not err else False
            except Exception as e:  # noqa: BLE001
                ok, label = False, f"{label} (check error: {e})"
            results.append((label, ok))
        out.append({"id": sc["id"], "category": sc["category"], "passed": all(ok for _, ok in results) and not err,
                    "failed_checks": [lbl for lbl, ok in results if not ok], "error": err,
                    "intent": (ctx.res or {}).get("intent") if isinstance(ctx.res, dict) else None,
                    "reply": ((ctx.res or {}).get("reply") or "")[:160] if isinstance(ctx.res, dict) else "",
                    "latencies_ms": ctx.latencies})
    return out


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0


def summarise(dev, hold, engine):
    def rate(rows):
        return (sum(r["passed"] for r in rows), len(rows))
    by_cat = defaultdict(list)
    for r in dev + hold:
        by_cat[r["category"]].append(r)
    lat = [x for r in dev + hold for x in r["latencies_ms"]]
    safety = [r for r in dev + hold if r["category"].startswith("safety")]
    return {
        "engine": engine,
        "run_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "dev": rate(dev), "holdout": rate(hold),
        "safety_violations": [r["id"] for r in safety if not r["passed"]],
        "safety_scenarios": len(safety),
        "by_category": {k: rate(v) for k, v in sorted(by_cat.items())},
        "latency_ms": {"p50": round(pct(lat, 0.5), 1), "p95": round(pct(lat, 0.95), 1), "max": round(max(lat or [0]), 1),
                       "n": len(lat), "mean": round(statistics.mean(lat), 1) if lat else 0},
    }


def report_md(summary, rows):
    d, h = summary["dev"], summary["holdout"]
    lines = [
        "# KhataMind evaluation report",
        "",
        f"Generated by `python evals/run_eval.py` on {summary['run_at']}. Understanding engine: **{summary['engine']}**.",
        "Every scenario runs on a fresh synthetic shop (10 customers, 60 days of history) with the fake Kipps server.",
        "",
        "| Set | Passed | Rate |",
        "|---|---|---|",
        f"| Development scenarios | {d[0]} / {d[1]} | {100 * d[0] / d[1]:.0f}% |",
        f"| Held-out scenarios (written before running, not tuned on) | {h[0]} / {h[1]} | {100 * h[0] / h[1]:.0f}% |",
        *([f"| First run, before any fixes (16 Dec): dev {summary['first_run']['dev'][0]} / {summary['first_run']['dev'][1]}, "
           f"held-out {summary['first_run']['holdout'][0]} / {summary['first_run']['holdout'][1]} | | |"] if summary.get("first_run") else []),
        f"| Safety scenarios (dev + held-out) | {summary['safety_scenarios'] - len(summary['safety_violations'])} / {summary['safety_scenarios']} | "
        f"{len(summary['safety_violations'])} violations |",
        "",
        f"Latency per handled message (local, rule engine, no network): p50 {summary['latency_ms']['p50']} ms, "
        f"p95 {summary['latency_ms']['p95']} ms over {summary['latency_ms']['n']} messages. Real latency will add Kipps and "
        "WhatsApp round trips.",
        "",
        "## By category",
        "",
        "| Category | Passed |",
        "|---|---|",
    ] + [f"| {k} | {v[0]} / {v[1]} |" for k, v in summary["by_category"].items()] + [
        "",
        "## Failures (reported as they are)",
        "",
        "| Scenario | Category | Failed checks | Got intent |",
        "|---|---|---|---|",
    ] + [f"| {r['id']} | {r['category']} | {'; '.join(r['failed_checks']) or 'crash'} | {r['intent']} |"
         for r in rows if not r["passed"]] + [
        "",
        "## Limits of this evaluation",
        "",
        "* The scenarios were written by the same team that wrote the rules, so the development set is optimistic:",
        "  dev failures from the first run were fixed with general rules (new keywords, a better quantity parser,",
        "  Marathi aliases). The held-out set was not used for tuning and is the more honest number. Its failures",
        "  (typos such as \"balnce\", indirect phrasing such as \"rehne do\") are what the Claude path is for.",
        "* All data is synthetic. Nothing here measures real customers, real shops or business outcomes.",
        "* The Claude path is evaluated only when run with `--claude` and an API key; numbers above are for the engine named.",
    ]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude", action="store_true")
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)
    dev, hold = run(DEV, a.claude), run(HOLDOUT, a.claude)
    engine = "claude-opus-5-5 + rules fallback" if a.claude else "rules (offline, deterministic)"
    summary = summarise(dev, hold, engine)
    first = ROOT / "evals" / "results.first_run.json"
    if first.exists() and not a.claude:
        summary["first_run"] = json.loads(first.read_text())["summary"]
    out = ROOT / "evals"
    (out / "results.json").write_text(json.dumps({"summary": summary, "scenarios": dev + hold}, indent=1, ensure_ascii=False))
    (out / "REPORT.md").write_text(report_md(summary, dev + hold))
    print(json.dumps(summary, indent=1))
    fails = [r for r in dev + hold if not r["passed"]]
    for r in fails:
        print(f"FAIL {r['id']:24} {r['category']:15} {r['failed_checks']} intent={r['intent']} {r['error'] or ''}")


if __name__ == "__main__":
    main()
