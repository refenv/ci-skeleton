# Changelog

## Unreleased

The gates work in repositories without a merge queue. In such a repository, `ci-result`
of a pull request fails until the selected gates have passed on the pull request. Before,
`ci-result` passed when a selected gate had not run.

A release pull request still runs every gate after "Update branch" on GitHub has added a
merge commit to it.

## 1.0.1

An older CI run no longer overwrites the comment on a pull request after a newer
run of the same commit has started. The README describes the first pull request
that adds the gates, a pull request that adds another gate, and the settings of a
repository with one maintainer.

## 1.0.0

The actions `plan`, `verdict` and `respond` replace the scripts that projects
copied. A project lists its gates in `.github/gates.yml`, and copies one workflow
file. Gate labels are set when a pull request leaves draft, `/gates:now` runs the
selected gates on the pull request, and a comment shows the result of each gate.
A failed merge queue run is run once more before the pull request leaves the
queue.

## 0.2.1

`plan.py` selects every group when a lookup fails, and fails the merge
queue's run of a release pull request whose tree no pull request run tested.
`pytest-retry.sh` retries only the tests that failed in the current job.

## 0.2.0

Unit tests of the verdict of `ci-result` and of the groups of jobs that
`plan.py` selects.

## 0.1.0

The CI flow: fast checks on pull requests, long tests in the merge queue, and
releases from a "ver: bump to v<version>" commit.
