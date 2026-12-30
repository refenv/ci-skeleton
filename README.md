# ci-skeleton

A Python project with nothing in it but its CI: GitHub Actions workflows that
merge pull requests through a merge queue and release from a version-bump
commit. The repository is a template, and the place where changes to the
workflows and to
[gha-project-auto-release](https://github.com/refenv/gha-project-auto-release)
are tried before projects adopt them.

## How a change gets onto main

A pull request runs the fast jobs: lint, the fast tests and a build. The long
jobs, which stand in for tests on emulated or real hardware, do not run on the
pull request. When a maintainer adds the pull request to the merge queue,
GitHub makes a commit of main with the pull request rebased onto it, and runs
`verify` on that commit: the fast jobs, and the long jobs that the pull
request's `gate:` labels select. When the run passes, main is fast-forwarded to
that commit. Each long job thereby runs once per change, on the tree that main
gets, and a pull request is never rebased by hand to bring it up to date.

A group of jobs that passed on the same tree in an earlier run is skipped in
the queue. Each job of a group that passes uploads an artifact named
`passed-<group>-<tree>`, and `.github/ci/plan.py` looks for it. A pull request
that is up to date with main and ran its long jobs, with `gate:now`, therefore
passes the queue without running anything again. The tree is that of the
commit the run checked out: GitHub runs a pull request's checks on the merge
of the pull request into its base, not on its head.

A test that fails is run once more, alone, within the same job, by
`.github/ci/pytest-retry.sh`. GitHub takes a pull request out of the queue
when a required check fails, and re-running the failed job does not put it
back, so the retry is what re-running a flaky job by hand would be. Each retried
test is listed in the job summary and as a warning.

`ci-result` is the one check that main's ruleset requires. It fails unless
each job that `plan` set to run passed and each other job was skipped.

## Labels

| Label | Effect |
| --- | --- |
| `gate:long` | The pull request needs the long jobs; they run in the queue. |
| `gate:now` | The jobs of the pull request's `gate:` labels also run on the pull request. |
| `flake` | The long test fails on its first attempt in a job, to try the retry. |

Changing a label starts no run. A run on the `labeled` event would post a
`ci-result` for the same commit and could replace a failed one. Push, or
re-run the workflow, after changing a label.

## Releasing

A release is a pull request whose last commit has the subject
`ver: bump to v<version>` and carries the new version in `pyproject.toml` and
a section for it in `CHANGELOG.md`. The `ready` action of
gha-project-auto-release checks the bump on the pull request, and fails when
the branch is behind main. A release pull request runs every job, since the
release takes its assets from that run.

When the bump reaches main, `publish-release.yml` finds that run with the
`check` action, attaches the distributions the run built and their SHA-256
sums to a new GitHub Release, and tags it. Nothing is uploaded to PyPI; a
maintainer does that by hand after the release.

The `check` action releases only from a run of the pull request that tested
the tree main now has, and `publish-release.yml` checks that the run it picks
uploaded `passed-<group>-<tree>` for main's tree and every group. When main
moves while the release pull request waits in the queue, `plan.py` fails the
queue's run, the queue removes the pull request, and the branch is updated
and queued again.

## Settings

The repository allows rebase merges only, and allows auto-merge: `gh pr merge`
adds a pull request to the merge queue only when auto-merge is allowed, and
fails otherwise. A ruleset on main requires:

* the merge queue, merging by rebase, with one entry built and merged at a
  time;
* the status check `ci-result`;
* a pull request, linear history, and no force-push or deletion.

"Require branches to be up to date before merging" is off: the queue tests the
commit that main gets, which is what that rule ensured.

## Using it in a project

Copy `.github/workflows/` and `.github/ci/`, set `GROUPS` in
`.github/ci/plan.py` to the project's groups, give each group a job that ends
by uploading `passed-<group>-<tree>`, list the jobs in `ci-result`'s `needs`
and in the `jobs` of `publish-release.yml`, and create the labels and the
ruleset.
