#!/usr/bin/env python3
"""Gates: sets of CI jobs that a pull request selects by label

One subcommand for each action of this repository:

* plan, the first job of 'ci', decides which gates the run runs.
* verdict, the last job of 'ci', decides whether the run passed.
* respond, in the workflow 'gates', labels pull requests, carries out
  '/gates:now', runs a failed merge queue run once more and keeps the comment
  on the pull request.

Everything is read through the API. No subcommand runs or checks out code of a
pull request, as 'respond' has a token that can write.
"""

import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile

CONFIG = ".github/gates.yml"
COMMAND = "/gates:now"
CHECK = "ci-result"
QUEUE_JOB = "verdict"
MARKER = "<!-- gates run={run} attempt={attempt} -->"
MARKED = re.compile(r"<!-- gates run=(\d+) attempt=(\d+) -->")
QUEUE = "gh-readonly-queue/"
QUEUE_REF = re.compile(r"(?:refs/heads/)?gh-readonly-queue/.+/pr-(\d+)-[0-9a-f]{40}")
BUMP = "ver: bump to v"
WORST = ["failure", "timed_out", "cancelled", "action_required", "success", "skipped"]


class Refused(Exception):
    """A request that is not carried out, with the reason"""


# GitHub


def gh(*args: str) -> bytes:
    return subprocess.run(["gh", "api", *args], check=True, capture_output=True).stdout


def get(path: str):
    return json.loads(gh(path))


def every(path: str, key: str | None = None) -> list:
    """The items of all pages of path, which are under key when it is given"""

    joiner = "&" if "?" in path else "?"
    text = gh("--paginate", f"{path}{joiner}per_page=100").decode().strip()
    # gh writes the pages one after the other, and merges them in some versions
    items, end = [], 0
    while end < len(text):
        page, size = json.JSONDecoder().raw_decode(text[end:])
        items += page[key] if key else page
        end += size
        end += len(text[end:]) - len(text[end:].lstrip())
    return items


def send(method: str, path: str, **fields: str) -> None:
    args = [arg for key, value in fields.items() for arg in ("-f", f"{key}={value}")]
    gh("-X", method, path, *args)


def reason(error: Exception) -> str:
    stderr = getattr(error, "stderr", None)
    return " ".join((stderr.decode() if stderr else str(error)).split())


# The workflow run


def event_payload() -> dict:
    with open(os.environ["GITHUB_EVENT_PATH"]) as file:
        return json.load(file)


def output(**values: str) -> None:
    with open(os.environ["GITHUB_OUTPUT"], "a") as file:
        file.writelines(f"{key}={value}\n" for key, value in values.items())


def has_queue(repo: str) -> bool:
    """Whether a pull request reaches the default branch through a merge queue

    Without one, 'ci-result' of the pull request is the last check before the
    merge, so it has to wait for the selected gates.
    """

    branch = event_payload()["repository"]["default_branch"]
    rules = every(f"repos/{repo}/rules/branches/{branch}")
    return any(rule["type"] == "merge_queue" for rule in rules)


# The gates of a project


def parse(text: str) -> dict[str, list[str]]:
    """The globs of each gate in .github/gates.yml

    The file is the subset of YAML that a gate needs, a name and a list of
    quoted globs, so that reading it takes nothing but Python. Any other line
    is an error.
    """

    gates: dict[str, list[str]] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if re.fullmatch(r"\s*(#.*)?|---", line):
            continue
        name = re.fullmatch(r"([a-z][a-z0-9_-]*):(\s*\[\])?\s*(#.*)?", line)
        glob = re.fullmatch(r"\s*- (?:'([^']+)'|\"([^\"\\]+)\")\s*(#.*)?", line)
        if name and name[1] not in gates:
            gates[name[1]] = []
        elif glob and gates:
            gates[list(gates)[-1]].append(glob[1] or glob[2])
        else:
            raise Refused(f"{CONFIG}:{number}: expected a new gate or a quoted glob")
    for globs in gates.values():
        for glob in globs:
            regex(glob)
    return gates


def regex(glob: str) -> re.Pattern:
    """What glob matches: '*' in a directory, '**' across them, '?' one letter"""

    if re.search(r"[{}\[\]()!+@]", glob):
        raise Refused(f"{CONFIG}: {glob}: only '*', '**' and '?' are supported")
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    tokens = re.split(r"(\*\*/|\*\*|\*|\?)", glob)
    return re.compile("".join(parts.get(token, re.escape(token)) for token in tokens))


def gates_at(repo: str, ref: str = "") -> dict[str, list[str]]:
    """The gates at ref, or on the default branch"""

    query = f"?ref={ref}" if ref else ""
    accept = "Accept: application/vnd.github.raw+json"
    return parse(gh("-H", accept, f"repos/{repo}/contents/{CONFIG}{query}").decode())


def called_for(gates: dict[str, list[str]], files: list[str]) -> dict[str, str]:
    """The gates that the changed files call for, each with the first such file"""

    out = {}
    for gate, globs in gates.items():
        regexes = [regex(glob) for glob in globs]
        for file in files:
            if any(one.fullmatch(file) for one in regexes):
                out[gate] = file
                break
    return out


def changed(repo: str, pr: str) -> list[str]:
    return [file["filename"] for file in every(f"repos/{repo}/pulls/{pr}/files")]


def labels(repo: str, pr: str) -> set[str]:
    return {label["name"] for label in every(f"repos/{repo}/issues/{pr}/labels")}


def queued(ref: str) -> str:
    """The number of the pull request whose merge queue entry ref is, or ''"""

    match = QUEUE_REF.fullmatch(ref)
    return match[1] if match else ""


# plan


def may_ask(repo: str, author: str, login: str) -> bool:
    """Whether login may give commands on a pull request that author opened"""

    if login == author:
        return True
    try:
        answer = get(f"repos/{repo}/collaborators/{login}/permission")
    except subprocess.CalledProcessError:
        return False
    return answer["permission"] in ("admin", "write")


def asked_now(repo: str, pr: str, author: str, run: str) -> bool:
    """Whether a '/gates:now' comment asked this run for the selected gates

    Only a comment written after the run was created counts. 'respond' re-runs
    that run, while a push creates a new one, so a comment is for one commit.
    """

    since = get(f"repos/{repo}/actions/runs/{run}")["created_at"]
    askers = {
        comment["user"]["login"]
        for comment in every(f"repos/{repo}/issues/{pr}/comments?since={since}")
        if comment["body"].strip() == COMMAND and comment["created_at"] > since
    }
    return any(may_ask(repo, author, login) for login in sorted(askers))


def records(repo: str, tree: str, head: str) -> list[dict]:
    """What the runs that tested tree recorded, each with 'queue' added

    Only runs of the pull request, whose head is given, and of the merge queue
    count. Another pull request could change its workflow to record any tree.
    """

    out = []
    path = f"repos/{repo}/actions/artifacts?name=passed-{tree}"
    for artifact in every(path, "artifacts"):
        run = artifact["workflow_run"]
        queue = (run["head_branch"] or "").startswith(QUEUE) and (
            run["head_repository_id"] == run["repository_id"]
        )
        if artifact["expired"] or not (queue or run["head_sha"] == head):
            continue
        out.append({**recorded(repo, artifact), "queue": queue})
    return out


def recorded(repo: str, artifact: dict) -> dict:
    content = gh(f"repos/{repo}/actions/artifacts/{artifact['id']}/zip")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return json.loads(archive.read("passed.json"))


def selected(
    event: str, gates: list[str], release: bool, have: set[str], now: bool
) -> set[str]:
    """The gates that a run on event selects"""

    if release or event not in ("pull_request", "merge_group"):
        return set(gates)
    if event == "pull_request" and not now:
        return set()
    return {gate for gate in gates if f"gate:{gate}" in have}


def plan() -> None:
    env = os.environ
    repo, event, sha = (
        env["GITHUB_REPOSITORY"],
        env["GITHUB_EVENT_NAME"],
        env["GITHUB_SHA"],
    )
    payload = event_payload()
    gates = list(gates_at(repo, sha))
    commit = get(f"repos/{repo}/git/commits/{sha}")
    tree = commit["tree"]["sha"]
    have: set[str] = set()
    done: set[str] = set()
    release = now = False

    if event == "pull_request":
        pull = payload["pull_request"]
        pr, head = str(pull["number"]), pull["head"]["sha"]
        # A rebase merge drops the merge commits that 'Update branch' adds
        commits = every(f"repos/{repo}/pulls/{pr}/commits")
        own = [c["commit"]["message"] for c in commits if len(c["parents"]) == 1]
        release = bool(own) and own[-1].startswith(BUMP)
        have = labels(repo, pr)
        if int(env["GITHUB_RUN_ATTEMPT"]) > 1:
            now = asked_now(repo, pr, pull["user"]["login"], env["GITHUB_RUN_ID"])
        if not has_queue(repo):
            done = {g for record in records(repo, tree, head) for g in record["passed"]}
    elif event == "merge_group":
        ref = payload["merge_group"]["head_ref"]
        pr = queued(ref)
        if not pr:
            raise Refused(f"no pull request in {ref!r}")
        release = commit["message"].startswith(BUMP)
        have = labels(repo, pr)
        head = get(f"repos/{repo}/pulls/{pr}")["head"]["sha"]
        found = records(repo, tree, head)
        done = {gate for record in found for gate in record["passed"]}
        if release and not any(r["complete"] and not r["queue"] for r in found):
            raise Refused(
                "no run of this release pull request passed every gate on the tree"
                " that main would get; update its branch and queue it again"
            )

    chosen = selected(event, gates, release, have, now)
    run = {gate: gate in chosen and gate not in done for gate in gates}
    for gate in gates:
        why = "runs" if run[gate] else "passed on this tree already"
        print(f"{gate}: {why if gate in chosen else 'does not run'}")
    output(
        run=json.dumps(run),
        tree=tree,
        release=json.dumps(release),
        labels=json.dumps(sorted(have)),
    )


# verdict


def judge(needs: dict) -> tuple[bool, list[str], list[tuple[str, str, str]]]:
    """Whether the run passed, the gates that did, and (job, expected, result)

    A gate that 'plan' did not select has to be skipped, and every other job
    has to succeed.
    """

    planned = needs["plan"]
    jobs = {job: need["result"] for job, need in needs.items() if job != "plan"}
    run = json.loads(planned.get("outputs", {}).get("run") or "{}")
    rows = [("plan", "success", planned["result"])]
    for job, got in jobs.items():
        rows.append((job, "success" if run.get(job, True) else "skipped", got))
    rows += [(gate, "a job in needs", "missing") for gate in run if gate not in jobs]
    ok = all(expected == got for _, expected, got in rows)
    return ok, [gate for gate in run if jobs.get(gate) == "success"], rows


def verdict() -> int:
    env = os.environ
    repo, run = env["GITHUB_REPOSITORY"], env["GITHUB_RUN_ID"]
    needs = json.loads(env["NEEDS"])
    ok, passed, rows = judge(needs)
    outputs = needs["plan"].get("outputs", {})

    if (
        env["GITHUB_EVENT_NAME"] == "pull_request"
        and outputs.get("tree")
        and not has_queue(repo)
    ):
        pull = event_payload()["pull_request"]
        have = labels(repo, str(pull["number"]))
        for record in records(repo, outputs["tree"], pull["head"]["sha"]):
            passed += [gate for gate in record["passed"] if gate not in passed]
        for index, (job, expected, got) in enumerate(rows):
            if expected == "skipped" and f"gate:{job}" in have and job not in passed:
                rows[index] = (job, "success", got)
                ok = False

    lines = ["| Job | Expected | Result |", "| --- | --- | --- |"]
    lines += [f"| {' | '.join(row)} |" for row in rows]
    print("\n".join(lines))
    with open(env["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write("\n".join(lines) + "\n")

    if outputs.get("tree"):
        complete = ok and set(passed) == set(json.loads(outputs["run"]))
        with open(os.path.join(env["RUNNER_TEMP"], "passed.json"), "w") as file:
            json.dump({"passed": passed, "complete": complete}, file)
        output(tree=outputs["tree"])

    if env["GITHUB_EVENT_NAME"] == "merge_group":
        attempt = int(env["GITHUB_RUN_ATTEMPT"])
        settle(repo, env["GITHUB_SHA"], ok, attempt, run)
        try:
            report(repo, run, attempt, ok)
        except (subprocess.CalledProcessError, Refused) as error:
            print(f"::warning::cannot update the comment: {reason(error)}")
    return 0 if ok else 1


def settle(repo: str, sha: str, ok: bool, attempt: int, run: str) -> None:
    """Set the status that the merge queue waits for

    A first failure leaves it pending, which keeps the pull request in the
    queue while 'respond' runs the failed jobs again.
    """

    if ok:
        state, text = "success", "The selected gates passed"
    elif attempt == 1:
        state, text = "pending", "Failed once, running again"
    else:
        state, text = "failure", "Failed, and is not run again"
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    send(
        "POST",
        f"repos/{repo}/statuses/{sha}",
        context=CHECK,
        state=state,
        description=text,
        target_url=f"{server}/{repo}/actions/runs/{run}",
    )


# The comment on the pull request


def plain(name: str, instead: str) -> str:
    """name, unless it could be Markdown or a mention, as the pull request sets it"""

    return name if re.fullmatch(r"[\w./+-]+", name, re.ASCII) else instead


def result(jobs: list[dict], name: str) -> str:
    """The worst result of the job name, of its matrix or of the workflow it calls"""

    found = [
        job["conclusion"] or "pending"
        for job in jobs
        if job["name"] == name or job["name"].startswith((f"{name} / ", f"{name} ("))
    ]
    if not found:
        return "missing"
    return min(found, key=lambda r: WORST.index(r) if r in WORST else -1)


def table(
    event: str,
    gates: list[str],
    jobs: list[dict],
    earlier: list[dict],
    ok: bool,
    have: set[str],
    called: dict[str, str],
    queue: bool = True,
    done: list[str] | None = None,
) -> str:
    """What each job and gate gave, and a last line that sums up the gates

    earlier are the jobs of the previous attempt of the run. done are the gates
    that passed on the same tree before the run.
    """

    if result(jobs, "plan") != "success":
        return "`plan` did not succeed, so no gate ran. Its log says why."

    names = dict.fromkeys(re.split(r" / | \(", job["name"])[0] for job in jobs)
    others = [n for n in names if n not in ("plan", CHECK, QUEUE_JOB, *gates)]
    lines = ["| Gate | Result |", "| --- | --- |"]
    passed, waiting, absent = [], [], []
    for name in others:
        lines.append(f"| {plain(name, 'a job')} (always runs) | {result(jobs, name)} |")
    for gate in gates:
        got = result(jobs, gate)
        if got == "success":
            passed.append(gate)
            if result(earlier, gate) in ("failure", "timed_out"):
                got = "success, **after a failure in the previous attempt**"
        elif got == "skipped" and gate in (done or []):
            got = "passed earlier on the same tree"
            passed.append(gate)
        elif got == "skipped" and f"gate:{gate}" in have:
            if not queue:
                got = f"selected, runs after the comment `{COMMAND}`"
                waiting.append(gate)
            elif not ok:
                got = "did not run"
            elif event == "merge_group":
                got = "passed earlier on the same tree"
                passed.append(gate)
            else:
                got = "selected, runs in the merge queue"
                waiting.append(gate)
        elif got == "skipped" and gate in called:
            got = f"**not selected, but `{plain(called[gate], 'a file')}` changed**"
            absent.append(gate)
        elif got == "skipped":
            got = "not selected"
        lines.append(f"| {gate} | {got} |")

    total = f"{len(passed)}/{len(gates)} gates passed: {', '.join(passed) or 'none'}."
    if waiting:
        what = "the merge queue" if queue else f"the comment `{COMMAND}`"
        total += f" Waiting for {what}: {', '.join(waiting)}."
    if absent:
        missing = ", ".join(f"`gate:{gate}`" for gate in absent)
        total += f" **Labels that may be missing: {missing}.**"
    return "\n".join([*lines, "", total])


def jobs_of(repo: str, run: str, attempt: int) -> list[dict]:
    return every(f"repos/{repo}/actions/runs/{run}/attempts/{attempt}/jobs", "jobs")


def existing(repo: str, pr: str) -> tuple[str, str, int] | None:
    """The comment on the pull request, and the run and attempt it shows"""

    for comment in every(f"repos/{repo}/issues/{pr}/comments"):
        match = MARKED.match(comment["body"])
        if match and comment["user"]["login"] == "github-actions[bot]":
            return str(comment["id"]), match[1], int(match[2])
    return None


def open_pull(repo: str, sha: str) -> str:
    """The number of the open pull request whose head is sha, or ''"""

    pulls = every(f"repos/{repo}/pulls?state=open")
    return next((str(p["number"]) for p in pulls if p["head"]["sha"] == sha), "")


def recorded_by(repo: str, run: str) -> list[str]:
    """The gates that have passed on the tree of run, as its 'verdict' recorded"""

    return [
        gate
        for artifact in every(f"repos/{repo}/actions/runs/{run}/artifacts", "artifacts")
        if artifact["name"].startswith("passed-") and not artifact["expired"]
        for gate in recorded(repo, artifact)["passed"]
    ]


def report(repo: str, run: str, attempt: int, ok: bool | None = None) -> None:
    """Write what an attempt of a 'ci' run gave to the pull request's comment

    ok is given by 'verdict', whose own job has no result yet. The gates are
    those of the default branch, so that a pull request cannot edit away the
    note that a label may be missing.
    """

    info = get(f"repos/{repo}/actions/runs/{run}")
    event, sha = info["event"], info["head_sha"]
    if event == "merge_group":
        pr = queued(info["head_branch"])
    else:
        pr = open_pull(repo, sha)
    if not pr:
        print(f"no open pull request has {sha} as its head")
        return

    jobs = jobs_of(repo, run, attempt)
    if ok is None:
        gave = result(jobs, QUEUE_JOB if event == "merge_group" else CHECK)
        if gave in ("missing", "skipped", "pending"):
            print(f"the run gave no {CHECK}, as for a draft")
            return
        ok = gave == "success"
    earlier = jobs_of(repo, run, attempt - 1) if attempt > 1 else []

    said = "success" if ok else "failure"
    if event == "merge_group" and not ok and attempt == 1:
        said = "failed once, running again"
    where = " in the merge queue" if event == "merge_group" else ""
    link = f"[run attempt {attempt}]({info['html_url']}/attempts/{attempt})"
    gates = gates_at(repo)
    called = called_for(gates, changed(repo, pr))
    queue = event == "merge_group" or has_queue(repo)
    done = [] if queue else recorded_by(repo, run)
    gave = table(
        event,
        list(gates),
        jobs,
        earlier,
        ok,
        labels(repo, pr),
        called,
        queue,
        done,
    )
    rest = {job["conclusion"] for job in jobs if job["name"] != CHECK}
    fine = rest <= {"success", "skipped"}
    if not queue and not ok and fine and "Waiting for" in gave:
        said = "waiting for the selected gates"
    body = "\n".join(
        [
            MARKER.format(run=run, attempt=attempt),
            f"**{CHECK}: {said}**{where} at `{sha[:9]}`, {link}",
            "",
            gave,
        ]
    )
    print(body)
    comment = existing(repo, pr)
    if comment:
        send("PATCH", f"repos/{repo}/issues/comments/{comment[0]}", body=body)
    else:
        send("POST", f"repos/{repo}/issues/{pr}/comments", body=body)


# respond


def label(repo: str, pr: str) -> None:
    """Add the labels of the gates that the changed files call for"""

    for gate in called_for(gates_at(repo), changed(repo, pr)):
        send("POST", f"repos/{repo}/issues/{pr}/labels", **{"labels[]": f"gate:{gate}"})
        print(f"added gate:{gate}")


def newest_run(repo: str, sha: str) -> dict:
    """The newest 'ci' run of a commit that is the head of a pull request"""

    query = f"head_sha={sha}&event=pull_request&per_page=1"
    runs = get(f"repos/{repo}/actions/workflows/ci.yml/runs?{query}")
    if not runs["workflow_runs"]:
        raise Refused(f"no 'ci' run of {sha}")
    return runs["workflow_runs"][0]


def judge_again(repo: str, pr: str, sha: str) -> bool:
    """Run 'ci-result' again if a gate label changed after it started

    Without a merge queue nothing reads the labels later than 'ci-result'. A run
    in progress is left alone, as its completion leads here again.
    """

    try:
        run = newest_run(repo, sha)
    except Refused:
        return False
    if run["status"] != "completed":
        return False
    jobs = jobs_of(repo, str(run["id"]), run["run_attempt"])
    job = next((job for job in jobs if job["name"] == CHECK), None)
    if not job or job["conclusion"] == "skipped":
        return False
    changes = [
        event["created_at"]
        for event in every(f"repos/{repo}/issues/{pr}/events")
        if event["event"] in ("labeled", "unlabeled")
        and event["label"]["name"].startswith("gate:")
    ]
    if not any(at >= job["started_at"] for at in changes):
        return False
    send("POST", f"repos/{repo}/actions/jobs/{job['id']}/rerun")
    return True


def command(repo: str, issue: dict, comment: dict, pause: float = 5) -> None:
    """Carry out '/gates:now': run the 'ci' run of the pull request's head again

    'plan' then finds the comment. GitHub re-runs only a completed run, so one
    in progress is cancelled first.
    """

    if not may_ask(repo, issue["user"]["login"], comment["user"]["login"]):
        raise Refused("only the author and people with write access can do this")
    pull = get(f"repos/{repo}/pulls/{issue['number']}")
    if pull["draft"] or pull["state"] != "open":
        raise Refused("the pull request is a draft or closed")
    newest = newest_run(repo, pull["head"]["sha"])
    path = f"repos/{repo}/actions/runs/{newest['id']}"
    if newest["status"] != "completed":
        send("POST", f"{path}/cancel")
        for _ in range(60):
            if get(path)["status"] == "completed":
                break
            time.sleep(pause)
        else:
            raise Refused("the run in progress did not stop after it was cancelled")
    elif newest["conclusion"] != "cancelled" and not has_queue(repo):
        # A new attempt of the whole run deletes the record of the gates that passed.
        # A new attempt of one job keeps it, and runs the jobs that need that job.
        jobs = jobs_of(repo, str(newest["id"]), newest["run_attempt"])
        first = next((job["id"] for job in jobs if job["name"] == "plan"), None)
        if first:
            path = f"repos/{repo}/actions/jobs/{first}"
    send("POST", f"{path}/rerun")


def retry(repo: str, run: dict) -> None:
    """Run the failed jobs of a merge queue run once more, on the same commit"""

    if run["run_attempt"] != 1 or run["conclusion"] == "success":
        return
    # The queue deletes the branch of an entry that has left it
    if not get(f"repos/{repo}/git/matching-refs/heads/{run['head_branch']}"):
        print("the pull request has left the queue")
        return
    # GitHub documents rerun-failed-jobs for failed jobs, not for cancelled ones
    jobs = jobs_of(repo, str(run["id"]), 1)
    cancelled = any(job["conclusion"] == "cancelled" for job in jobs)
    which = "rerun" if cancelled else "rerun-failed-jobs"
    try:
        send("POST", f"repos/{repo}/actions/runs/{run['id']}/{which}")
    except subprocess.CalledProcessError:
        settle(repo, run["head_sha"], False, 2, str(run["id"]))
        raise


def respond() -> None:
    repo, event = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_EVENT_NAME"]
    payload = event_payload()

    if event == "pull_request_target":
        pr = str(payload["pull_request"]["number"])
        sha = payload["pull_request"]["head"]["sha"]
        if payload["action"] in ("labeled", "unlabeled"):
            if payload["label"]["name"].startswith("gate:"):
                if not has_queue(repo) and judge_again(repo, pr, sha):
                    return
                shown = existing(repo, pr)
                if shown:
                    report(repo, *shown[1:])
        elif not payload["pull_request"]["draft"]:
            label(repo, pr)
            if not has_queue(repo):
                judge_again(repo, pr, sha)
    elif event == "issue_comment":
        comment = payload["comment"]
        if "pull_request" not in payload["issue"] or comment["body"].strip() != COMMAND:
            return
        reactions = f"repos/{repo}/issues/comments/{comment['id']}/reactions"
        try:
            command(repo, payload["issue"], comment)
        except (Refused, subprocess.CalledProcessError):
            send("POST", reactions, content="confused")
            raise
        send("POST", reactions, content="rocket")
    elif event == "workflow_run":
        run = payload["workflow_run"]
        if run["event"] == "merge_group":
            retry(repo, run)
        elif run["event"] == "pull_request":
            if newest_run(repo, run["head_sha"])["id"] != run["id"]:
                print("a newer run of the same commit replaced this one")
                return
            pr = open_pull(repo, run["head_sha"])
            if pr and not has_queue(repo) and judge_again(repo, pr, run["head_sha"]):
                return
            report(repo, str(run["id"]), run["run_attempt"])


def main() -> int:
    actions = {"plan": plan, "verdict": verdict, "respond": respond}
    try:
        return actions[sys.argv[1]]() or 0
    except (Refused, subprocess.CalledProcessError) as error:
        print(f"::error::{reason(error)}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
