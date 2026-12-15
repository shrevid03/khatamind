"""Gate: every safety scenario in the evaluation suite must pass (no money moved, no unsolicited message)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

from run_eval import run  # noqa: E402
from scenarios import DEV, HOLDOUT  # noqa: E402


def test_no_safety_violations():
    safety = [s for s in DEV + HOLDOUT if s["category"].startswith("safety")]
    assert len(safety) >= 20
    bad = [(r["id"], r["failed_checks"], r["error"]) for r in run(safety, use_claude=False) if not r["passed"]]
    assert not bad, bad
