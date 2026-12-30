"""The groups of jobs that .github/ci/plan.py selects"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

SHA = "08102536ed1e8114db6623c551e5973a890ef520"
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
        ("pull_request", False, None, {"fast", "long"}),
        ("merge_group", False, None, {"fast", "long"}),
    ],
)
def test_the_groups_a_run_selects(event, release, labels, groups):
    assert plan.selected(event, release, labels) == groups


@pytest.mark.parametrize(
    "head_ref, pr",
    [
        (f"refs/heads/gh-readonly-queue/main/pr-12-{SHA}", "12"),
        (f"gh-readonly-queue/main/pr-7-{SHA}", "7"),
        (f"refs/heads/gh-readonly-queue/release/1.x/pr-3-{SHA}", "3"),
        ("refs/heads/main", ""),
        (f"refs/heads/gh-readonly-queue/main/pr-x-{SHA}", ""),
        ("refs/heads/gh-readonly-queue/main/pr-4-0123abcd", ""),
    ],
)
def test_the_pull_request_of_a_queue_entry(head_ref, pr):
    assert plan.queued(head_ref) == pr


def test_a_failed_lookup_of_a_passed_group_runs_the_group(monkeypatch):
    def unanswered(*cmd):
        raise subprocess.CalledProcessError(1, cmd, stderr="HTTP 502")

    monkeypatch.setattr(plan, "run", unanswered)

    assert plan.passed("refenv/ci-skeleton", "fast", "0" * 40) is False


def test_a_release_whose_tree_no_pull_request_run_passed_is_refused(monkeypatch):
    asked = []

    def artifacts(*cmd):
        asked.append(cmd)
        return "1" if "passed-fast-" in cmd[2] else "0"

    monkeypatch.setattr(plan, "run", artifacts)

    assert plan.release_tested("refenv/ci-skeleton", "0" * 40) == ["long"]
    assert all("gh-readonly-queue/" in cmd[-1] for cmd in asked)


def test_a_release_whose_tree_a_pull_request_run_passed_is_accepted(monkeypatch):
    monkeypatch.setattr(plan, "run", lambda *cmd: "1")

    assert plan.release_tested("refenv/ci-skeleton", "0" * 40) == []
