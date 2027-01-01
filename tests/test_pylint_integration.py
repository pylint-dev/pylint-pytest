"""
The tests in this file shall detect any error related to actual execution of pylint, while the
other test are more unit tests that focuses on the checkers behaviour.

Notes:
    Tests here are voluntarily minimalistic, the goal is not to test pylint, it is only checking
    that pylint_pytest integrates just fine
"""

import os
import re
import subprocess
import sys
from unittest.mock import patch

import pytest
from pylint.lint import Run
from pylint.reporters import CollectingReporter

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


def _lint_with_only(enabled, *files):
    reporter = CollectingReporter()
    Run(
        [
            f"--rcfile={os.devnull}",
            "--load-plugins=pylint_pytest",
            "--disable=all",
            f"--enable={enabled}",
            "--persistent=no",
            *files,
        ],
        reporter=reporter,
        exit=False,
    )
    return reporter.messages


@pytest.mark.parametrize("warning", ["W0621", "W0613"])
def test_fixture_arguments_without_plugin_messages(warning):
    messages = _lint_with_only(
        warning, "tests/input/redefined-outer-name/caller_not_a_test_func.py"
    )
    assert [(msg.msg_id, msg.obj) for msg in messages] == [(warning, "not_a_test_function")]


def test_fixture_imports_without_plugin_messages(tmp_path):
    # Stop pytest 8 at tmp_path when the checkout is on another Windows drive.
    (tmp_path / "pytest.ini").touch()
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "fixtures_mod.py").write_text(
        "import pytest\n\n@pytest.fixture\ndef shared_fixture():\n    return True\n",
        encoding="utf-8",
    )
    usefixtures_test = pkg / "test_usefixtures.py"
    usefixtures_test.write_text(
        "import pytest\n"
        "from .fixtures_mod import shared_fixture\n\n"
        '@pytest.mark.usefixtures("shared_fixture")\n'
        "def test_uses_fixture():\n"
        "    assert True\n",
        encoding="utf-8",
    )

    messages = _lint_with_only(
        "W0611",
        "tests/input/unused-import/conftest.py",
        "tests/input/unused-import/caller_yield_fixture.py",
        str(usefixtures_test),
        "tests/input/unused-import/module.py",
    )
    assert [(msg.msg_id, msg.module) for msg in messages] == [("W0611", "module")]


@pytest.mark.parametrize(("enabled", "calls"), [("W0621", 1), ("W0621,W6401", 1), ("W0612", 0)])
def test_fixture_collection_count(enabled, calls):
    with patch("pytest.main", wraps=pytest.main) as collect:
        _lint_with_only(enabled, "tests/input/redefined-outer-name/caller_not_a_test_func.py")
    assert collect.call_count == calls


def test_no_fixture_lookup_without_candidate(tmp_path):
    module = tmp_path / "ordinary.py"
    module.write_text("from os import getcwd\ndef run(value):\n    return 42\n", encoding="utf-8")
    with patch("pytest.main", wraps=pytest.main) as collect:
        messages = _lint_with_only("W0621,W0611,W0613", str(module))
    assert sorted(msg.msg_id for msg in messages) == ["W0611", "W0613"]
    collect.assert_not_called()


def test_no_import_of_non_pytest_module_without_plugin_messages(tmp_path, monkeypatch, capsys):
    # base_tester treats every file as a test file: restore the real patterns here.
    monkeypatch.setattr(
        "pylint_pytest.checkers.fixture.FILE_NAME_PATTERNS", ("test_*.py", "*_test.py")
    )
    script = tmp_path / "script.py"
    script.write_text(
        'import sys\nprint("I am a banana")\nsys.exit(2)\n\ndef run_test(value):\n    return 1\n',
        encoding="utf-8",
    )
    with patch("pytest.main", wraps=pytest.main) as collect:
        messages = _lint_with_only(
            "W0621,W0611,W0613",
            "tests/input/regression/import_runs_code.py",
            str(script),
        )
    assert [(msg.msg_id, msg.obj) for msg in messages] == [("W0613", "run_test")]
    assert "banana" not in capsys.readouterr().out
    collect.assert_not_called()


@pytest.mark.parametrize(("action", "expected"), [("enable", []), ("disable", ["I0021", "I0021"])])
def test_disabled_fixture_messages(tmp_path, action, expected):
    # Collection should fail on missing_dependency, not on an unrelated parent directory.
    (tmp_path / "pytest.ini").touch()
    module = tmp_path / "test_broken.py"
    module.write_text(
        f"# pylint: {action}=W6401,F6401\n"
        "import pytest\n"
        "import missing_dependency\n"
        "@pytest.yield_fixture\n"
        "def resource():\n"
        "    yield True\n"
        "def test_resource(resource):\n"
        "    assert resource\n",
        encoding="utf-8",
    )
    messages = _lint_with_only("W0621,I0021", str(module))
    assert [msg.msg_id for msg in messages] == ["W0621", *expected]


def test_pytest_crash_without_plugin_messages(tmp_path):
    (tmp_path / "conftest.py").write_text(
        'pytest_plugins = ["no_such_banana_plugin"]\n', encoding="utf-8"
    )
    module = tmp_path / "test_banana.py"
    module.write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def apple():\n"
        "    return True\n"
        "def test_banana(apple):\n"
        "    assert apple\n",
        encoding="utf-8",
    )
    messages = _lint_with_only("W0621", str(module))
    assert [msg.msg_id for msg in messages] == ["W0621"]
