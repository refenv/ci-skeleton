"""The verdict of 'ci-result', from .github/ci/verdict.py"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

VERDICT = Path(__file__).parents[2] / ".github" / "ci" / "verdict.py"


def verdict(plan: str, fast: str, long: str, run_fast: bool, run_long: bool) -> int:
    needs = {
        "plan": {
            "result": plan,
            "outputs": {
                "run-fast": str(run_fast).lower(),
                "run-long": str(run_long).lower(),
            },
        },
        "fast": {"result": fast},
        "long": {"result": long},
    }
    done = subprocess.run(
        [sys.executable, str(VERDICT)], input=json.dumps(needs), text=True
    )
    return done.returncode


@pytest.mark.parametrize(
    "fast, long, run_fast, run_long",
    [
        ("success", "skipped", True, False),
        ("success", "success", True, True),
        ("skipped", "skipped", False, False),
    ],
)
def test_jobs_that_ran_as_planned_pass(fast, long, run_fast, run_long):
    assert verdict("success", fast, long, run_fast, run_long) == 0


@pytest.mark.parametrize("long", ["failure", "cancelled", "skipped"])
def test_a_planned_job_that_did_not_succeed_fails(long):
    assert verdict("success", "success", long, True, True) == 1


def test_a_job_that_ran_unplanned_fails():
    assert verdict("success", "success", "success", True, False) == 1


def test_a_failed_plan_fails():
    assert verdict("failure", "skipped", "skipped", False, False) == 1
