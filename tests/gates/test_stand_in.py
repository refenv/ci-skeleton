"""Stands in for the tests of a gate, such as those on emulated or real hardware

SECONDS_TO_TAKE is how long the test takes. With FLAKE=true, which the label
'flake' sets, the test fails in the first attempt of a run and passes in the
second, as a flaky test does.
"""

import os
import time


def test_stand_in():
    time.sleep(int(os.environ.get("SECONDS_TO_TAKE", "1")))

    if os.environ.get("FLAKE") == "true":
        assert os.environ.get("GITHUB_RUN_ATTEMPT", "1") != "1", "the label 'flake'"
