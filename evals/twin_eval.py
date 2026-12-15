"""Digital Twin Lab sensitivity report → evals/TWIN.md and evals/twin_results.json.

SIMULATION on synthetic customers. It shows which reminder strategy wins under which assumptions; it is not a
measurement of a real shop. Run: python evals/twin_eval.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from khatamind.twin import Conditions, run_lab  # noqa: E402

SCENARIOS = [
    ("Default assumptions", {}),
    ("Forecast error 1 day (better than measured)", {"forecast_mae": 1.0}),
    ("Forecast error 8 days (much worse)", {"forecast_mae": 8.0}),
    ("Customers barely mind messages (fatigue 0.1)", {"fatigue_sensitivity": 0.1}),
    ("Cheap messages, low fatigue", {"msg_cost": 0.1, "fatigue_sensitivity": 0.3}),
    ("Stock at 70% of demand", {"stock_level": 0.7}),
    ("Reminders barely help (uplift 0.05)", {"uplift": 0.05}),
]


def fmt(d):
    return f"₹{d['mean']:,.0f} [{d['p5']:,.0f} … {d['p95']:,.0f}]"


def main():
    out, lines = [], ["# Digital Twin Lab: which reminder strategy wins, and when", "",
                      "**SIMULATION on synthetic customers.** Each row is the mean over 20 paired runs (same random "
                      "numbers for every strategy) with a 90% interval. Net profit = gross margin − message cost. "
                      "Assumptions are in `khatamind/twin.py` and every one is a slider in the dashboard.", ""]
    for title, kw in SCENARIOS:
        t0 = time.time()
        lab = run_lab(Conditions(**kw))
        out.append({"scenario": title, "overrides": kw, **lab})
        lines += [f"## {title}", "", f"Overrides: `{json.dumps(kw)}` · best: **{lab['best_by_net_profit']}** · "
                  f"{time.time() - t0:.1f}s", "",
                  "| Strategy | Net profit vs none (90% interval) | Messages | Opt-outs | Churned |", "|---|---|---|---|---|"]
        for r in lab["strategies"]:
            lines.append(f"| {r['strategy']} | {fmt(r['net_profit_vs_none'])} | {r['messages']['mean']:,.0f} | "
                         f"{r['opt_outs']['mean']:.1f} | {r['churned']['mean']:.1f} |")
        lines.append("")
    lines += ["## What this says (read with the caveats)", "",
              "* Under the default assumptions, **reminding at each customer's average cycle (history_cycle) beats "
              "KhataMind's forecast-timed reminders**. KhataMind's reminders only come out ahead when the forecast "
              "error is about 1 day; the measured error is 3.2 days (evals/FORECAST.md).",
              "* **The twin found a flaw in our own first reminder rule (khatamind_v1)**: it reminded people about "
              "fast staples like milk after almost every purchase, sent the most messages and caused the most "
              "opt-outs. The live rule was changed (v2: only staples with a refill cycle of at least 5 days, at most "
              "one reminder per 7 days; `REMIND_MIN_CYCLE_DAYS`, `REMIND_GAP_DAYS`). v2 beats v1 in 6 of the 7 scenarios "
              "above (v1 wins only when messages are cheap and customers barely mind them), but v2 is still not the "
              "best under default assumptions. Both are reported.",
              "* When customers barely mind messages, weekly messages win; when reminders barely help, sending "
              "nothing wins; a blanket discount loses heavily at a 15% margin.",
              "* So the app does not hard-code a strategy: the owner picks one in the Twin Lab, and it is applied only "
              "after approval (`strategy_change`). The default stays `khatamind` only until the owner chooses; the "
              "lab recommends `history_cycle` for the default assumptions.",
              "", "Caveats: synthetic customers, assumed effect sizes (uplift, fatigue, opt-out curve), 4 staples per "
              "customer, no seasonality. Message cost is an assumption; set your own."]
    Path(__file__).with_name("TWIN.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(__file__).with_name("twin_results.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
