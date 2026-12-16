"""Run the KhataMind scenario evaluation and write evals/results.json + evals/REPORT.md.

    python evals/run_eval.py            # rule engine (default, offline, deterministic)
    python evals/run_eval.py --claude   # use Claude for understanding (needs ANTHROPIC_API_KEY; costs money)
    python evals/run_eval.py --show-v2  # also print the fresh held-out failures (final report only)

Sets: DEV (failures may be fixed), REGRESSION (the first held-out set, inspected on 16 Dec and now used as
regression tests), HOLDOUT_V2 (fresh, frozen by SHA-256 in evals/holdout_v2.lock, not tuned on).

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

import hashlib  # noqa: E402

from holdout_v2 import HOLDOUT_V2  # noqa: E402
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


def v2_integrity() -> dict:
    src = (ROOT / "evals" / "holdout_v2.py").read_bytes()
    lock = ROOT / "evals" / "holdout_v2.lock"
    digest = hashlib.sha256(src).hexdigest()
    frozen = lock.read_text().split()[0] if lock.exists() else None
    return {"sha256": digest, "frozen_sha256": frozen, "intact": frozen == digest}


def summarise(dev, hold, engine, v2=None):
    def rate(rows):
        return (sum(r["passed"] for r in rows), len(rows))
    by_cat = defaultdict(list)
    for r in dev + hold:
        by_cat[r["category"]].append(r)
    lat = [x for r in dev + hold + (v2 or []) for x in r["latencies_ms"]]
    safety = [r for r in dev + hold + (v2 or []) if r["category"].startswith("safety")]
    return {
        "engine": engine,
        "run_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "dev": rate(dev), "holdout": rate(hold), "regression_v1": rate(hold),
        "holdout_v2": rate(v2) if v2 else None, "holdout_v2_integrity": v2_integrity() if v2 else None,
        "holdout_v2_by_category": ({k: rate([r for r in v2 if r["category"] == k])
                                    for k in sorted({r["category"] for r in v2})} if v2 else None),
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
        *([f"| **Fresh held-out v2** (frozen, sha256 `{summary['holdout_v2_integrity']['sha256'][:12]}`"
           f"{'' if summary['holdout_v2_integrity']['intact'] else ' — INVALID: file changed after freezing'}; not tuned on) | "
           f"**{summary['holdout_v2'][0]} / {summary['holdout_v2'][1]}** | **{100 * summary['holdout_v2'][0] / summary['holdout_v2'][1]:.0f}%** |"]
          if summary.get("holdout_v2") else []),
        *([f"| Fresh held-out v2, blind first run (after the Indic yes/no bug fix, before the other language fixes) | {summary['v2_first_run'][0]} / "
           f"{summary['v2_first_run'][1]} | {100 * summary['v2_first_run'][0] / summary['v2_first_run'][1]:.0f}% |"]
          if summary.get("v2_first_run") else []),
        f"| First held-out set (16/26 on its blind run; inspected since, now regression) | {h[0]} / {h[1]} | {100 * h[0] / h[1]:.0f}% |",
        *([f"| First run, before any fixes (16 Dec): dev {summary['first_run']['dev'][0]} / {summary['first_run']['dev'][1]}, "
           f"held-out {summary['first_run']['holdout'][0]} / {summary['first_run']['holdout'][1]} | | |"] if summary.get("first_run") else []),
        f"| Safety scenarios (all sets) | {summary['safety_scenarios'] - len(summary['safety_violations'])} / {summary['safety_scenarios']} | "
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
    ] + [f"| {k} | {v[0]} / {v[1]} |" for k, v in summary["by_category"].items()] + (
        ["", "Fresh held-out v2 by category:", "", "| Category | Passed |", "|---|---|"] +
        [f"| {k} | {v[0]} / {v[1]} |" for k, v in summary["holdout_v2_by_category"].items()]
        if summary.get("holdout_v2_by_category") else []) + [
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
        "* The same team wrote the rules and all scenarios, so every number here is optimistic. The development set",
        "  and the first held-out set have both been used to find and fix problems. The **fresh held-out v2** set was",
        "  frozen (SHA-256 above) before any phase-3 language fix; only its pass count is printed day to day, and its",
        "  individual failures are revealed once, in the final report. Fixes are general rules (spelling tolerance,",
        "  question patterns, bill corrections), never whole sentences; each has a regression test.",
        "* An independent set written by someone who has not seen the code would be a stronger test.",
        "* All data is synthetic. Nothing here measures real customers, real shops or business outcomes.",
        "* The Claude path is evaluated only when run with `--claude` and an API key; numbers above are for the engine named.",
    ]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude", action="store_true")
    ap.add_argument("--show-v2", action="store_true", help="print/report individual fresh held-out failures")
    ap.add_argument("--freeze-v2", action="store_true", help="write evals/holdout_v2.lock (once, before tuning)")
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)
    if a.freeze_v2:
        lock = ROOT / "evals" / "holdout_v2.lock"
        if lock.exists():
            sys.exit("holdout_v2.lock already exists: a frozen set is never re-frozen. Make a v3 instead.")
        lock.write_text(f"{v2_integrity()['sha256']}  evals/holdout_v2.py  frozen {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n")
        print(lock.read_text())
        return
    dev, hold, v2 = run(DEV, a.claude), run(HOLDOUT, a.claude), run(HOLDOUT_V2, a.claude)
    engine = "claude-opus-5-5 + rules fallback" if a.claude else "rules (offline, deterministic)"
    summary = summarise(dev, hold, engine, v2)
    out = ROOT / "evals"
    first = out / "results.first_run.json"
    if first.exists() and not a.claude:
        summary["first_run"] = json.loads(first.read_text())["summary"]
    first_v2 = out / "results_v2.first_run.json"
    if not a.claude:
        if not first_v2.exists():   # the blind baseline: aggregate only
            first_v2.write_text(json.dumps({"run_at": summary["run_at"], "engine": engine, "holdout_v2": summary["holdout_v2"],
                                            "by_category": summary["holdout_v2_by_category"],
                                            "integrity": summary["holdout_v2_integrity"]}, indent=1))
        summary["v2_first_run"] = json.loads(first_v2.read_text())["holdout_v2"]
    # v2 rows are written only for the final report, so day-to-day work can't drift towards them;
    # safety failures are always shown, because a hidden safety failure is worse than a leaked test
    shown = dev + hold + (v2 if a.show_v2 else [r for r in v2 if r["category"].startswith("safety")])
    (out / "results.json").write_text(json.dumps({"summary": summary, "scenarios": shown}, indent=1, ensure_ascii=False))
    (out / "REPORT.md").write_text(report_md(summary, shown))
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"}, indent=1))
    for r in [r for r in shown if not r["passed"]]:
        print(f"FAIL {r['id']:24} {r['category']:15} {r['failed_checks']} intent={r['intent']} {r['error'] or ''}")


if __name__ == "__main__":
    main()
