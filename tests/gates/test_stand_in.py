"""Stands in for the tests of a gate, such as those on emulated or real hardware

SECONDS_TO_TAKE is how long the test takes. With FAIL_FIRST_ATTEMPT=true the test
fails in the first attempt of a run and passes in the second, as a flaky test does.
"""

import os
import time


def test_stand_in():
    if os.environ.get("FAIL_FIRST_ATTEMPT") == "true":
        attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        assert attempt != "1", "fails on purpose, to test the second attempt"

    time.sleep(int(os.environ.get("SECONDS_TO_TAKE", "1")))
