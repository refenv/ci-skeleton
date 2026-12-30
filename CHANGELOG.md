# Changelog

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
