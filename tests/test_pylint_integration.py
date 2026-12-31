"""
The tests in this file shall detect any error related to actual execution of pylint, while the
other test are more unit tests that focuses on the checkers behaviour.

Notes:
    Tests here are voluntarily minimalistic, the goal is not to test pylint, it is only checking
    that pylint_pytest integrates just fine
"""

import re
import subprocess
import sys

import pytest

# astroid sometimes prints this when a generator is garbage collected. The cause is not in
# pylint_pytest, and pylint 2, 3, and 4 can all print it:
# https://github.com/pylint-dev/pylint/issues/11860
ASTROID_GENERATOR_NOISE = re.compile(
    rb"Exception ignored in: <generator object \w+ at 0x[0-9a-fA-F]+>\r?\n"
    rb"Traceback \(most recent call last\):\r?\n"
    rb"(?:  .*\r?\n)*"
    rb"ValueError: generator already executing\r?\n"
)


def _errors(stderr: bytes) -> bytes:
    return ASTROID_GENERATOR_NOISE.sub(b"", stderr)


def test_simple_process():
    result = subprocess.run(
        ["pylint", "--load-plugins", "pylint_pytest", "tests"],
        capture_output=True,
        check=False,
    )
    # then no error
    assert not _errors(result.stderr)


@pytest.mark.xfail(
    sys.version_info >= (3, 15),
    # pylint -j crashes on python 3.15 without the plugin too, dill 0.4.1 reads co_lnotab,
    # which python 3.15 removed: https://github.com/pylint-dev/pylint/issues/11528
    reason="dill has not released its fix for python 3.15 yet, pylint -j needs it",
    strict=False,
)
def test_multi_process():
    result = subprocess.run(
        ["pylint", "--load-plugins", "pylint_pytest", "-j", "2", "tests"],
        capture_output=True,
        check=False,
    )
    # then no error
    assert not _errors(result.stderr)
