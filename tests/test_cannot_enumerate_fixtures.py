import re
from collections.abc import Sequence

import astroid
import pytest

from pylint_pytest.checkers.fixture import FixtureChecker

from .base_tester import BasePytestTester


class TestCannotEnumerateFixtures(BasePytestTester):
    CHECKER_CLASS = FixtureChecker
    MSG_ID = "cannot-enumerate-pytest-fixtures"

    @pytest.mark.parametrize("enable_plugin", [True, False])
    def test_no_such_package(self, enable_plugin):
        self.run_linter(enable_plugin)
        self.verify_messages(1 if enable_plugin else 0)

        if enable_plugin:
            msg = self.msgs[0]

            assert isinstance(msg.args, Sequence)
            assert len(msg.args) == 3

            # Asserts/Fixes duplicate filenames in output:
            # https://github.com/reverbc/pylint-pytest/pull/22/files#r698204470
            filename_arg = msg.args[0]
            assert len(re.findall(r"\.py", filename_arg)) == 1

            # Asserts that path is relative (usually to the root of the repository).
            assert filename_arg[0] != "/"

            # Assert `stdout` is non-empty.
            assert msg.args[1]
            # Assert `stderr` is empty (pytest runs stably, even if the fixture collection fails).
            assert not msg.args[2]

    @pytest.mark.parametrize("enable_plugin", [True, False])
    def test_import_corrupted_module(self, enable_plugin):
        self.run_linter(enable_plugin)
        self.verify_messages(1 if enable_plugin else 0)

        if enable_plugin:
            msg = self.msgs[0]

            assert isinstance(msg.args, Sequence)
            assert len(msg.args) == 3

            # `import_corrupted_module.py` is the only file pytest was asked to collect, so it
            # is the only one reported, even though it imports `no_such_package.py`.
            filename_arg = msg.args[0]
            assert len(re.findall(r"\.py", filename_arg)) == 1

            # Asserts that paths are relative (usually to the root of the repository).
            assert not [x for x in filename_arg.split(" ") if x[0] == "/"]

            # Assert `stdout` is non-empty.
            assert msg.args[1]
            # Assert `stderr` is empty (pytest runs stably, even though fixture collection fails).
            assert not msg.args[2]

    @pytest.mark.parametrize(
        ("file_name", "msg_count"),
        [("test_banana.py", 1), ("banana.py", 0)],
    )
    def test_pytest_raises(self, tmp_path, monkeypatch, file_name, msg_count):
        """pytest raises instead of returning an exit code: report it, don't crash.

        pytest < 9 raises here, pytest >= 9 returns an exit code. Both report only
        test files. The file is also outside the current directory, which must not
        crash either.

        https://github.com/pylint-dev/pylint-pytest/issues/126
        https://github.com/pylint-dev/pylint-pytest/issues/130
        """
        # base_tester treats every file as a test file: use the real patterns here.
        monkeypatch.setattr(
            "pylint_pytest.checkers.fixture.FILE_NAME_PATTERNS", ("test_*.py", "*_test.py")
        )
        (tmp_path / "conftest.py").write_text('pytest_plugins = ["no_such_banana_plugin"]\n')
        banana = tmp_path / file_name
        banana.write_text("def test_banana():\n    assert True\n")
        module = astroid.parse(banana.read_text(), module_name=banana.stem)
        module.file = str(banana)

        self.walk(module)
        self.msgs = self.linter.release_messages()

        self.verify_messages(msg_count)
        if msg_count:
            msg = self.msgs[0]
            assert isinstance(msg.args, Sequence)
            assert msg.args[0] == str(banana)
            # The error pytest raised or printed goes in the `stderr` part of the message.
            assert "no_such_banana_plugin" in msg.args[2]

    def test_collection_error_does_not_leak_into_next_module(self, tmp_path):
        """A module that fails to collect must not be reported on the next module.

        ``FixtureCollector.errors`` was a mutable class attribute shared by every
        instance, so one collection failure was reported again on every module
        linted afterwards in the same process.

        https://github.com/pylint-dev/pylint-pytest/issues/68
        """
        self.enable_plugin = True
        # Stop pytest 8 at tmp_path when the checkout is on another Windows drive.
        (tmp_path / "pytest.ini").touch()
        banana = tmp_path / "test_banana.py"
        banana.write_text("import no_such_banana\n")
        module = astroid.parse(banana.read_text(), module_name=banana.stem)
        module.file = str(banana)

        self.walk(module)
        self.msgs = self.linter.release_messages()
        self.verify_messages(1)

        apple = tmp_path / "test_apple.py"
        apple.write_text("def test_apple():\n    assert True\n")
        module = astroid.parse(apple.read_text(), module_name=apple.stem)
        module.file = str(apple)

        self.walk(module)
        self.msgs = self.linter.release_messages()
        self.verify_messages(0)
