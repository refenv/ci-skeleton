"""The groups of jobs that .github/ci/plan.py selects"""

import importlib.util
from pathlib import Path

import pytest

PLAN = Path(__file__).parents[2] / ".github" / "ci" / "plan.py"
spec = importlib.util.spec_from_file_location("plan", PLAN)
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)


@pytest.mark.parametrize(
    "event, release, labels, groups",
    [
        ("pull_request", False, set(), {"fast"}),
        ("pull_request", False, {"gate:long"}, {"fast"}),
        ("pull_request", False, {"gate:long", "gate:now"}, {"fast", "long"}),
        ("pull_request", False, {"gate:now"}, {"fast"}),
        ("pull_request", True, set(), {"fast", "long"}),
        ("merge_group", False, set(), {"fast"}),
        ("merge_group", False, {"gate:long"}, {"fast", "long"}),
        ("merge_group", True, set(), {"fast", "long"}),
        ("workflow_dispatch", False, set(), {"fast", "long"}),
    ],
)
def test_the_groups_a_run_selects(event, release, labels, groups):
    assert plan.selected(event, release, labels) == groups


@pytest.mark.parametrize(
    "head_ref, pr",
    [
        ("refs/heads/gh-readonly-queue/main/pr-12-0123abcd", "12"),
        ("gh-readonly-queue/main/pr-7-89ef", "7"),
        ("refs/heads/main", ""),
        ("refs/heads/gh-readonly-queue/main/pr-x-0123", ""),
    ],
)
def test_the_pull_request_of_a_queue_entry(head_ref, pr):
    assert plan.queued(head_ref) == pr
