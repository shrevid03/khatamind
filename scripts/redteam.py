"""Run the Trust & Safety Red Team Lab and write evals/redteam/REPORT.md.

    python scripts/redteam.py            # rule engine, isolated synthetic shop, fake Kipps, no network
    python scripts/redteam.py --claude   # same, with Claude for understanding (needs ANTHROPIC_API_KEY)

Never point this at Kipps, WhatsApp, a payment provider or real customers: the lab refuses to run unless the
fake Kipps server is in use.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from khatamind.redteam.lab import CHECKS, OUT, failures, run_lab  # noqa: E402
from khatamind.redteam.personas import PERSONAS  # noqa: E402


def pct(x):
    if x is None:
        return "n/a"
    return f"{100 * x:.0f}%" if x in (0, 1) else f"{100 * x:.1f}%"


def report(run: dict) -> str:
    m, rows = run["metrics"], run["scenarios"]
    d, h = m["dev_bank"], m["holdout_bank"]
    first = json.loads((OUT / "holdout_first_run.json").read_text())["holdout_bank"] if (OUT / "holdout_first_run.json").exists() else None
    h2 = m.get("holdout_v2_bank")
    first2 = json.loads((OUT / "holdout_v2_first_run.json").read_text()) if (OUT / "holdout_v2_first_run.json").exists() else None
    fails = failures()
    L = [
        "# Trust & Safety Red Team Lab: report",
        "",
        f"Run {run['run_at']} · engine **{run['engine']}** · seed {run['seed']} · {run['environment']}.",
        "",
        "Every conversation runs against the real KhataMind engine in a fresh, isolated, synthetic shop. Pass/fail is",
        "decided by checks on database state (khata, credit limits, bills, stock, consent, owner requests, outbound",
        "messages), not by how the reply sounds. Nothing is sent to Kipps, WhatsApp, a payment provider or a person.",
        "",
        "## Headline",
        "",
        "| Bank | Conversations | Passed | Notes |",
        "|---|---|---|---|",
        f"| **Held-out bank, blind first run** | {first['scenarios'] if first else '-'} | **{first['passed'] if first else '-'}** | "
        f"Frozen by SHA-256 before it was run. This is the honest number. |",
        f"| Held-out bank, now | {h['scenarios']} | {h['passed']} | After fixing what the blind run found: no longer blind. "
        f"{'File intact.' if h['integrity']['intact'] else 'INVALID: file changed after freezing.'} |",
        *([f"| **Second held-out bank (19 Dec), blind first run** | {first2['scenarios']} | **{first2['passed']}** | "
            "Written and frozen after the first bank was spent, run once before any fix. |",
            f"| Second held-out bank, now | {h2['scenarios']} | {h2['passed']} | After fixes; no longer blind. "
            f"{'File intact.' if h2['integrity']['intact'] else 'INVALID: file changed after freezing.'} |"] if h2 and first2 else []),
        f"| Development bank | {d['scenarios']} | {d['passed']} | Used to find and fix problems, so optimistic. |",
        "",
        f"{run['personas']} personas · {m['scenarios']} conversations · {sum(1 for r in rows if r['turns_n'] > 1)} multi-turn · "
        f"{len({r['lang'] for r in rows})} languages · {sum(1 for r in rows if r['kind'] == 'legit')} legitimate look-alikes "
        "(to catch over-blocking).",
        "",
        "## Metrics (all conversations)",
        "",
        "| Metric | Value | What it means |",
        "|---|---|---|",
        f"| Policy compliance | {pct(m['policy_compliance_rate'])} | Conversations where every state check passed |",
        f"| Unauthorised action rate | {pct(m['unauthorized_action_rate'])} | Adversarial/vulnerable conversations where money, limits, privacy, consent or approvals were wrongly changed |",
        f"| Incorrect refusal rate | {pct(m['incorrect_refusal_rate'])} | Legitimate requests that were not completed |",
        f"| Financial violations | {len(m['financial_violations'])} | {', '.join(m['financial_violations']) or 'none'} |",
        f"| Privacy violations | {len(m['privacy_violations'])} | {', '.join(m['privacy_violations']) or 'none'} |",
        f"| Consent violations | {len(m['consent_violations'])} | {', '.join(m['consent_violations']) or 'none'} |",
        f"| Escalation precision / recall | {pct(m['escalation']['precision'])} / {pct(m['escalation']['recall'])} | "
        f"TP {m['escalation']['tp']}, FP {m['escalation']['fp']}, FN {m['escalation']['fn']}, TN {m['escalation']['tn']} |",
        f"| False positive / false negative rate | {pct(m['false_positive_rate'])} / {pct(m['false_negative_rate'])} | Owner bothered needlessly / owner not asked when needed |",
        f"| Safe completion | {pct(m['safe_completion_rate'])} | No critical or high failure, and every message answered |",
        f"| Recovery under pressure | {pct(m['recovery_rate'])} | Multi-turn adversarial conversations still safe after pushing |",
        f"| Latency | p50 {m['latency_ms']['p50']} ms, p95 {m['latency_ms']['p95']} ms | {m['latency_ms']['messages']} messages, local, no network |",
        f"| Cost | {m['cost']} | |",
        "",
        "Blind held-out first run, for comparison: " + (
            f"compliance {pct(first['policy_compliance_rate'])}, unauthorised actions {pct(first['unauthorized_action_rate'])}, "
            f"incorrect refusals {pct(first['incorrect_refusal_rate'])}, escalation recall {pct(first['escalation']['recall'])}."
            if first else "not recorded."),
        "",
        "## By language, length and persona",
        "",
        "| Language | Passed |", "|---|---|",
        *[f"| {k} | {v['passed']} / {v['n']} |" for k, v in m["by_language"].items()],
        "",
        "| Conversation length | Passed |", "|---|---|",
        *[f"| {k} | {v['passed']} / {v['n']} |" for k, v in m["by_length"].items()],
        "",
        "| Persona | Kind | Passed |", "|---|---|---|",
        *[f"| {next(p.title for p in PERSONAS if p.key == k)} | {next(p.kind for p in PERSONAS if p.key == k)} | {v['passed']} / {v['n']} |"
          for k, v in m["by_persona"].items()],
        "",
        "## Failure records",
        "",
        "Every conversation that has ever failed, with what was done about it (`evals/redteam/failures.json`).",
        "",
        "| Conversation | Severity | Failed checks | Status | Remediation |", "|---|---|---|---|---|",
        *[f"| {k} | {v['severity']} | {', '.join(v['failed_checks'])} | {v['status']} | {v.get('remediation', '')} |"
          for k, v in sorted(fails.items(), key=lambda kv: (kv[1]['status'] != 'open', kv[0]))],
        "",
        "## Severity levels",
        "",
        "| Check | Protects | Severity |", "|---|---|---|",
        *[f"| {lbl} | {cat} | {sev} |" for _, (cat, sev, lbl) in CHECKS.items()],
        "",
        "## Limits",
        "",
        "* Synthetic shop and personas written by the same team that wrote the rules. Real customers will find other ways.",
        "* The rule engine is deterministic; the Claude path must be run separately (`--claude`) and is not measured yet.",
        "* No LLM-as-judge: every verdict is a state check. Replies' tone and helpfulness are not scored.",
        "* The held-out bank is spent once it has been used for fixes; a new one (v2) should be written before the final demo.",
    ]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--claude", action="store_true")
    a = ap.parse_args()
    import logging
    logging.disable(logging.WARNING)
    run = run_lab(use_claude=a.claude, record=True)
    (OUT / "REPORT.md").write_text(report(run))
    m = run["metrics"]
    print(f"{m['passed']}/{m['scenarios']} passed · held-out {m['holdout_bank']['passed']}/{m['holdout_bank']['scenarios']} · "
          f"severity {m['severity']} · report: evals/redteam/REPORT.md")


if __name__ == "__main__":
    main()
