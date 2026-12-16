"""Business × Trust strategy check across scenarios and limits → evals/STRATEGY.md, evals/strategy_results.json.

SIMULATION on synthetic customers (khatamind/twin.py). It shows which outreach strategy the protections-first rule
recommends under which assumptions, and what profit it gives up to do so. Run: python evals/strategy_eval.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals.twin_eval import SCENARIOS  # noqa: E402
from khatamind.strategy import BY_ID, Limits, evaluate, simulate  # noqa: E402
from khatamind.twin import Conditions  # noqa: E402

LIMIT_SETS = [
    ("Default limits", {}),
    ("Looser (3 a week, 8% opt-outs, 8 pp lost, 65% off-target)",
     {"max_msgs_per_week": 3, "max_optout_pct": 8, "max_extra_lost_pp": 8, "max_irrelevant_pct": 65}),
    ("Stricter (1 a week, 3% opt-outs, 3 pp lost, 35% off-target)",
     {"max_msgs_per_week": 1, "max_optout_pct": 3, "max_extra_lost_pp": 3, "max_irrelevant_pct": 35}),
]


def pct(x):
    return "—" if x is None else f"{x:.0%}"


def inr(x):
    return f"{'−' if x < 0 else ''}₹{abs(x):,.0f}"


def main():
    out = []
    md = ["# Business × Trust: which strategy the protections-first rule picks, and what it costs", "",
          "**SIMULATION on synthetic customers.** Rule (khatamind/strategy.py): drop strategies that break a customer "
          "protection (checked on the bad end of 20 paired runs, not the average), keep the ones the live app can run, "
          "then recommend the most profitable one that beats sending nothing in ≥95% of runs; otherwise recommend no "
          "reminders. The owner approves before anything changes.", "",
          "Default limits were written down on 16 Dec 2026 *after* the twin's default results were known: a judgment "
          "call, not a pre-registration. That is why the looser and stricter sets are shown too.", "",
          "| Scenario | Limits | Recommended | Most profitable overall | Profit given up | People kept per 100 |",
          "|---|---|---|---|---|---|"]
    for title, kw in SCENARIOS:
        c = Conditions(**kw).clamp()
        runs = simulate(c)
        for lt, lkw in LIMIT_SETS:
            ev = evaluate(c, Limits.from_dict(lkw), runs=runs)
            rec = next(r for r in ev["rows"] if r["id"] == ev["recommended"])
            to = ev["tradeoff"]
            most = BY_ID[to["most_profitable"]]["name"] if to else rec["name"]
            md.append(f"| {title} | {lt.split(' (')[0]} | **{rec['name']}** ({inr(rec['net_gain']['mean'])}) | {most} | "
                      f"{inr(to['profit_given_up']) if to else '—'} | {to['people_protected_per_100'] if to else '—'} |")
            out.append({"scenario": title, "overrides": kw, "limits_name": lt, **{k: ev[k] for k in ("limits", "recommended", "steps", "tradeoff")},
                        "rows": [{k: r[k] for k in ("id", "feasible", "blocked_by", "net_gain", "win_share", "people_lost_per_100",
                                                    "irrelevant_pct", "pareto", "pareto_within_limits")} for r in ev["rows"]]})
        print(title, "done", flush=True)
    d = next(x for x in out if x["scenario"] == SCENARIOS[0][0] and x["limits_name"] == LIMIT_SETS[0][0])
    md += ["", "## Default assumptions, default limits: every strategy", "",
           "| Strategy | Net profit vs nothing (90%) | Beats nothing | Lost per 100 reachable | Off-target msgs | Passes? |", "|---|---|---|---|---|---|"]
    for r in d["rows"]:
        g = r["net_gain"]
        md.append(f"| {BY_ID[r['id']]['name']} | {inr(g['mean'])} [{inr(g['p5'])} … {inr(g['p95'])}] | "
                  f"{pct(r['win_share'])} | "
                  f"{r['people_lost_per_100']['mean']:.1f} | {r['irrelevant_pct']['mean']:.0f}% | "
                  f"{'yes' if r['feasible'] else 'no: ' + '; '.join(r['blocked_by'])} |")
    md += ["", "## What this says (read before quoting any number)", "",
           "* Results are under assumed effect sizes (uplift, fatigue, opt-out curve). They rank strategies; they do not "
           "forecast a real shop.",
           "* KhataMind's forecast reminders are often off-target: with the measured 3.2-day forecast error, more than half "
           "of them arrive when nothing they name is due (see the off-target column). Better timing, not more messages, "
           "is the lever; the 1-day-error scenario shows what changes if forecasts improve.",
           "* When the rule recommends *no reminders*, that is a real outcome, not a failure of the tool: under those "
           "assumptions nothing beat silence reliably without breaking a protection.", ""]
    Path(__file__).with_name("STRATEGY.md").write_text("\n".join(md))
    Path(__file__).with_name("strategy_results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
