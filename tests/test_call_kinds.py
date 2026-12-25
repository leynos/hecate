"""Check how a function is classified, and which uses run its body."""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import analyse

from hecate.call_kinds import FunctionKind, Kind, kind_of
from hecate.call_resolution import Resolver
from hecate.call_sites import Use

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.call_sites import Certainty

_HEADER = "import contextlib\nimport functools\nfrom other import wrap\n"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def f(): ...", FunctionKind(Kind.FUNCTION, is_transparent=True)),
        ("async def f(): ...", FunctionKind(Kind.COROUTINE, is_transparent=True)),
        ("def f(): yield", FunctionKind(Kind.GENERATOR, is_transparent=True)),
        ("async def f(): yield", FunctionKind(Kind.GENERATOR, is_transparent=True)),
        (
            "def f():\n    def inner(): yield",
            FunctionKind(Kind.FUNCTION, is_transparent=True),
        ),
        (
            "@contextlib.contextmanager\ndef f(): yield",
            FunctionKind(Kind.CONTEXT, is_transparent=True),
        ),
        (
            "@contextlib.asynccontextmanager\nasync def f(): yield",
            FunctionKind(Kind.ASYNC_CONTEXT, is_transparent=True),
        ),
        (
            "@functools.lru_cache(maxsize=1)\ndef f(): ...",
            FunctionKind(Kind.FUNCTION, is_transparent=True),
        ),
        ("@wrap\ndef f(): ...", FunctionKind(Kind.FUNCTION, is_transparent=False)),
        (
            "@wrap\n@contextlib.contextmanager\ndef f(): yield",
            FunctionKind(Kind.CONTEXT, is_transparent=False),
        ),
    ],
)
def test_definition_decides_the_kind(
    tmp_path: Path, source: str, expected: FunctionKind
) -> None:
    """The body, ``async`` and the decorators settle the kind together."""
    program = analyse(tmp_path, _HEADER + source + "\n")
    resolver = Resolver(program.index, program.origins)
    assert kind_of(program.index.functions["app.f"], resolver) == expected, source


@pytest.mark.parametrize(
    ("kind", "running"),
    [
        (Kind.COROUTINE, {Use.AWAIT, Use.SCHEDULE}),
        (Kind.GENERATOR, {Use.ITERATE, Use.EXHAUST}),
        (Kind.CONTEXT, {Use.ENTER, Use.EXIT}),
        (Kind.ASYNC_CONTEXT, {Use.ENTER_ASYNC, Use.EXIT_ASYNC}),
        (Kind.FUNCTION, {*Use} - {Use.REFER}),
    ],
)
def test_only_the_matching_use_runs_the_body(kind: Kind, running: set[Use]) -> None:
    """Naming or passing on a function leaves doubt, and other uses run nothing."""
    expected: dict[Use, Certainty] = dict.fromkeys(Use)
    expected |= {Use.REFER: False, Use.FORWARD: False}
    expected |= dict.fromkeys(running, True)
    settled = FunctionKind(kind, is_transparent=True)
    assert {use: settled.runs(use) for use in Use} == expected, kind


def test_an_unknown_decorator_leaves_doubt() -> None:
    """A wrapper could run the body, or replace it."""
    wrapped = FunctionKind(Kind.COROUTINE, is_transparent=False)
    assert wrapped.runs(Use.AWAIT) is False, "the wrapper may await something else"
    assert wrapped.runs(Use.CALL) is None, "a call still only makes the coroutine"


@pytest.mark.parametrize("kind", Kind)
def test_only_a_body_with_a_yield_suspends(kind: Kind) -> None:
    """Functions and coroutines run to their end once started."""
    found = FunctionKind(kind, is_transparent=True).is_suspending
    assert found is (kind not in {Kind.FUNCTION, Kind.COROUTINE}), kind
