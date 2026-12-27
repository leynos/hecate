"""Tests for the order in which a call evaluates arguments and uses them.

Python evaluates every argument before the callee receives any of them.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.obligations import Action

if typ.TYPE_CHECKING:
    from pathlib import Path

_PROGRAM = """
import asyncio
from functools import partial
async def target(): ...
async def other(): ...
async def forever():
    while True: await asyncio.sleep(1)
def stop(): raise RuntimeError
def limit(): return 1
def maybe(x):
    if x: raise RuntimeError
def items(): yield 1
"""
#: Each body with the outcome for calling ``target`` and for awaiting it.
_BODIES = {
    "literal-mapping-stops": (
        "await asyncio.wait_for(**{'fut': target(), 'timeout': stop()})",
        ("evidenced", "missing"),
    ),
    "keyword-stops": (
        "await asyncio.wait_for(target(), timeout=stop())",
        ("evidenced", "missing"),
    ),
    "position-stops": (
        "await asyncio.wait_for(target(), stop())",
        ("evidenced", "missing"),
    ),
    "may-stop": (
        "await asyncio.wait_for(target(), maybe(x))",
        ("evidenced", "evidenced"),
    ),
    "earlier-stops": (
        "await asyncio.wait_for(stop(), target())",
        ("missing", "missing"),
    ),
    "exit-stops": (
        "await asyncio.wait_for(target(), sys.exit())",
        ("evidenced", "missing"),
    ),
    "nested-stops": (
        "await asyncio.wait_for(asyncio.shield(target()), stop())",
        ("evidenced", "missing"),
    ),
    "variadic-stops": (
        "await asyncio.gather(target(), stop())",
        ("evidenced", "missing"),
    ),
    "bound-then-stops": (
        "await partial(asyncio.wait_for, target())(stop())",
        ("evidenced", "unknown"),
    ),
    "held-then-stops": (
        "held = target()\n    await asyncio.wait_for(held, stop())",
        ("evidenced", "missing"),
    ),
    "named-then-stops": (
        "await asyncio.wait_for((held := target()), stop())",
        ("evidenced", "missing"),
    ),
    "all-return": (
        "await asyncio.wait_for(target(), limit())",
        ("evidenced", "evidenced"),
    ),
    "all-return-by-name": (
        "await asyncio.wait_for(**{'fut': target(), 'timeout': limit()})",
        ("evidenced", "evidenced"),
    ),
    "nested-all-return": (
        "await asyncio.wait_for(asyncio.shield(target()), limit())",
        ("evidenced", "evidenced"),
    ),
    "named-all-return": (
        "await asyncio.wait_for((held := target()), limit())",
        ("evidenced", "evidenced"),
    ),
    "chosen-all-return": (
        "await asyncio.wait_for(target() if x else target(), limit())",
        ("evidenced", "evidenced"),
    ),
    "first-true-all-return": (
        "await asyncio.wait_for(target() or other(), limit())",
        ("evidenced", "evidenced"),
    ),
    "outside-truth-is-unknown": (
        "await asyncio.wait_for(asyncio.wait_for(target(), 1) or other(), limit())",
        ("evidenced", "unknown"),
    ),
    "named-coroutine-is-true": (
        "await asyncio.wait_for((held := other()) or target(), limit())",
        ("missing", "missing"),
    ),
    "endless-neighbour": (
        "await asyncio.gather(forever(), target())",
        ("evidenced", "evidenced"),
    ),
    "endless-before-evaluation": (
        "await asyncio.wait_for(forever(), target())",
        ("evidenced", "unknown"),
    ),
    "after-endless-neighbour": (
        "await asyncio.gather(forever(), other())\n    await target()",
        ("missing", "missing"),
    ),
}


@pytest.mark.parametrize("action", [Action.CALL, Action.AWAIT])
@pytest.mark.parametrize("case", _BODIES.values(), ids=_BODIES)
def test_callee_uses_arguments_after_all_are_evaluated(
    tmp_path: Path, case: tuple[str, tuple[str, str]], action: Action
) -> None:
    """An argument that stops the call leaves the others made but not used."""
    body, (called, awaited) = case
    source = f"{_PROGRAM}async def run(x):\n    {body}\n"
    expected = called if action is Action.CALL else awaited
    assert call_outcome(tmp_path, source, action) == expected, source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("asyncio.wait_for(asyncio.shield(worker()), stop())", "evidenced"),
        ("asyncio.wait_for(asyncio.gather(worker()), stop())", "evidenced"),
        ("asyncio.wait_for(asyncio.create_task(worker()), stop())", "evidenced"),
        (
            "asyncio.wait_for(asyncio.shield(asyncio.wait_for(worker(), 1)), stop())",
            "evidenced",
        ),
        ("asyncio.wait_for(worker(), stop())", "missing"),
        ("asyncio.wait_for(asyncio.wait_for(worker(), 1), stop())", "missing"),
        ("asyncio.wait_for(asyncio.shield(worker(), stop()), 1)", "missing"),
    ],
)
def test_scheduling_happens_while_arguments_are_evaluated(
    tmp_path: Path, body: str, expected: str
) -> None:
    """A task runs even if the call that receives it never happens."""
    source = (
        "import asyncio\ndef target(): ...\nasync def worker(): target()\n"
        "def stop(): raise RuntimeError\n"
        f"async def run(x):\n    try: await {body}\n"
        "    except RuntimeError: await asyncio.sleep(0)\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("sum((target() for _ in [1]), limit())", "evidenced"),
        ("sum((target() for _ in [1]), stop())", "missing"),
        ("sum(((stop(), target()) for _ in [1]), limit())", "missing"),
        ("sum((1 for _ in target()), stop())", "evidenced"),
        ("sorted([target()], key=stop())", "evidenced"),
        ("sorted(lazy(), key=limit())", "evidenced"),
        ("sorted(lazy(), key=stop())", "missing"),
    ],
)
def test_consumer_iterates_after_all_arguments(
    tmp_path: Path, body: str, expected: str
) -> None:
    """A generator that nothing iterates never runs its body."""
    source = (
        "def stop(): raise RuntimeError\ndef limit(): return 1\n"
        f"def lazy(): yield target()\ndef run(x): {body}\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


def test_deeply_nested_calls_stay_cheap(tmp_path: Path) -> None:
    """The second step does not repeat the first one at every level."""
    depth = 60
    nested = "asyncio.wait_for(" * depth + "target()" + ", limit())" * depth
    source = f"{_PROGRAM}async def run(x): await {nested}\n"
    assert call_outcome(tmp_path, source, Action.AWAIT) == "evidenced", "depth 60"
