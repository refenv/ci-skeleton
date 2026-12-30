#!/usr/bin/env bash
# Run pytest with the given arguments. When tests fail, run only those again,
# once, and list them in the job summary: a flaky test then passes the job, as
# re-running the failed job by hand would, and stays visible. A merge queue
# needs this, since GitHub takes a pull request out of the queue when a
# required check fails, and re-running the job does not put it back.
set -uo pipefail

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
