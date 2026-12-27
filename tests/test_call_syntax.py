"""Check the parts of a call or definition that Python evaluates."""

from __future__ import annotations

import ast

import pytest

from hecate.call_sites import Use
from hecate.call_syntax import (
    annotation_parts,
    argument_uses,
    computed_parts,
)
from hecate.known_callables import first_argument_use
from hecate.scope_names import defaults, returned_values


def _expression(source: str) -> ast.expr:
    """Parse one expression."""
    return ast.parse(source, mode="eval").body


@pytest.mark.parametrize(
    ("name", "use", "expected"),
    [
        ("builtins.list", Use.CALL, Use.ITERATE),
        ("asyncio.run", Use.CALL, Use.AWAIT),
        ("asyncio.create_task", Use.CALL, Use.SCHEDULE),
        ("asyncio.gather", Use.CALL, Use.SCHEDULE),
        ("asyncio.gather", Use.AWAIT, Use.AWAIT),
        ("asyncio.wait_for", Use.AWAIT, Use.AWAIT),
        ("asyncio.wait_for", Use.CALL, Use.FORWARD),
        ("builtins.print", Use.CALL, Use.FORWARD),
    ],
)
def test_known_callable_decides_the_use(name: str, use: Use, expected: Use) -> None:
    """Some functions run their argument only when their own result is awaited."""
    assert first_argument_use({name}, use) is expected, (name, use)


@pytest.mark.parametrize(
    ("names", "use"),
    [
        ({"asyncio.run", "asyncio.gather"}, Use.CALL),
        ({"asyncio.create_task", "asyncio.wait_for"}, Use.AWAIT),
        ({"builtins.list", "builtins.print"}, Use.CALL),
        (set(), Use.CALL),
    ],
)
def test_callables_that_disagree_only_receive_the_argument(
    names: set[str], use: Use
) -> None:
    """The answer cannot depend on which name comes first."""
    assert first_argument_use(names, use) is Use.FORWARD, (names, use)


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        ("asyncio.run", "a, b", [("a", Use.AWAIT), ("b", Use.FORWARD)]),
        ("asyncio.gather", "a, b", [("a", Use.SCHEDULE), ("b", Use.SCHEDULE)]),
        ("asyncio.run", "main=a, debug=b", [("a", Use.AWAIT), ("b", Use.FORWARD)]),
        ("builtins.isinstance", "a, T", [("a", Use.FORWARD)]),
        (
            "builtins.isinstance",
            "a, f()",
            [("a", Use.FORWARD), ("f()", Use.FORWARD)],
        ),
    ],
)
def test_each_argument_has_its_own_use(
    name: str, arguments: str, expected: list[tuple[str, Use]]
) -> None:
    """Only the argument that a function runs is more than passed on."""
    call = _expression(f"f({arguments})")
    assert isinstance(call, ast.Call), arguments
    found = [
        (ast.unparse(argument), use)
        for argument, use in argument_uses(call, {name}, Use.CALL)
    ]
    assert found == expected, arguments


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("T", []),
        ("module.T", []),
        ("T | None", ["None"]),
        ("(T, f())", ["f()"]),
        ("f().T", ["f()"]),
    ],
)
def test_naming_a_type_computes_nothing(source: str, expected: list[str]) -> None:
    """A class that is only named there is not called."""
    parts = computed_parts([None, _expression(source)])
    assert [ast.unparse(part) for part in parts] == expected, source


def test_definition_evaluates_defaults_and_annotations() -> None:
    """A keyword-only parameter without a default contributes nothing."""
    (node,) = ast.parse("def f(a: g(), b=1, *, c, d=h()) -> k(): ...").body
    assert isinstance(node, ast.FunctionDef), "the program holds one function"
    assert [ast.unparse(item) for item in defaults(node.args)] == ["1", "h()"], (
        "defaults must come in source order"
    )
    assert [ast.unparse(item) for item in annotation_parts(node)] == ["g()", "k()"], (
        "the return annotation must follow the parameters"
    )


def test_returned_values_belong_to_one_function() -> None:
    """A nested function returns to its own caller."""
    source = "if a: return\ndef f(): return 1\nfor b in c: return b"
    body = ast.parse(source).body
    found = [value and ast.unparse(value) for value in returned_values(body)]
    assert found == [None, "b"], "a bare return gives None"
