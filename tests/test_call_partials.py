"""Tests for calls that ``functools.partial`` splits in two."""

from __future__ import annotations

import ast
import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.call_partials import whole_call
from hecate.call_refs import Made, Scope

if typ.TYPE_CHECKING:
    from pathlib import Path

_COROUTINES = """
import asyncio, contextlib
async def worker(): target()
async def other(): ...
"""
_PARTIALS = {
    "keyword-bound": (
        "await partial(asyncio.wait_for, timeout=1)(worker())",
        "evidenced",
    ),
    "other-first": ("await partial(asyncio.wait_for, other())(worker())", "unknown"),
    "nested-other-first": (
        "await partial(partial(asyncio.wait_for, other()), timeout=1)(worker())",
        "unknown",
    ),
    "bound-first": ("await partial(asyncio.wait_for, worker())(1)", "evidenced"),
    "bound-by-name": ("await partial(asyncio.wait_for, fut=worker())()", "evidenced"),
    "name-overridden": (
        "await partial(asyncio.wait_for, fut=worker())(fut=other())",
        "unknown",
    ),
    "overridden-by-literal": (
        "await partial(asyncio.wait_for, fut=worker())(**{'fut': other()})",
        "unknown",
    ),
    "supplied-by-literal": (
        "await partial(asyncio.wait_for, fut=other())(**{'fut': worker()})",
        "evidenced",
    ),
    "bound-by-literal": (
        "await partial(asyncio.wait_for, **{'fut': worker()})(timeout=1)",
        "evidenced",
    ),
    "bound-literal-overridden": (
        "await partial(asyncio.wait_for, **{'fut': worker()})(fut=other())",
        "unknown",
    ),
    "literal-for-another-name": (
        "await partial(asyncio.wait_for, fut=worker())(**{'timeout': 1})",
        "evidenced",
    ),
    "mapping-may-override": (
        "await partial(asyncio.wait_for, fut=worker())(**x)",
        "unknown",
    ),
    "computed-key-may-override": (
        "await partial(asyncio.wait_for, fut=worker())(**{x: other()})",
        "unknown",
    ),
    "nested-mapping-may-override": (
        "await partial(asyncio.wait_for, fut=worker())(**{'timeout': 1, **x})",
        "unknown",
    ),
    "repeated-key": (
        "await asyncio.wait_for(**{'fut': worker(), 'fut': other()})",
        "unknown",
    ),
    "outer-mapping-may-override": (
        "await partial(partial(asyncio.wait_for, fut=worker()), **x)()",
        "unknown",
    ),
    "mapping-leaves-positions": (
        "await partial(asyncio.wait_for, worker())(**x)",
        "evidenced",
    ),
    "variadic-later": ("await partial(asyncio.gather, other())(worker())", "evidenced"),
    "variadic-bound": ("await partial(asyncio.gather, worker())(other())", "evidenced"),
    "variadic-nested": (
        "await partial(partial(asyncio.gather, worker()), other())()",
        "evidenced",
    ),
    "held-partial": (
        "go = partial(asyncio.gather, worker())\n    await go()",
        "evidenced",
    ),
    "held-argument": (
        "held = worker()\n    await partial(asyncio.gather, held)()",
        "evidenced",
    ),
    "never-invoked": ("go = partial(asyncio.gather, worker())", "unknown"),
    "not-awaited": ("partial(asyncio.wait_for, worker())(1)", "unknown"),
    "from-another-function": (
        (
            "go = partial(asyncio.gather, worker())\n"
            "    async def inner(): await go()\n    await inner()"
        ),
        "unknown",
    ),
    "from-the-module": ("await shared()", "unknown"),
}


@pytest.mark.parametrize("case", _PARTIALS.values(), ids=_PARTIALS)
def test_partial_stands_for_the_whole_call(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """Bound arguments come first, and run when the partial is invoked."""
    body, expected = case
    source = (
        f"from functools import partial\n{_COROUTINES}"
        "shared = partial(asyncio.gather, worker())\n"
        f"async def run(x):\n    {body}\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


def test_whole_call_keeps_every_mapping() -> None:
    """A later mapping does not replace one that the partial binds."""
    partial = ast.parse("partial(call, a=1, **first)", mode="eval").body
    node = ast.parse("held(**{'a': 2}, **second)", mode="eval").body
    assert isinstance(partial, ast.Call), "the source is a call"
    assert isinstance(node, ast.Call), "the source is a call"
    whole, bound = whole_call(node, Made("call", partial, Scope("app")))
    assert ast.unparse(whole) == "held(**first, a=2, **second)", "order and values"
    assert len(bound) == 1, "only the first mapping is still bound"


@pytest.mark.parametrize("bound", ["", ", 1"])
def test_partial_exit_still_ends_the_program(tmp_path: Path, bound: str) -> None:
    """A bound argument does not change that ``sys.exit`` never returns."""
    source = (
        f"def run(x):\n    leave = functools.partial(sys.exit{bound})\n"
        "    leave()\n    target()\n"
    )
    assert call_outcome(tmp_path, source) == "missing", source
