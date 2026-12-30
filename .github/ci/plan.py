#!/usr/bin/env python3
"""Decide which groups of jobs a run of the 'verify' workflow runs

A group is the set of jobs one label selects. 'fast' needs no label and runs in
every run. Each long group runs when the pull request carries 'gate:<group>':

* On a pull request, a long group runs only with the label 'gate:now', or when
  the pull request releases a version, which then runs every group, since a
  release takes its assets from the run of the pull request.
* In the merge queue, every group that the pull request's labels select runs,
  except a group that has passed on the tree of the queue's commit already. A
  job of a group that passed uploads the artifact 'passed-<group>-<tree>', and
  that artifact is what this looks for.

A pull_request run tests the merge of the pull request into its base, not the
pull request's head, so the tree that each run records is that of the commit
it checked out. The labels are read from the API rather than from the event,
so that re-running a run picks up a label changed since.

The lookups decide only what to skip. When the labels or a passed artifact
cannot be read, as when the API answers with an error, or the pull request
cannot be read from the queue's branch name, every group that could be needed
runs, with a warning, rather than failing the run: a failed 'plan' would fail
'ci-result' and take the pull request out of the merge queue.

The exception is a release pull request in the merge queue: unless a run of a
pull request passed every group on the queue's tree, the plan fails, as the
release would fail after the merge (see release_tested()). An API error then
fails the plan too.

Writes, to $GITHUB_OUTPUT, 'tree', 'release', 'flake', and 'run-<group>' as
'true' or 'false' for each group.
"""

import json
import os
import re
import subprocess
import sys

GROUPS = ["fast", "long"]
LONG = [group for group in GROUPS if group != "fast"]
QUEUE_REF = re.compile(r"^(?:refs/heads/)?gh-readonly-queue/.+/pr-(\d+)-[0-9a-f]{40}$")


def run(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def labels(repo: str, pr: str) -> set[str]:
    return set(
        run("gh", "api", f"repos/{repo}/issues/{pr}/labels", "--jq", ".[].name").split()
    )


def passed_on(repo: str, group: str, tree: str, pull_request: bool = False) -> bool:
    """Whether a run uploaded passed-<group>-<tree>; with pull_request, a run of
    a pull request rather than of the merge queue"""

    name = f"passed-{group}-{tree}"
    keep = "(.expired | not)"
    if pull_request:
        keep += (
            ' and (.workflow_run.head_branch | startswith("gh-readonly-queue/") | not)'
        )
    found = run(
        "gh", "api", f"repos/{repo}/actions/artifacts?name={name}&per_page=100",
        "--jq", f"[.artifacts[] | select({keep})] | length",
    )  # fmt: skip
    return int(found or 0) > 0


def release_tested(repo: str, tree: str) -> list[str]:
    """The groups that no pull request run passed on tree

    check@v1 of gha-project-auto-release releases only from a pull_request run
    that tested main's tree with every job. A release pull request that main
    moved past after its last run would pass the queue, which runs every job,
    and then reach main untagged. Any group in the result fails the plan, so
    that the queue removes the pull request and its branch gets updated.
    """

    return [group for group in GROUPS if not passed_on(repo, group, tree, True)]


def queued(head_ref: str) -> str:
    """The number of the pull request whose merge queue entry head_ref is, or ''"""

    match = QUEUE_REF.match(head_ref)
    return match.group(1) if match else ""


def selected(event: str, release: bool, have: set[str] | None) -> set[str]:
    """The groups that a run on event selects, before any is skipped as passed

    have is the labels of the pull request, or None when they could not be
    read, which selects every group; release is whether the last commit is a
    version bump.
    """

    if have is None or release or event not in ("pull_request", "merge_group"):
        return set(GROUPS)
    if event == "pull_request" and "gate:now" not in have:
        return {"fast"}
    return {"fast"} | {group for group in LONG if f"gate:{group}" in have}


def warn(message: str) -> None:
    print(f"::warning title=Running every group::{message}")


def passed(repo: str, group: str, tree: str) -> bool:
    """Whether group passed on tree, or False when the API does not answer"""

    try:
        return passed_on(repo, group, tree)
    except (subprocess.CalledProcessError, ValueError) as error:
        warn(f"cannot look up whether {group} passed: {error}")
        return False


def main() -> int:
    env = os.environ
    repo, event = env["REPO"], env["EVENT"]
    tree = run("git", "rev-parse", "HEAD^{tree}").strip()

    if event == "pull_request":
        pr = env["PR"]
        release = bool(env.get("VERSION"))
    elif event == "merge_group":
        pr = queued(env["HEAD_REF"])
        if not pr:
            warn(f"cannot read the pull request from {env['HEAD_REF']!r}")
        subject = run("git", "log", "-1", "--format=%s").strip()
        release = subject.startswith("ver: bump to v")
        if release:
            untested = release_tested(repo, tree)
            if untested:
                print(
                    f"::error::no run of the release pull request passed"
                    f" {', '.join(untested)} on tree {tree[:12]}; update its branch"
                    " so that its run tests the tree main gets"
                )
                return 1
    else:
        pr, release = "", False

    have: set[str] | None = set()
    if pr:
        try:
            have = labels(repo, pr)
        except subprocess.CalledProcessError as error:
            warn(f"cannot read the labels of #{pr}: {error.stderr.strip()}")
            have = None
    elif event == "merge_group":
        have = None
    chosen = selected(event, release, have)

    runs = {}
    for group in GROUPS:
        if group not in chosen:
            runs[group] = False
            why = "not selected"
        elif event == "merge_group" and passed(repo, group, tree):
            runs[group] = False
            why = f"passed on tree {tree[:12]} already"
        else:
            runs[group] = True
            why = "runs"
        print(f"{group}: {why}")

    outputs = {
        "tree": tree,
        "release": str(release).lower(),
        "flake": str("flake" in (have or set())).lower(),
        **{f"run-{group}": str(ran).lower() for group, ran in runs.items()},
    }
    with open(env.get("GITHUB_OUTPUT", os.devnull), "a") as out:
        out.writelines(f"{key}={value}\n" for key, value in outputs.items())
    print(json.dumps(outputs, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
