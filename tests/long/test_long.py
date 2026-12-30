"""Stands in for the long tests, such as those on emulated or real hardware

CI_SKELETON_LONG_SECONDS is how long the test takes. With CI_SKELETON_FLAKE=1,
which the label 'flake' sets, the test fails on its first attempt in a job and
passes on the retry, as a flaky test does.
"""

import os
import time
from pathlib import Path

import pytest


def test_long():
    time.sleep(int(os.environ.get("CI_SKELETON_LONG_SECONDS", "60")))

    if os.environ.get("CI_SKELETON_FLAKE") == "1":
        marker = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "ci-skeleton-flaked"
        if not marker.exists():
            marker.touch()
            pytest.fail("fails on its first attempt in this job, as 'flake' asks")
