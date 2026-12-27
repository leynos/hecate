"""Test which calls and match guards let control continue."""

from __future__ import annotations

import textwrap
import typing as typ

import pytest

from tests.call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path


_HELPERS = """
import contextlib
def abort():
    raise RuntimeError
def chain():
    abort()
def maybe(x):
    if x:
        raise RuntimeError
def again(x):
    if x:
        return
    again(x)
def ping():
    pong()
def pong():
    ping()
def endless():
    while True: ...
def blocked():
    try:
        return
    finally:
        raise RuntimeError
def cleaned():
    try:
        return
    finally:
        print()
def stuck():
    while True:
        try:
            break
        finally:
            abort()
def recovers():
    try:
        abort()
    finally:
        return
async def fail():
    raise RuntimeError
def items():
    yield 1
    raise RuntimeError
class Base:
    def hook(self):
        raise NotImplementedError
"""


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("abort()\ntarget()", "missing"),
        ("chain()\ntarget()", "missing"),
        ("ping()\ntarget()", "missing"),
        ("endless()\ntarget()", "missing"),
        ("y = abort()\ntarget()", "missing"),
        ("print(abort(), target())", "missing"),
        ("if x:\n    abort()\nelse:\n    sys.exit()\ntarget()", "missing"),
        ("abort() if x else chain()\ntarget()", "missing"),
        ("await fail()\ntarget()", "missing"),
        ("blocked()\ntarget()", "missing"),
        ("stuck()\ntarget()", "missing"),
        ("cleaned()\ntarget()", "evidenced"),
        ("recovers()\ntarget()", "evidenced"),
        ("x[target()] = abort()", "missing"),
        ("x[abort()] = target()", "evidenced"),
        ("x[abort()] = x[target()] = 1", "missing"),
        ("x[target()] += abort()", "evidenced"),
        ("{1: abort(), target(): 2}", "missing"),
        ("{target(): abort()}", "evidenced"),
        ("1 < x < abort()\ntarget()", "evidenced"),
        ("try:\n    endless()\nfinally:\n    target()", "missing"),
        ("try:\n    ping()\nfinally:\n    target()", "missing"),
        ("try:\n    while True: ...\nfinally:\n    target()", "missing"),
        ("try:\n    while True: ...\nexcept E:\n    target()", "missing"),
        ("with contextlib.suppress(E):\n    endless()\ntarget()", "missing"),
        ("try:\n    while True: x()\nfinally:\n    target()", "evidenced"),
        ("try:\n    while True: x()\nexcept E:\n    target()", "evidenced"),
        ("with contextlib.suppress(E):\n    x()\ntarget()", "evidenced"),
        ("try:\n    return\nfinally:\n    target()", "evidenced"),
        ("try:\n    raise E\nfinally:\n    target()", "evidenced"),
        (
            ("for y in x:\n    try:\n        continue\n    finally:\n        target()"),
            "evidenced",
        ),
        ("with contextlib.suppress(E), abort(): ...\ntarget()", "evidenced"),
        ("with abort(), contextlib.suppress(E): ...\ntarget()", "missing"),
        ("with contextlib.suppress(E) as x[abort()]: ...\ntarget()", "evidenced"),
        ("with x as y[abort()], contextlib.suppress(E): ...\ntarget()", "missing"),
        ("for y in (1,): abort()\ntarget()", "missing"),
        ("for y in (1,): continue\ntarget()", "evidenced"),
        ("for y in (1,): break\nelse:\n    target()", "missing"),
        ("[abort() for y in (1,)]\ntarget()", "missing"),
        ("[abort() for y in (1,) if x]\ntarget()", "evidenced"),
        ("[abort() for y in (1,) for z in x]\ntarget()", "evidenced"),
        ("class A:\n    abort()\ntarget()", "unknown"),
        ("if x:\n    stop = abort\nstop()\ntarget()", "unknown"),
        ("target()\nabort()", "evidenced"),
        ("maybe(x)\ntarget()", "evidenced"),
        ("again(x)\ntarget()", "evidenced"),
        ("x and abort()\ntarget()", "evidenced"),
        ("[abort() for y in x]\ntarget()", "evidenced"),
        ("f = lambda: abort()\ntarget()", "evidenced"),
        ("fail()\ntarget()", "evidenced"),
        ("for y in items():\n    target()", "evidenced"),
        ("try:\n    abort()\nexcept RuntimeError:\n    target()", "evidenced"),
        ("try:\n    abort()\nfinally:\n    target()", "evidenced"),
        ("Base().hook()\ntarget()", "unknown"),
    ],
)
def test_call_that_cannot_return_ends_the_path(
    tmp_path: Path, body: str, expected: str
) -> None:
    """Nothing after a helper runs unless control can come back from it."""
    source = f"{_HELPERS}async def run(x):\n{textwrap.indent(body, '    ')}\n"
    assert call_outcome(tmp_path, source) == expected, body


@pytest.mark.parametrize(
    ("subject", "case", "expected"),
    [
        ("True", "False if target()", "missing"),
        ("True", "True if target()", "evidenced"),
        ("1", "2 | 3 if target()", "missing"),
        ("1", "1 | 2 if target()", "evidenced"),
        ("None", "None as y if target()", "evidenced"),
        ("x", "1 if target()", "evidenced"),
        ("x", "[y] if target()", "evidenced"),
    ],
)
def test_guard_runs_only_if_its_pattern_can_match(
    tmp_path: Path, subject: str, case: str, expected: str
) -> None:
    """Python skips the guard of a pattern that does not match."""
    body = f"    match {subject}:\n        case {case}: ..."
    assert call_outcome(tmp_path, f"def run(x):\n{body}\n") == expected, body
