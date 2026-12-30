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
QUEUE_REF = re.compile(r"^(?:refs/heads/)?gh-readonly-queue/[^/]+/pr-(\d+)-[0-9a-f]+$")


def run(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def labels(repo: str, pr: str) -> set[str]:
    return set(
        run("gh", "api", f"repos/{repo}/issues/{pr}/labels", "--jq", ".[].name").split()
    )


def passed_on(repo: str, group: str, tree: str) -> bool:
    name = f"passed-{group}-{tree}"
    found = run(
        "gh", "api", f"repos/{repo}/actions/artifacts?name={name}&per_page=100",
        "--jq", "[.artifacts[] | select(.expired | not)] | length",
    )  # fmt: skip
    return int(found or 0) > 0


def queued(head_ref: str) -> str:
    """The number of the pull request whose merge queue entry head_ref is, or ''"""

    match = QUEUE_REF.match(head_ref)
    return match.group(1) if match else ""


def selected(event: str, release: bool, have: set[str]) -> set[str]:
    """The groups that a run on event selects, before any is skipped as passed

    have is the labels of the pull request, and release whether it releases.
    """

    if release or event not in ("pull_request", "merge_group"):
        return set(GROUPS)
    if event == "pull_request" and "gate:now" not in have:
        return {"fast"}
    return {"fast"} | {group for group in LONG if f"gate:{group}" in have}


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
            print(f"::error::cannot read the pull request from {env['HEAD_REF']!r}")
            return 1
        subject = run("git", "log", "-1", "--format=%s").strip()
        release = subject.startswith("ver: bump to v")
    else:
        pr, release = "", False

    have = labels(repo, pr) if pr else set()
    chosen = selected(event, release, have)

    runs = {}
    for group in GROUPS:
        if group not in chosen:
            runs[group] = False
            why = "not selected"
        elif event == "merge_group" and passed_on(repo, group, tree):
            runs[group] = False
            why = f"passed on tree {tree[:12]} already"
        else:
            runs[group] = True
            why = "runs"
        print(f"{group}: {why}")

    outputs = {
        "tree": tree,
        "release": str(release).lower(),
        "flake": str("flake" in have).lower(),
        **{f"run-{group}": str(ran).lower() for group, ran in runs.items()},
    }
    with open(env.get("GITHUB_OUTPUT", os.devnull), "a") as out:
        out.writelines(f"{key}={value}\n" for key, value in outputs.items())
    print(json.dumps(outputs, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
