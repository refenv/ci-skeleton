#!/usr/bin/env bash
# Run pytest with the given arguments. When tests fail, run only those again,
# once, and list them in the job summary: a flaky test then passes the job, as
# re-running the failed job by hand would, and stays visible. A merge queue
# needs this, since GitHub takes a pull request out of the queue when a
# required check fails, and re-running the job does not put it back.
#
# The retry gets the same arguments. With pytest-cov, pass --cov-append, or the
# retry replaces the coverage data of the whole run with that of the retried
# tests, and check a coverage floor in a step of its own rather than with
# --cov-fail-under here.
set -uo pipefail

# pytest keeps the failures of earlier sessions for tests a session did not
# run, so a cache from before this job would list tests that did not fail here
rm -f .pytest_cache/v/cache/lastfailed

python3 -m pytest "$@"
status=$?
if [ "$status" -ne 1 ]; then
	# 0 passed; 2 to 5 are an interruption, an internal or usage error, or no
	# tests, which a retry does not change
	exit "$status"
fi

failed=$(python3 -c '
import json, pathlib
path = pathlib.Path(".pytest_cache/v/cache/lastfailed")
print("\n".join(json.loads(path.read_text())) if path.exists() else "")
')
if [ -z "$failed" ]; then
	exit 1
fi

{
	echo "### Tests retried after they failed"
	echo
	while read -r test; do
		echo "* \`$test\`"
	done <<<"$failed"
} >>"${GITHUB_STEP_SUMMARY:-/dev/null}"
while read -r test; do
	echo "::warning title=Retried a failed test::$test"
done <<<"$failed"

python3 -m pytest --last-failed --last-failed-no-failures none "$@"
