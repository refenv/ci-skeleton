"""The actions, in gates.py, against a GitHub that answers from a dictionary"""

import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT))

import gates  # noqa: E402

SHA = "08102536ed1e8114db6623c551e5973a890ef520"
QUEUE = f"gh-readonly-queue/main/pr-7-{SHA}"
CONFIG = "emulated:\n  - 'src/**'\nrdma:\n  - '**/*rdma*'\n"
REPO = "repos/o/r"


def commit(message, parents=1):
    return {"commit": {"message": message}, "parents": [{"sha": SHA}] * parents}


class GitHub:
    """Answers GET requests by the start of their path, and keeps the others"""

    def __init__(self):
        self.sent = []
        self.answers = {
            f"{REPO}/contents/.github/gates.yml": CONFIG,
            f"{REPO}/git/commits/": {"message": "feat: x", "tree": {"sha": "tree"}},
            f"{REPO}/issues/7/labels": [],
            f"{REPO}/issues/7/comments": [],
            f"{REPO}/pulls/7/files": [],
            f"{REPO}/pulls/7/commits": [commit("feat: x")],
            f"{REPO}/pulls/7": {"draft": False, "state": "open", "head": {"sha": SHA}},
            f"{REPO}/pulls?state=open": [{"number": 7, "head": {"sha": SHA}}],
            f"{REPO}/actions/artifacts?": {"artifacts": []},
            f"{REPO}/actions/runs/5": self.run(),
            f"{REPO}/actions/workflows/ci.yml/runs": {"workflow_runs": [self.run()]},
            f"{REPO}/actions/runs/5/artifacts": {"artifacts": []},
            f"{REPO}/git/matching-refs/heads/": [{"ref": QUEUE}],
            f"{REPO}/rules/branches/main": [{"type": "merge_queue"}],
        }

    @staticmethod
    def run(**changes):
        return {
            "id": 5,
            "event": "pull_request",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
            "head_sha": SHA,
            "head_branch": "topic",
            "html_url": "https://github.com/o/r/actions/runs/5",
            "created_at": "2026-12-31T10:00:00Z",
            **changes,
        }

    def no_queue(self):
        self.answers[f"{REPO}/rules/branches/main"] = [
            {"type": "required_status_checks"}
        ]

    def jobs(self, attempt=1, **results):
        self.answers[f"{REPO}/actions/runs/5/attempts/{attempt}/jobs"] = {
            "jobs": [
                {
                    "id": 8,
                    "name": name.replace("_", "-"),
                    "conclusion": result,
                    "started_at": "2026-12-31T10:10:00Z",
                }
                for name, result in results.items()
            ]
        }

    def record(self, passed, complete=False, head=SHA, branch="topic", fork=False):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            archive.writestr(
                "passed.json", json.dumps({"passed": passed, "complete": complete})
            )
        self.answers[f"{REPO}/actions/artifacts/9/zip"] = content.getvalue()
        run = {"head_branch": branch, "head_sha": head}
        run |= {"repository_id": 1, "head_repository_id": 2 if fork else 1}
        artifact = {"id": 9, "expired": False, "workflow_run": run}
        artifact["name"] = "passed-tree"
        for path in ("artifacts?", "runs/5/artifacts"):
            self.answers[f"{REPO}/actions/{path}"] = {"artifacts": [artifact]}

    def comment(self, body, login="author", at="2026-12-31T10:05:00Z"):
        self.answers[f"{REPO}/issues/7/comments"].append(
            {"id": 3, "body": body, "user": {"login": login}, "created_at": at}
        )

    def label(self, *names):
        self.answers[f"{REPO}/issues/7/labels"] = [{"name": name} for name in names]

    def __call__(self, *args):
        path = next(arg for arg in args if arg.startswith("repos/"))
        if "-X" in args:
            fields = [args[i + 1] for i, arg in enumerate(args) if arg == "-f"]
            self.sent.append((path.removeprefix(f"{REPO}/"), *fields))
            if path.endswith("/cancel"):
                self.answers[f"{REPO}/actions/runs/5"]["status"] = "completed"
            return b""
        found = [start for start in self.answers if path.startswith(start)]
        if not found:
            raise subprocess.CalledProcessError(1, args, stderr=b"HTTP 404")
        answer = self.answers[max(found, key=len)]
        if isinstance(answer, bytes):
            return answer
        if isinstance(answer, str):
            return answer.encode()
        return json.dumps(answer).encode()


@pytest.fixture
def github(monkeypatch):
    github = GitHub()
    monkeypatch.setattr(gates, "gh", github)
    return github


@pytest.fixture
def act(monkeypatch, tmp_path):
    """Run a subcommand on an event; gives its exit code and its outputs"""

    def run(name, event, payload, attempt=1, needs=None):
        for file in ("event", "output", "summary"):
            (tmp_path / file).write_text("")
        payload = {**payload, "repository": {"default_branch": "main"}}
        (tmp_path / "event").write_text(json.dumps(payload))
        env = {
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_EVENT_NAME": event,
            "GITHUB_EVENT_PATH": tmp_path / "event",
            "GITHUB_OUTPUT": tmp_path / "output",
            "GITHUB_STEP_SUMMARY": tmp_path / "summary",
            "GITHUB_SHA": SHA,
            "GITHUB_RUN_ID": "5",
            "GITHUB_RUN_ATTEMPT": attempt,
            "RUNNER_TEMP": tmp_path,
            "NEEDS": json.dumps(needs),
        }
        for key, value in env.items():
            monkeypatch.setenv(key, str(value))
        monkeypatch.setattr(sys, "argv", ["gates.py", name])
        code = gates.main()
        lines = (tmp_path / "output").read_text().splitlines()
        return code, dict(line.split("=", 1) for line in lines)

    return run


PULL = {"number": 7, "draft": False, "head": {"sha": SHA}, "user": {"login": "author"}}
ON_PULL = ("pull_request", {"pull_request": PULL})
IN_QUEUE = ("merge_group", {"merge_group": {"head_ref": f"refs/heads/{QUEUE}"}})


def chosen(outputs):
    return {gate for gate, runs in json.loads(outputs["run"]).items() if runs}


# GitHub


@pytest.mark.parametrize("text", ["[1, 2][3]", "[1, 2]\n[3]\n", "[1, 2, 3]"])
def test_all_pages_are_read(monkeypatch, text):
    monkeypatch.setattr(gates, "gh", lambda *args: text.encode())
    assert gates.every("path") == [1, 2, 3]


# .github/gates.yml


def test_the_file_is_read_as_yaml_reads_it():
    text = (ROOT / ".github" / "gates.yml").read_text()
    assert gates.parse(text) == yaml.safe_load(text)
    assert gates.parse(CONFIG) == yaml.safe_load(CONFIG)
    assert gates.parse('---\na: []\nb:  # note\n- "x"\n') == {"a": [], "b": ["x"]}


@pytest.mark.parametrize(
    "text",
    ["- 'a'", "a:\na:", "a: b", "a:\n  - b", "a:\n  - 'b'\n  c: d", "a:\n  - '{b,c}'"],
)
def test_anything_else_in_the_file_is_an_error(text):
    with pytest.raises(gates.Refused):
        gates.parse(text)


@pytest.mark.parametrize(
    "glob, file, matches",
    [
        ("src/**", "src/a/b.py", True),
        ("src/**", "tests/src/a.py", False),
        ("**/*rdma*", "rdma.c", True),
        ("**/*rdma*", "lib/x_rdma.c", True),
        ("*.md", "docs/a.md", False),
        ("a.c", "abc", False),
    ],
)
def test_globs(glob, file, matches):
    assert bool(gates.regex(glob).fullmatch(file)) is matches


# plan


def test_a_pull_request_runs_no_gate(github, act):
    github.label("gate:rdma")
    code, outputs = act("plan", *ON_PULL)
    assert code == 0 and chosen(outputs) == set()
    assert outputs["tree"] == "tree"


@pytest.mark.parametrize(
    "login, body, at, asked",
    [
        ("author", "/gates:now\r\n", "2026-12-31T10:05:00Z", True),
        ("writer", "/gates:now", "2026-12-31T10:05:00Z", True),
        ("stranger", "/gates:now", "2026-12-31T10:05:00Z", False),
        ("author", "try /gates:now", "2026-12-31T10:05:00Z", False),
        ("author", "/gates:now", "2026-12-31T09:00:00Z", False),
    ],
)
def test_the_command_runs_the_selected_gates(github, act, login, body, at, asked):
    github.label("gate:rdma")
    github.answers[f"{REPO}/collaborators/writer/"] = {"permission": "write"}
    github.answers[f"{REPO}/collaborators/stranger/"] = {"permission": "read"}
    github.comment(body, login, at)
    _, outputs = act("plan", *ON_PULL, attempt=2)
    assert chosen(outputs) == ({"rdma"} if asked else set())


def test_the_queue_runs_the_selected_gates(github, act):
    github.label("gate:rdma", "flake")
    _, outputs = act("plan", *IN_QUEUE)
    assert chosen(outputs) == {"rdma"}
    assert json.loads(outputs["labels"]) == ["flake", "gate:rdma"]


@pytest.mark.parametrize(
    "record, skipped",
    [
        ({}, True),
        ({"head": "other"}, False),
        ({"head": "other", "branch": QUEUE}, True),
        ({"head": "other", "branch": QUEUE, "fork": True}, False),
    ],
)
def test_the_queue_skips_a_gate_only_on_the_word_of_its_own_runs(
    github, act, record, skipped
):
    github.label("gate:emulated", "gate:rdma")
    github.record(["rdma"], **record)
    _, outputs = act("plan", *IN_QUEUE)
    assert chosen(outputs) == ({"emulated"} if skipped else {"emulated", "rdma"})


BUMPED = commit("ver: bump to v1.0.0")
UPDATED = commit("Merge branch 'main' into topic", parents=2)


@pytest.mark.parametrize(
    "commits, release",
    [
        ([commit("feat: x"), BUMPED], True),
        ([BUMPED, UPDATED], True),
        ([BUMPED, UPDATED, UPDATED], True),
        ([BUMPED, commit("feat: x")], False),
        ([commit("feat: x"), UPDATED], False),
    ],
)
def test_a_release_runs_every_gate_on_the_pull_request(github, act, commits, release):
    github.answers[f"{REPO}/pulls/7/commits"] = commits
    _, outputs = act("plan", *ON_PULL)
    assert chosen(outputs) == ({"emulated", "rdma"} if release else set())
    assert outputs["release"] == json.dumps(release)


@pytest.mark.parametrize(
    "record, code",
    [
        ({"complete": True}, 0),
        ({"complete": False}, 1),
        ({"complete": True, "branch": QUEUE}, 1),
    ],
)
def test_a_release_needs_a_complete_run_of_its_pull_request(github, act, record, code):
    github.answers[f"{REPO}/git/commits/"]["message"] = "ver: bump to v1.0.0"
    github.record(["emulated", "rdma"], **record)
    assert act("plan", *IN_QUEUE)[0] == code


def test_a_gate_is_not_skipped_silently_when_the_labels_are_unknown(github, act):
    del github.answers[f"{REPO}/issues/7/labels"]
    assert act("plan", *IN_QUEUE)[0] == 1


# verdict


def needs(smoketest="success", emulated="success", rdma="skipped", plan="success"):
    run = json.dumps({"emulated": True, "rdma": False})
    outputs = {"run": run, "tree": "tree"} if plan == "success" else {}
    return {
        "plan": {"result": plan, "outputs": outputs},
        "smoketest": {"result": smoketest},
        "emulated": {"result": emulated},
        "rdma": {"result": rdma},
    }


@pytest.mark.parametrize(
    "given, code",
    [
        (needs(), 0),
        (needs(smoketest="failure"), 1),
        (needs(smoketest="skipped"), 1),
        (needs(emulated="cancelled"), 1),
        (needs(emulated="skipped"), 1),
        (needs(rdma="success"), 1),
        (needs("skipped", "skipped", plan="failure"), 1),
        ({k: v for k, v in needs().items() if k != "rdma"}, 1),
    ],
)
def test_the_run_passes_when_every_job_did_as_planned(github, act, given, code):
    assert act("verdict", *ON_PULL, needs=given)[0] == code
    assert github.sent == []


def test_the_gates_that_passed_are_recorded_also_when_another_job_failed(
    github, act, tmp_path
):
    _, outputs = act("verdict", *ON_PULL, needs=needs(smoketest="failure"))
    assert outputs["tree"] == "tree"
    recorded = json.loads((tmp_path / "passed.json").read_text())
    assert recorded == {"passed": ["emulated"], "complete": False}


@pytest.mark.parametrize(
    "emulated, attempt, state",
    [
        ("success", 1, "success"),
        ("failure", 1, "pending"),
        ("success", 2, "success"),
        ("failure", 2, "failure"),
    ],
)
def test_the_queue_is_told_of_a_failure_only_the_second_time(
    github, act, emulated, attempt, state
):
    github.answers[f"{REPO}/actions/runs/5"] = github.run(
        event="merge_group", head_branch=QUEUE
    )
    github.jobs(plan="success", emulated=emulated, verdict=None)
    github.jobs(2, plan="success", emulated=emulated, verdict=None)
    act("verdict", *IN_QUEUE, attempt=attempt, needs=needs(emulated=emulated))
    status, comment = github.sent
    assert status[:3] == (f"statuses/{SHA}", "context=ci-result", f"state={state}")
    assert comment[0] == "issues/7/comments"
    assert ("failed once, running again" in comment[1]) is (state == "pending")


# The comment


def said(event="pull_request", ok=True, have=(), called=(), earlier=(), **results):
    jobs = [{"name": k, "conclusion": v} for k, v in results.items()]
    before = [{"name": k, "conclusion": v} for k, v in dict(earlier).items()]
    return gates.table(
        event,
        ["emulated", "rdma"],
        [{"name": "plan", "conclusion": "success"}, *jobs],
        before,
        ok,
        {f"gate:{gate}" for gate in have},
        dict(called),
    )


@pytest.mark.parametrize(
    "given, row",
    [
        ({"rdma": "success"}, "success"),
        ({"rdma": "failure", "ok": False}, "failure"),
        ({"rdma": "skipped"}, "not selected"),
        ({"rdma": "skipped", "have": ["rdma"]}, "selected, runs in the merge queue"),
        (
            {"rdma": "skipped", "have": ["rdma"], "event": "merge_group"},
            "passed earlier on the same tree",
        ),
        ({"rdma": "skipped", "have": ["rdma"], "ok": False}, "did not run"),
        (
            {"rdma": "skipped", "called": {"rdma": "lib/rdma.c"}},
            "**not selected, but `lib/rdma.c` changed**",
        ),
        (
            {"rdma": "skipped", "called": {"rdma": "a`b @someone"}},
            "**not selected, but `a file` changed**",
        ),
        (
            {"rdma": "success", "earlier": {"rdma": "failure"}},
            "success, **after a failure in the previous attempt**",
        ),
    ],
)
def test_what_the_comment_says_of_a_gate(given, row):
    assert f"| rdma | {row} |" in said(**given)


def test_a_gate_of_several_jobs_gives_the_worst_result():
    names = {"rdma / a": "success", "rdma / b": "failure", "rdmax": "cancelled"}
    assert "| rdma | failure |" in said(ok=False, **names)


def test_the_comment_is_updated_rather_than_added(github, act):
    github.jobs(
        plan="success", smoketest="success", rdma="skipped", ci_result="success"
    )
    github.comment("<!-- gates run=4 attempt=1 -->\nold", "github-actions[bot]")
    act("respond", "workflow_run", {"workflow_run": github.run()})
    assert github.sent[0][0] == "issues/comments/3"
    assert "| smoketest (always runs) | success |" in github.sent[0][1]


def test_a_run_that_a_newer_run_replaced_does_not_update_the_comment(github, act):
    github.jobs(plan="success", rdma="cancelled", ci_result="failure")
    github.answers[f"{REPO}/actions/workflows/ci.yml/runs"] = {
        "workflow_runs": [github.run(id=6)]
    }
    replaced = github.run(conclusion="cancelled")
    assert act("respond", "workflow_run", {"workflow_run": replaced})[0] == 0
    assert github.sent == []


def test_a_changed_label_updates_the_run_that_the_comment_shows(github, act):
    github.jobs(plan="success", rdma="skipped", ci_result="success")
    github.comment("<!-- gates run=5 attempt=1 -->\nold", "github-actions[bot]")
    github.label("gate:rdma")
    payload = {"action": "labeled", "pull_request": PULL}
    act("respond", "pull_request_target", {**payload, "label": {"name": "bug"}})
    assert github.sent == []
    act("respond", "pull_request_target", {**payload, "label": {"name": "gate:rdma"}})
    assert "| rdma | selected, runs in the merge queue |" in github.sent[0][1]


# respond


@pytest.mark.parametrize("draft", [False, True])
def test_leaving_draft_adds_the_labels(github, act, draft):
    github.answers[f"{REPO}/pulls/7/files"] = [{"filename": "src/a.py"}]
    pull = {**PULL, "draft": draft}
    act("respond", "pull_request_target", {"action": "opened", "pull_request": pull})
    added = [("issues/7/labels", "labels[]=gate:emulated")]
    assert github.sent == ([] if draft else added)


def ask(login="author", body="/gates:now"):
    issue = {"number": 7, "pull_request": {}, "user": {"login": "author"}}
    comment = {"id": 3, "body": body, "user": {"login": login}}
    return "issue_comment", {"issue": issue, "comment": comment}


@pytest.mark.parametrize(
    "status, sent",
    [("completed", ["rerun"]), ("in_progress", ["cancel", "rerun"])],
)
def test_the_command_runs_the_pull_requests_run_again(github, act, status, sent):
    run = github.run(status=status)
    github.answers[f"{REPO}/actions/workflows/ci.yml/runs"] = {"workflow_runs": [run]}
    github.answers[f"{REPO}/actions/runs/5"] = run
    assert act("respond", *ask())[0] == 0
    assert [path.split("/")[-1] for path, *_ in github.sent] == [*sent, "reactions"]
    assert github.sent[-1][1] == "content=rocket"


@pytest.mark.parametrize("why", ["stranger", "draft", "closed"])
def test_a_refused_command_gets_a_confused_reaction(github, act, why):
    pull = github.answers[f"{REPO}/pulls/7"]
    pull["draft"] = why == "draft"
    pull["state"] = "closed" if why == "closed" else "open"
    login = "stranger" if why == "stranger" else "author"
    assert act("respond", *ask(login))[0] == 1
    assert github.sent == [("issues/comments/3/reactions", "content=confused")]


@pytest.mark.parametrize(
    "changes, job, sent",
    [
        ({}, "failure", ["actions/runs/5/rerun-failed-jobs"]),
        ({}, "cancelled", ["actions/runs/5/rerun"]),
        ({"run_attempt": 2}, "failure", []),
        ({"conclusion": "success"}, "success", []),
    ],
)
def test_a_failed_queue_run_is_run_once_more(github, act, changes, job, sent):
    given = {"event": "merge_group", "head_branch": QUEUE, "conclusion": "failure"}
    github.jobs(plan="success", rdma=job, verdict="failure")
    act("respond", "workflow_run", {"workflow_run": github.run(**given | changes)})
    assert [path for path, *_ in github.sent] == sent


def test_a_run_whose_entry_left_the_queue_is_not_run_again(github, act):
    github.answers[f"{REPO}/git/matching-refs/heads/"] = []
    run = github.run(event="merge_group", head_branch=QUEUE, conclusion="cancelled")
    act("respond", "workflow_run", {"workflow_run": run})
    assert github.sent == []


def test_a_run_that_cannot_be_run_again_fails_the_status(github, act, monkeypatch):
    def refuse(*args):
        if any(arg.endswith("rerun-failed-jobs") for arg in args):
            raise subprocess.CalledProcessError(1, args, stderr=b"HTTP 403")
        return github(*args)

    monkeypatch.setattr(gates, "gh", refuse)
    github.jobs(rdma="failure")
    run = github.run(event="merge_group", head_branch=QUEUE, conclusion="failure")
    assert act("respond", "workflow_run", {"workflow_run": run})[0] == 1
    assert "state=failure" in github.sent[0]


# Without a merge queue


def waiting():
    """The needs of a run in which no gate ran"""

    given = needs(emulated="skipped")
    given["plan"]["outputs"]["run"] = json.dumps({"emulated": False, "rdma": False})
    return given


@pytest.mark.parametrize(
    "have, record, code",
    [
        ([], None, 0),
        (["gate:rdma"], None, 1),
        (["gate:rdma"], ["rdma"], 0),
        (["gate:rdma", "gate:emulated"], ["rdma"], 1),
        (["gate:unknown"], None, 0),
    ],
)
def test_without_a_queue_the_run_fails_until_the_selected_gates_passed(
    github, act, have, record, code
):
    github.label(*have)
    if record:
        github.record(record)
    assert act("verdict", *ON_PULL, needs=waiting())[0] == 0
    github.no_queue()
    assert act("verdict", *ON_PULL, needs=waiting())[0] == code


def test_without_a_queue_a_record_of_another_commit_does_not_count(github, act):
    github.no_queue()
    github.label("gate:rdma")
    github.record(["rdma"], head="other")
    assert act("verdict", *ON_PULL, needs=waiting())[0] == 1


def test_without_a_queue_a_later_attempt_keeps_what_passed_before(
    github, act, tmp_path
):
    github.no_queue()
    github.record(["rdma"])
    act("verdict", *ON_PULL, needs=needs())
    recorded = json.loads((tmp_path / "passed.json").read_text())
    assert recorded == {"passed": ["emulated", "rdma"], "complete": True}


def test_without_a_queue_the_command_skips_a_gate_that_passed(github, act):
    github.no_queue()
    github.label("gate:emulated", "gate:rdma")
    github.record(["rdma"])
    github.comment("/gates:now")
    _, outputs = act("plan", *ON_PULL, attempt=2)
    assert chosen(outputs) == {"emulated"}


@pytest.mark.parametrize(
    "changes, path",
    [
        ({}, "actions/jobs/8/rerun"),
        ({"conclusion": "failure"}, "actions/jobs/8/rerun"),
        ({"conclusion": "cancelled"}, "actions/runs/5/rerun"),
        ({"status": "in_progress"}, "actions/runs/5/rerun"),
    ],
)
def test_without_a_queue_the_command_keeps_the_record_of_a_completed_run(
    github, act, changes, path
):
    github.no_queue()
    github.jobs(plan="success", ci_result="failure")
    run = github.run(**changes)
    github.answers[f"{REPO}/actions/workflows/ci.yml/runs"] = {"workflow_runs": [run]}
    github.answers[f"{REPO}/actions/runs/5"] = run
    assert act("respond", *ask())[0] == 0
    assert path in [sent for sent, *_ in github.sent]


@pytest.mark.parametrize("name", ["plan", "verdict"])
def test_unknown_rules_fail_the_run(github, act, name):
    del github.answers[f"{REPO}/rules/branches/main"]
    assert act(name, *ON_PULL, needs=waiting())[0] == 1


@pytest.mark.parametrize(
    "at, name, status, again",
    [
        ("2026-12-31T10:11:00Z", "gate:rdma", "completed", True),
        ("2026-12-31T10:09:00Z", "gate:rdma", "completed", False),
        ("2026-12-31T10:11:00Z", "bug", "completed", False),
        ("2026-12-31T10:11:00Z", "gate:rdma", "in_progress", False),
    ],
)
@pytest.mark.parametrize("event", ["labeled", "opened", "completed"])
def test_without_a_queue_a_changed_label_runs_the_last_job_again(
    github, act, at, name, status, again, event
):
    github.no_queue()
    github.jobs(plan="success", rdma="skipped", ci_result="success")
    run = github.run(status=status)
    github.answers[f"{REPO}/actions/workflows/ci.yml/runs"] = {"workflow_runs": [run]}
    github.answers[f"{REPO}/issues/7/events"] = [
        {"event": "labeled", "label": {"name": name}, "created_at": at},
        {"event": "closed", "created_at": "2026-12-31T11:00:00Z"},
    ]
    if event == "completed":
        act("respond", "workflow_run", {"workflow_run": run})
    else:
        label = {"name": "gate:rdma"}
        payload = {"action": event, "pull_request": PULL, "label": label}
        act("respond", "pull_request_target", payload)
    rerun = [path for path, *_ in github.sent if path.endswith("/rerun")]
    assert rerun == (["actions/jobs/8/rerun"] if again else [])


@pytest.mark.parametrize(
    "record, smoketest, head, row",
    [
        (None, "success", "waiting for the selected gates", "selected, runs after"),
        (None, "failure", "failure", "selected, runs after"),
        (["rdma"], "success", "success", "passed earlier on the same tree"),
    ],
)
def test_without_a_queue_the_comment_tells_how_to_run_the_gates(
    github, act, record, smoketest, head, row
):
    github.no_queue()
    github.answers[f"{REPO}/issues/7/events"] = []
    github.label("gate:rdma")
    if record:
        github.record(record)
    result = "success" if head == "success" else "failure"
    github.jobs(plan="success", smoketest=smoketest, rdma="skipped", ci_result=result)
    act("respond", "workflow_run", {"workflow_run": github.run()})
    body = github.sent[0][1]
    assert f"**ci-result: {head}**" in body
    assert f"| rdma | {row}" in body
    assert "merge queue" not in body


# The README


def test_the_file_to_copy_is_the_one_used_here():
    readme = (ROOT / "README.md").read_text()
    copied = re.search(r"```yaml\n(---\nname: gates\n.*?)```", readme, re.DOTALL)[1]
    used = (ROOT / ".github" / "workflows" / "gates.yml").read_text()
    checkout = "    - uses: actions/checkout@v6\n    - uses: ./respond\n"
    assert checkout in used
    action = "    - uses: refenv/gha-gates/respond@v1\n"
    assert copied == used.replace(checkout, action)


def test_the_workflow_never_checks_out_a_pull_request():
    used = yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text())
    steps = used["jobs"]["respond"]["steps"]
    assert steps == [{"uses": "actions/checkout@v6"}, {"uses": "./respond"}]
