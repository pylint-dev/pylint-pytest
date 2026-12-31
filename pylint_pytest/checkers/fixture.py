from __future__ import annotations

import fnmatch
import io
import sys
import traceback
from pathlib import Path

import astroid
import pytest
from astroid import nodes

from ..utils import (
    _can_use_fixture,
    _is_pytest_fixture,
    _is_pytest_mark,
    _is_pytest_mark_usefixtures,
)
from . import BasePytestChecker
from .types import FixtureDict

# TODO: support pytest python_files, python_classes and python_functions configuration
# (also hardcoded in ``_may_hold_pytest_code`` and ``utils._can_use_fixture``)
FILE_NAME_PATTERNS: tuple[str, ...] = ("test_*.py", "*_test.py")
ARGUMENT_ARE_KEYWORD_ONLY = (
    "https://docs.pytest.org/en/stable/deprecations.html#pytest-fixture-arguments-are-keyword-only"
)


def _relative_to_cwd(path: str) -> str:
    """Return ``path`` relative to the current directory, if it is under it."""
    absolute_path = Path(path).absolute()
    try:
        return str(absolute_path.relative_to(Path.cwd()))
    except ValueError:
        # Outside the current directory (or on another drive on Windows).
        return str(absolute_path)


def _is_test_file(file_path: str) -> bool:
    name = Path(file_path).name
    return any(fnmatch.fnmatch(name, pattern) for pattern in FILE_NAME_PATTERNS)


def _may_hold_pytest_code(module: nodes.Module) -> bool:
    """Whether pytest could need ``module`` to know its fixtures.

    True for ``conftest.py``, a module declaring ``pytest_plugins``, and a
    module defining fixtures or tests (also catches test files matched by a
    custom ``python_files`` option).
    """
    if Path(module.file).name == "conftest.py" or "pytest_plugins" in module.locals:
        return True
    for child in module.body:
        if isinstance(child, nodes.ClassDef) and child.name.startswith("Test"):
            return True
    for function in module.nodes_of_class(nodes.FunctionDef):
        if function.name.startswith("test"):
            return True
        if function.decorators and any(
            _is_pytest_fixture(decorator) for decorator in function.decorators.nodes
        ):
            return True
    return False


class FixtureCollector:
    def __init__(self) -> None:
        # Same as ``_pytest.fixtures.FixtureManager._arg2fixturedefs`` (pytest < 9.2).
        self.fixtures: FixtureDict = {}
        self.errors: set[pytest.CollectReport] = set()

    def pytest_sessionfinish(self, session):
        # pylint: disable=protected-access
        fixturemanager = session._fixturemanager
        if hasattr(fixturemanager, "_arg2fixturedefs"):
            self.fixtures = fixturemanager._arg2fixturedefs
            return
        # pytest 9.2 files the FixtureDefs of each name under the node that
        # registers them; group them by name, as `pytest --fixtures` lists them.
        fixtures: FixtureDict = {}
        for fixturedef in fixturemanager._get_all_fixture_defs():
            fixtures.setdefault(fixturedef.argname, []).append(fixturedef)
        self.fixtures = fixtures

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.add(report)


class FixtureChecker(BasePytestChecker):
    msgs = {
        "W6401": (
            "Using a deprecated @pytest.yield_fixture decorator",
            "deprecated-pytest-yield-fixture",
            "Used when using a deprecated pytest decorator that has been deprecated in pytest-3.0",
        ),
        "W6402": (
            "Using useless `@pytest.mark.*` decorator for fixtures",
            "useless-pytest-mark-decorator",
            (
                "@pytest.mark.* decorators can't by applied to fixtures. "
                "Take a look at: https://docs.pytest.org/en/stable/reference.html#marks"
            ),
        ),
        "W6403": (
            "Using a deprecated positional arguments for fixture",
            "deprecated-positional-argument-for-pytest-fixture",
            (
                "Pass scope as a kwarg, not positional arg, which is deprecated in future pytest. "
                f"Take a look at: {ARGUMENT_ARE_KEYWORD_ONLY}"
            ),
        ),
        "F6401": (
            (
                "pylint-pytest plugin cannot enumerate and collect pytest fixtures. "
                "Please run `pytest --fixtures --collect-only %s` and resolve "
                "any potential syntax error or package dependency issues. stdout: %s. stderr: %s."
            ),
            "cannot-enumerate-pytest-fixtures",
            "Used when pylint-pytest has been unable to enumerate and collect pytest fixtures.",
        ),
    }

    # Store all fixtures discovered by pytest session
    _pytest_fixtures: FixtureDict = {}
    # Stores all used function arguments
    _invoked_with_func_args: set[str] = set()
    # Stores all invoked fixtures through @pytest.mark.usefixture(...)
    _invoked_with_usefixtures: set[str] = set()

    def close(self):
        """restore & reset class attr for testing"""
        # reset fixture info storage
        FixtureChecker._pytest_fixtures = {}
        FixtureChecker._invoked_with_func_args = set()
        FixtureChecker._invoked_with_usefixtures = set()

    def visit_module(self, node):
        """
        - only run once per module
        - invoke pytest session to collect available fixtures
        - create containers for the module to store args and fixtures
        """
        FixtureChecker._pytest_fixtures = {}
        FixtureChecker._invoked_with_func_args = set()
        FixtureChecker._invoked_with_usefixtures = set()

        is_test_module = _is_test_file(node.file)
        if not is_test_module and not _may_hold_pytest_code(node):
            # Collecting fixtures imports the module, which runs its top-level
            # code (``__main__.py``, ``setup.py``...). Pylint should not run
            # code that pytest itself would never collect.
            return

        stdout, stderr = sys.stdout, sys.stderr
        try:
            with io.StringIO() as captured_stdout, io.StringIO() as captured_stderr:
                # suppress any future output from pytest
                sys.stderr = captured_stderr
                sys.stdout = captured_stdout

                # run pytest session with customized plugin to collect fixtures
                fixture_collector = FixtureCollector()

                # save and restore sys.path to prevent pytest.main from altering it
                sys_path = sys.path.copy()
                try:
                    ret = pytest.main(
                        [
                            node.file,
                            "--fixtures",
                            "--collect-only",
                            "--quiet",
                            "-p",
                            "no:unraisableexception",
                            "--pythonwarnings=ignore:Module already imported:pytest.PytestWarning",
                        ],
                        plugins=[fixture_collector],
                    )
                except Exception:  # pylint: disable=broad-exception-caught
                    # pytest itself can raise instead of returning an exit code, for
                    # example on a plugin it cannot import while loading a ``conftest.py``.
                    # Report it like a failing exit code, instead of crashing pylint.
                    if is_test_module:
                        self.add_message(
                            "cannot-enumerate-pytest-fixtures",
                            args=(
                                _relative_to_cwd(node.file),
                                captured_stdout.getvalue(),
                                captured_stderr.getvalue() + traceback.format_exc(),
                            ),
                            node=node,
                        )
                    return
                finally:
                    sys.path = sys_path

                FixtureChecker._pytest_fixtures = fixture_collector.fixtures

                legitimate_failure_paths = {
                    collection_report.nodeid
                    for collection_report in fixture_collector.errors
                    if any(
                        fnmatch.fnmatch(
                            Path(collection_report.nodeid).name,
                            pattern,
                        )
                        for pattern in FILE_NAME_PATTERNS
                    )
                }
                if (ret != pytest.ExitCode.OK or legitimate_failure_paths) and is_test_module:
                    files_to_report = {
                        _relative_to_cwd(x) for x in legitimate_failure_paths | {node.file}
                    }

                    self.add_message(
                        "cannot-enumerate-pytest-fixtures",
                        args=(
                            " ".join(files_to_report),
                            captured_stdout.getvalue(),
                            captured_stderr.getvalue(),
                        ),
                        node=node,
                    )
        finally:
            # restore output devices
            sys.stdout, sys.stderr = stdout, stderr

    def visit_decorators(self, node):
        """
        Walk through all decorators on functions.
        Tries to find cases:
            When uses `@pytest.fixture` with `scope` as positional argument (deprecated)
            https://docs.pytest.org/en/stable/deprecations.html#pytest-fixture-arguments-are-keyword-only
                >>> @pytest.fixture("module")
                >>> def awesome_fixture(): ...
                Instead
                >>> @pytest.fixture(scope="module")
                >>> def awesome_fixture(): ...
            When uses `@pytest.mark.usefixtures` for fixture (useless because didn't work)
            https://docs.pytest.org/en/stable/reference.html#marks
                >>> @pytest.mark.usefixtures("another_fixture")
                >>> @pytest.fixture
                >>> def awesome_fixture(): ...
        Parameters
        ----------
        node : astroid.scoped_nodes.Decorators
        """
        uses_fixture_deco, uses_mark_deco = False, False
        for decorator in node.nodes:
            try:
                if (
                    _is_pytest_fixture(decorator)
                    and isinstance(decorator, astroid.Call)
                    and decorator.args
                ):
                    self.add_message(
                        "deprecated-positional-argument-for-pytest-fixture",
                        node=decorator,
                    )
                uses_fixture_deco |= _is_pytest_fixture(decorator)
                uses_mark_deco |= _is_pytest_mark(decorator)
            except AttributeError:
                # ignore any parse exceptions
                pass
        if uses_mark_deco and uses_fixture_deco:
            self.add_message("useless-pytest-mark-decorator", node=node)

    def visit_functiondef(self, node):
        """
        - save invoked fixtures for later use
        - save used function arguments for later use
        """
        if _can_use_fixture(node):
            if node.decorators:
                # check all decorators
                for decorator in node.decorators.nodes:
                    if _is_pytest_mark_usefixtures(decorator):
                        # save all visited fixtures
                        for arg in decorator.args:
                            self._invoked_with_usefixtures.add(arg.value)
                    if int(pytest.__version__.split(".")[0]) >= 3 and _is_pytest_fixture(
                        decorator, fixture=False
                    ):
                        # raise deprecated warning for @pytest.yield_fixture
                        self.add_message("deprecated-pytest-yield-fixture", node=node)
            for arg in node.args.args:
                self._invoked_with_func_args.add(arg.name)
