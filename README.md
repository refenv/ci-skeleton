# gha-gates

GitHub Actions for tests that are too slow or too expensive to run on every push.
You choose which of them a pull request needs, and they run once, just before the
pull request is merged.

A gate is a group of CI jobs that does not always run. You name it yourself. This
repository has the gates `short`, `long`, `expensive` and `rare`. To select a gate,
add the label `gate:<name>` to the pull request.

## How to use gates on a pull request

1. Open the pull request as a draft. No tests run on a draft.
2. Mark it ready for review. The smoketest runs on every push from now on. Gate
   labels are added for you, based on the files you changed.
3. Add or remove gate labels if you need other tests. This does not start any
   tests.
4. Comment `/gates:now` if you want to run the selected gates immediately. They
   run on the latest commit. After a new push, comment again to run them again.
5. When the pull request is approved, add it to the merge queue. The selected gates
   run on the result of merging it into main. If they pass, it is merged.

If the repository has no merge queue, the last step is different. See
[Without a merge queue](#without-a-merge-queue).

If a job fails in the merge queue, the failed jobs run a second time. If they fail
again, the pull request is removed from the queue and is not merged.

If a gate has already passed on exactly the same code, the merge queue does not run
it again.

Only the author and people with write access can use `/gates:now`. The comment gets
a rocket reaction when the tests start, or a confused reaction if they cannot start.

A comment on the pull request shows the result of each gate:

> **ci-result: success** at `e34af9ddf`, run attempt 1
>
> | Gate | Result |
> | --- | --- |
> | smoketest (always runs) | success |
> | short | selected, runs in the merge queue |
> | long | selected, runs in the merge queue |
> | expensive | **not selected, but `pyproject.toml` changed** |
> | rare | not selected |
>
> 0/4 gates passed: none. Waiting for the merge queue: short, long. **Labels
> that may be missing: `gate:expensive`.**

You can remove a label that was added for you. The comment then shows that the gate
is not selected although its files changed, and the reviewer decides if that is
acceptable. The comment also shows when a gate failed first and passed the second
time.

## Using it in a project

### 1. List the gates in `.github/gates.yml`

List the files that each gate tests. If a pull request changes one of them, the gate
is selected. `*` matches within a directory, and `**` also matches subdirectories.
Use an empty list, `[]`, for a gate that is only selected by hand.

```yaml
short:
  - 'src/**'
long:
  - 'src/**'
  - 'tests/long/**'
expensive:
  - 'pyproject.toml'
rare: []
```

Create a label `gate:<name>` for each gate.

The automatic labels follow the `.github/gates.yml` on main. If a pull request adds a
gate, add the label of the new gate to that pull request by hand. Otherwise the merge
queue does not run the new gate before the merge.

### 2. Copy this file to `.github/workflows/gates.yml`

Do not change it. It requires that your tests are in `.github/workflows/ci.yml`,
in a workflow named `ci`.

```yaml
---
name: gates

# GitHub runs this file from main with a token that can write, also for a pull
# request from a fork. Never check out or run the code of a pull request here.
on:
  pull_request_target:
    types: [opened, ready_for_review, labeled, unlabeled]
  issue_comment:
    types: [created]
  workflow_run:
    workflows: [ci]
    types: [completed]

permissions: {}

jobs:
  respond:
    if: github.event_name != 'issue_comment' || startsWith(github.event.comment.body, '/gates:')
    runs-on: ubuntu-24.04
    permissions:
      actions: write
      contents: read
      pull-requests: write
      statuses: write
    steps:
    - uses: refenv/gha-gates/respond@v1
```

### 3. Connect the jobs in `.github/workflows/ci.yml`

Add the job `plan` first and the job `ci-result` last. Your own jobs go between them.

```yaml
name: ci

on:
  pull_request:
    types: [opened, reopened, synchronize, ready_for_review]
  merge_group:
  workflow_dispatch:

concurrency:
  group: ci-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  plan:
    if: github.event.pull_request.draft != true
    runs-on: ubuntu-24.04
    permissions:
      actions: read
      contents: read
      pull-requests: read
    outputs:
      run: ${{ steps.plan.outputs.run }}
      tree: ${{ steps.plan.outputs.tree }}
    steps:
    - id: plan
      uses: refenv/gha-gates/plan@v1

  smoketest:
    needs: plan
    # runs-on and steps of the project

  short:
    needs: plan
    if: fromJSON(needs.plan.outputs.run).short
    # runs-on and steps of the project

  # and in the same way for long, expensive and rare

  ci-result:
    name: ${{ github.event_name == 'merge_group' && 'verdict' || 'ci-result' }}
    needs: [plan, smoketest, short, long, expensive, rare]
    if: always() && github.event.pull_request.draft != true
    runs-on: ubuntu-24.04
    permissions:
      actions: read
      contents: read
      pull-requests: write
      statuses: write
    steps:
    - uses: refenv/gha-gates/verdict@v1
      with:
        needs: ${{ toJSON(needs) }}
```

Rules for your own jobs:

* The job of a gate has the same id as the gate, and the `if` shown above. Do not
  give it a `name`.
* If a gate needs several jobs, use a matrix or call another workflow.
* A job that is not a gate always runs, and must succeed.
* List all jobs in `needs` of `ci-result`. Leave out only a job that must not block a
  merge, such as an upload to an external service.

Copy the `name` of `ci-result` exactly. The merge queue waits for a result named
`ci-result`. In the queue, the action `verdict` reports that result, and waits for
the second attempt before it reports a failure. The job must therefore have another
name there.

The files `gates.yml` and `ci.yml` can be added in one pull request, but GitHub runs
the workflow `gates` only after `gates.yml` is on main. On that first pull request, add
the gate labels by hand. If a job fails in the merge queue, open the run in the Actions
tab and select "Re-run failed jobs" yourself. Otherwise the pull request waits in the
queue until the status check timeout.

### 4. Change the settings of the repository

All code must be reviewed before it reaches main. If someone pushes new code after
the approval, the new code needs a new approval. The first four settings enforce
this. Gate labels and `/gates:now` cannot change code or approve it.

| Setting | Where | Value |
| --- | --- | --- |
| Required approvals | Rules, ruleset on main | 1 or more |
| Dismiss stale approvals when new commits are pushed | Rules, ruleset on main | on |
| Require approval of the most recent reviewable push | Rules, ruleset on main | on |
| Require review from code owners | Rules, ruleset on main | on, with owners of `.github/` in `CODEOWNERS` |
| Bypass list | Rules, ruleset on main | empty |
| Block force pushes, restrict deletions | Rules, ruleset on main | on |
| Require linear history | Rules, ruleset on main | on |
| Require status checks to pass | Rules, ruleset on main | `ci-result`, with the source GitHub Actions |
| Require branches to be up to date before merging | Rules, ruleset on main | off, as the merge queue tests the commit that main gets |
| Require merge queue | Rules, ruleset on main | on: rebase, build concurrency 1, group size 1 |
| Status check timeout of the merge queue | Rules, ruleset on main | longer than two runs of the slowest gate |
| Allow auto-merge, allow rebase merging | General | on |
| Event policy that allows `pull_request_target` | Actions, Policies | active, for `.github/workflows/gates.yml` only |

GitHub does not let authors approve their own pull requests. If a repository has only one
person who can approve, set the required approvals to 0 and turn off the review from
code owners. A contributor without write access still cannot merge anything, but
nothing then stops people with write access from merging code that nobody else has read.

A pull request can change the workflows that test it. Changes in `.github/` should
therefore be reviewed by a code owner.

The last setting is needed in public repositories. Without it, GitHub blocks the
workflow `gates`, and its runs end with `startup_failure`. See
[Securely using pull_request_target](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target).

### Without a merge queue

GitHub offers merge queues for public repositories only if an organization owns them. In
a repository without a merge queue, the selected gates run on the pull request:

1. Every push runs the smoketest. If a gate is selected, `ci-result` fails until the
   gate has passed. The comment says "waiting for the selected gates".
2. When the pull request is approved, comment `/gates:now`. If the selected gates pass,
   `ci-result` passes and the pull request can be merged.
3. If main has changed, update the branch and comment `/gates:now` again. The gates have
   to pass on the code that main gets.

If a gate label is added or removed, `ci-result` is evaluated again.

Use the same two workflow files. The actions read the rules of the default branch, and
work in this way if the rules contain no merge queue. They find a merge queue only if it
is set in a ruleset, and not in a classic branch protection rule. Change the settings
above as follows:

| Setting | Where | Value |
| --- | --- | --- |
| Require branches to be up to date before merging | Rules, ruleset on main | on. Without it, main can get code that no gate has tested |
| Require merge queue, and its status check timeout | Rules, ruleset on main | not available |
| Allow rebase merging | General | on, and the other merge methods off |

Without a merge queue, a failed job does not run a second time automatically. Select
"Re-run failed jobs" on the run in the Actions tab.

## Releases

To release, open a pull request whose last commit is `ver: bump to v<version>`. All
gates run on it, without labels. The release publishes the files that were built in
that run.

If main changes before the pull request is merged, the merge queue rejects it. Update
the branch, wait for the tests, and add it to the queue again.

This repository uses
[gha-project-auto-release](https://github.com/refenv/gha-project-auto-release) to
create the release. See `.github/workflows/publish-release.yml`. Each release also
moves the tag `v1`, which other projects use.

## This repository

`gates.py` contains the code of the actions `plan`, `verdict` and `respond`. The
repository tests them on itself, with an example Python project. The jobs of its
gates only wait for some seconds. The gate `expensive` has several jobs. The gate
`rare` is only selected by hand.

The gate `long` always fails its first attempt in the merge queue and passes the second.
This tests that failed jobs run again. The failure is intended.
