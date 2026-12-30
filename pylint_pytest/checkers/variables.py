from __future__ import annotations

from typing import Any

from astroid.nodes import Arguments, FunctionDef, Module, NodeNG
from pylint.checkers.variables import VariablesChecker
from pylint.interfaces import UNDEFINED, Confidence

from pylint_pytest.utils import _can_use_fixture, _is_same_module

from .fixture import FixtureChecker
from .types import FixtureDict


class CustomVariablesChecker(VariablesChecker):
    """Overrides the default VariablesChecker of pylint to discard unwanted warning messages."""

    _collect_fixtures = False
    _pending_module: Module | None = None

    def open(self) -> None:
        super().open()
        self._pending_module = None
        # Pylint skips FixtureChecker when all its messages are disabled.
        self._collect_fixtures = not any(
            self.linter.is_message_enabled(msg) for msg in FixtureChecker.msgs
        ) and any(
            self.linter.is_message_enabled(msg)
            for msg in ("unused-import", "unused-argument", "redefined-outer-name")
        )

    def visit_module(self, node: Module) -> None:
        if self._collect_fixtures:
            FixtureChecker.reset_fixtures()
            self._pending_module = node
        super().visit_module(node)

    def visit_functiondef(self, node: FunctionDef) -> None:
        if self._collect_fixtures:
            FixtureChecker.collect_function_fixtures(node)
        super().visit_functiondef(node)

    def close(self) -> None:
        super().close()
        if self._collect_fixtures:
            FixtureChecker.reset_fixtures()
            self._pending_module = None
            self._collect_fixtures = False

    # pylint: disable=protected-access
    # this class needs to access the fixture checker registries

    @property
    def _fixtures(self) -> FixtureDict:
        # Collection imports the module. Only do it if a warning might involve a fixture.
        if self._pending_module is not None:
            module, self._pending_module = self._pending_module, None
            FixtureChecker.collect_module_fixtures(module)
        return FixtureChecker._pytest_fixtures

    def add_message(  # pylint: disable=too-many-positional-arguments # Original Signature
        self,
        msgid: str,
        line: int | None = None,
        node: NodeNG | None = None,
        args: Any = None,
        # pylint 4.1.3 accepts the deprecated None, we keep rejecting it
        # TODO: remove the type: ignore once we require pylint >= 5, which rejects None again
        confidence: Confidence = UNDEFINED,  # type: ignore[override,unused-ignore]
        col_offset: int | None = None,
        end_lineno: int | None = None,
        end_col_offset: int | None = None,
    ) -> None:
        """
        - intercept and discard unwanted warning messages
        """
        # check W0611 unused-import
        if msgid == "unused-import":
            # actual attribute name is not passed as arg so...dirty hack
            # message is usually in the form of '%s imported from %s (as %)'
            message_tokens = args.split()
            fixture_name = message_tokens[0]

            # ignoring 'import %s' message
            if message_tokens[0] == "import" and len(message_tokens) == 2:
                pass

            # fixture is defined in other modules and being imported to
            # conftest for pytest magic
            elif (
                node
                and isinstance(node.parent, Module)
                and node.parent.name.split(".")[-1] == "conftest"
                and fixture_name in self._fixtures
            ):
                return

            # imported fixture is referenced in test/fixture func
            elif (
                fixture_name in FixtureChecker._invoked_with_func_args
                and fixture_name in self._fixtures
            ):
                if _is_same_module(
                    fixtures=self._fixtures,
                    import_node=node,
                    fixture_name=fixture_name,
                ):
                    return

            # fixture is referenced in @pytest.mark.usefixtures
            elif (
                fixture_name in FixtureChecker._invoked_with_usefixtures
                and fixture_name in self._fixtures
            ):
                if _is_same_module(
                    fixtures=self._fixtures,
                    import_node=node,
                    fixture_name=fixture_name,
                ):
                    return

        # check W0613 unused-argument
        if (
            msgid == "unused-argument"
            and node
            and _can_use_fixture(node.parent.parent)
            and isinstance(node.parent, Arguments)
        ):
            if node.name in self._fixtures:
                # argument is used as a fixture
                return

            fixnames = (arg.name for arg in node.parent.args if arg.name in self._fixtures)
            for fixname in fixnames:
                if node.name in self._fixtures[fixname][0].argnames:
                    # argument is used by a fixture
                    return

        # check W0621 redefined-outer-name
        if (
            msgid == "redefined-outer-name"
            and node
            and _can_use_fixture(node.parent.parent)
            and isinstance(node.parent, Arguments)
            and node.name in self._fixtures
        ):
            return

        super().add_message(
            msgid, line, node, args, confidence, col_offset, end_lineno, end_col_offset
        )
