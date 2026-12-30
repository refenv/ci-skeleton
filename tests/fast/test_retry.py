"""The retry of failed tests, by .github/ci/pytest-retry.sh"""

import json
import os
import subprocess
import sys
from pathlib import Path

RETRY = Path(__file__).parents[2] / ".github" / "ci" / "pytest-retry.sh"

FLAKY = """
from pathlib import Path

def test_flaky():
    marker = Path(__file__).with_name("flaked")
    if not marker.exists():
        marker.touch()
        raise AssertionError("fails on its first attempt")

def test_steady():
    pass
"""


def retry(project: Path) -> tuple[int, str]:
    summary = project / "summary.md"
    env = {
        **os.environ,
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    done = subprocess.run(
        [str(RETRY), "-q", "test_project.py"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
    )
    return done.returncode, summary.read_text() if summary.exists() else ""


def test_a_test_that_fails_once_passes_on_the_retry_and_is_listed(tmp_path):
    (tmp_path / "test_project.py").write_text(FLAKY)

    status, summary = retry(tmp_path)

    assert status == 0
    assert "`test_project.py::test_flaky`" in summary
    assert "test_steady" not in summary


def test_a_test_that_fails_twice_fails_the_job(tmp_path):
    (tmp_path / "test_project.py").write_text("def test_broken():\n    assert False\n")

    status, summary = retry(tmp_path)

    assert status == 1
    assert "`test_project.py::test_broken`" in summary


def test_failures_of_an_earlier_session_are_not_listed(tmp_path):
    (tmp_path / "test_project.py").write_text(FLAKY)
    cache = tmp_path / ".pytest_cache" / "v" / "cache"
    cache.mkdir(parents=True)
    (cache / "lastfailed").write_text(json.dumps({"test_other.py::test_old": True}))

    status, summary = retry(tmp_path)

    assert status == 0
    assert "test_old" not in summary
