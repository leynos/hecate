"""Check how much of a generator each consumer runs.

A generator stops at every ``yield`` until its consumer asks for another item.
Each case is one small program, in which only the generator calls ``target``.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_FIRST = "def items():\n    target()\n    yield 1\n"
_LATER = "def items():\n    yield 1\n    target()\n"
_LOOP = "def run(x):\n    for item in items():\n        {}\n"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("break", "missing"),
        ("return", "missing"),
        ("raise ValueError", "missing"),
        ("while True: pass", "missing"),
        ("x()", "evidenced"),
        ("continue", "evidenced"),
        ("if x: break", "evidenced"),
    ],
)
def test_loop_must_ask_for_another_item(
    tmp_path: Path, body: str, expected: str
) -> None:
    """Code after a ``yield`` runs only when the loop goes on."""
    source = _LATER + _LOOP.format(body)
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize("body", ["break", "while True: pass", "x()"])
def test_first_item_needs_no_more_than_the_loop(tmp_path: Path, body: str) -> None:
    """Code before the first ``yield`` runs whatever the loop does next."""
    assert call_outcome(tmp_path, _FIRST + _LOOP.format(body)) == "evidenced", body


@pytest.mark.parametrize(
    ("consumer", "expected"),
    [
        ("list(items())", "evidenced"),
        ("[item for item in items()]", "evidenced"),
        ("[item for item in items() if x]", "evidenced"),
        ("[item for item in items() if False]", "evidenced"),
        ("[item for _ in x for item in items()]", "evidenced"),
        ("sum(item for item in items())", "evidenced"),
        ("yield from items()", "missing"),
        ("(item for item in items())", "unknown"),
        ("next(items())", "unknown"),
        ("items()", "missing"),
    ],
)
def test_expression_runs_the_whole_generator(
    tmp_path: Path, consumer: str, expected: str
) -> None:
    """A consumer that takes every item runs the generator to its end."""
    source = f"{_LATER}def run(x):\n    {consumer}\n"
    if consumer.startswith("yield"):
        source += "def later(): ...\n"
        expected = "evidenced"
    assert call_outcome(tmp_path, source) == expected, source


def test_delegated_generator_waits_for_the_outer_consumer(tmp_path: Path) -> None:
    """``yield from`` stops wherever the inner generator does."""
    outer = "def outer():\n    yield from items()\n"
    loop = _LOOP.replace("items()", "outer()")
    source = _LATER + outer + loop.format("break")
    assert call_outcome(tmp_path, source) == "missing", source
    (tmp_path / "second").mkdir()
    source = _LATER + outer + loop.format("x()")
    assert call_outcome(tmp_path / "second", source) == "evidenced", source


@pytest.mark.parametrize(
    ("generator", "expected"),
    [
        ("def items():\n    raise ValueError\n    yield\n", "missing"),
        ("def items():\n    while True: pass\n    yield\n", "missing"),
        ("def items():\n    yield\n", "evidenced"),
        ("def items():\n    return\n    yield\n", "evidenced"),
        ("def items():\n    if x: return\n    yield\n", "evidenced"),
    ],
    ids=["raises", "endless", "yields", "empty", "maybe-empty"],
)
def test_code_after_the_loop_needs_the_generator_to_end(
    tmp_path: Path, generator: str, expected: str
) -> None:
    """A generator that never gets to its first item ends the path."""
    source = generator + _LOOP.format("...") + "    target()\n"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("clauses", "body", "expected"),
    [
        ("for item in items()", "break", "missing"),
        ("for item in items() if x", "break", "evidenced"),
        ("for item in items() for _ in x", "break", "evidenced"),
        ("for item in items()", "x()", "evidenced"),
    ],
    ids=["one-item", "rejected-item", "no-inner-item", "every-item"],
)
def test_generator_expression_skips_items_unasked(
    tmp_path: Path, clauses: str, body: str, expected: str
) -> None:
    """A rejected item leads straight to the next one."""
    source = _LATER + _LOOP.replace("items()", f"(item {clauses})").format(body)
    assert call_outcome(tmp_path, source) == expected, source


def test_endless_inner_generator_needs_an_outer_item(tmp_path: Path) -> None:
    """Later code is still reachable when the outer iterable is empty."""
    source = (
        "def items():\n    while True: pass\n    yield\n"
        "def run(x):\n    [0 for _ in x for _ in items()]\n    target()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


@pytest.mark.parametrize(
    ("inner", "expected"),
    [
        ("yield 1", "missing"),
        ("return\n    yield 1", "evidenced"),
        ("if sys.argv: yield 1", "evidenced"),
        ("yield from sys.argv", "unknown"),
        ("yield from []", "evidenced"),
        ("yield from [1]", "missing"),
    ],
)
def test_delegation_suspends_only_for_an_item(
    tmp_path: Path, inner: str, expected: str
) -> None:
    """``yield from`` goes straight on when the inner generator is empty."""
    # An undecided branch is a path of its own, as it is without delegation.
    source = (
        f"def inner():\n    {inner}\n"
        "def outer():\n    yield from inner()\n    target()\n"
        "def run(x):\n    for item in outer():\n        break\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    "first", ["yield from sys.argv", "if sys.argv: yield 1"], ids=["from", "branch"]
)
def test_exhausting_runs_what_may_follow_no_item(tmp_path: Path, first: str) -> None:
    """Code that runs with or without an item certainly runs in the end."""
    source = (
        f"def items():\n    {first}\n    target()\ndef run(x):\n    list(items())\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


def test_deferred_expression_may_iterate_a_scanned_call(tmp_path: Path) -> None:
    """A generator expression that is only held iterates nothing yet."""
    held = "held = (item for item in items() if item)"
    source = f"{_LATER}def run(x):\n    {held}\n    x(held)\n"
    assert call_outcome(tmp_path, source) == "unknown", source
