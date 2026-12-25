"""Check that a result held in a name is followed to where it is used.

Calling a coroutine function or a context manager runs nothing. The analysis
waits for the use, so it must notice every way for a name to reach one.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_CLASSES = """
class Worker:
    def __enter__(self): ...
    def __exit__(self, *_): target()
    def serve(self):
        with self: ...
class Quiet:
    def __enter__(self): ...
    def __exit__(self, *_): ...
async def work(): target()
async def rest(): ...
shared = Worker()
"""


@pytest.mark.parametrize(
    "body",
    [
        "held = Worker() if x else Quiet()\n    with held: ...",
        "held = x or Worker()\n    with held: ...",
        "held = x and Worker()\n    with held: ...",
        "held = Quiet()\n    if x: held = Worker()\n    with held: ...",
        "first = Worker()\n    held = first\n    with held: ...",
        "(held := Worker() if x else Quiet())\n    with held: ...",
        "x = Worker()\n    with x: ...",
        "with shared: ...",
        "Worker().serve()",
        "held = work() if x else rest()\n    await held",
        "first = work()\n    held = first\n    await held",
        "def leave():\n        with held: ...\n    held = x or Worker()\n    leave()",
    ],
)
def test_undecided_name_leaves_doubt(tmp_path: Path, body: str) -> None:
    """The name could hold the value that runs the target."""
    source = f"{_CLASSES}async def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == "unknown", body


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("held = Worker()\n    with held: ...", "evidenced"),
        ("held = work()\n    await held", "evidenced"),
        (
            "held = Worker()\n    def leave():\n        with held: ...\n    leave()",
            "evidenced",
        ),
        ("held = Worker()", "missing"),
        ("held = work()", "missing"),
        ("held = Quiet() if x else Quiet()\n    with held: ...", "missing"),
    ],
)
def test_known_name_is_followed(tmp_path: Path, body: str, expected: str) -> None:
    """One assignment identifies the value, and holding it runs nothing."""
    source = f"{_CLASSES}async def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == expected, body


_RUNNERS = """
import asyncio, functools
async def worker(): target()
async def rest(): ...
async def forever():
    while True: ...
def endless():
    while True: yield
def fails(): raise OSError; yield
"""
_WORKERS = {
    "waits": ("asyncio.wait_for(worker(), timeout=None)", "evidenced"),
    "waits-forever": ("asyncio.wait_for(forever(), None)", "missing"),
    "gathers": ("asyncio.gather(rest(), worker())", "evidenced"),
    "gathers-forever": ("asyncio.gather(rest(), forever())", "missing"),
    "shields-forever": ("asyncio.shield(forever())", "missing"),
    "nested": (
        "asyncio.wait_for(asyncio.wait_for(forever(), 1), 1)",
        "missing",
    ),
    "partial": (
        "functools.partial(asyncio.wait_for, forever())(1)",
        "missing",
    ),
    "returns": ("asyncio.wait_for(rest(), 1)", "evidenced"),
    "unidentified": ("x(forever())", "evidenced"),
}


@pytest.mark.parametrize("form", ["await {}", "held = {}\n    await held"])
@pytest.mark.parametrize("case", _WORKERS.values(), ids=_WORKERS)
def test_held_call_runs_its_arguments_like_an_inline_one(
    tmp_path: Path, form: str, case: tuple[str, str]
) -> None:
    """What follows the await is reached only if every worker returns."""
    call, expected = case
    body = form.format(call)
    source = f"{_RUNNERS}async def run(x):\n    {body}\n    target()\n"
    assert call_outcome(tmp_path, source) == expected, body


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("held = asyncio.wait_for(worker(), 1)\n    await held", "evidenced"),
        # Nothing here shows that the wait never starts.
        ("held = asyncio.wait_for(worker(), 1)", "unknown"),
        (
            "first = worker()\n    held = asyncio.wait_for(first, 1)\n    await held",
            "evidenced",
        ),
        ("if x: held = asyncio.wait_for(worker(), 1)\n    await held", "unknown"),
        (
            (
                "held = asyncio.wait_for(worker(), 1)\n"
                "    async def later(): await held\n"
                "    await later()"
            ),
            "unknown",
        ),
        # Neither name can have a value here, so nothing runs.
        ("held = asyncio.wait_for(held, 1)\n    await held", "missing"),
    ],
)
def test_held_runner_runs_its_worker_once_awaited(
    tmp_path: Path, body: str, expected: str
) -> None:
    """Holding ``wait_for`` runs nothing, and awaiting it runs its argument."""
    source = f"{_RUNNERS}async def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == expected, body


def test_held_worker_keeps_the_names_of_its_own_scope(tmp_path: Path) -> None:
    """An inner name does not replace the one that the argument used."""
    source = (
        f"{_RUNNERS}"
        "async def run(x):\n"
        "    first = worker()\n"
        "    held = asyncio.wait_for(first, 1)\n"
        "    async def later():\n"
        "        first = rest()\n"
        "        await held\n"
        "    await later()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


def test_using_a_held_list_does_not_iterate_again(tmp_path: Path) -> None:
    """The generator raised while the list was made, not when it is read."""
    source = (
        f"{_RUNNERS}def run(x):\n"
        "    held = list(fails())\n"
        "    try:\n        held\n    except OSError:\n        target()\n"
    )
    assert call_outcome(tmp_path, source) == "missing", source


@pytest.mark.parametrize("form", ["await {}", "held = {}\n    await held"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("asyncio.wait_for(worker(), stops()) if x else rest()", "missing"),
        ("x or asyncio.wait_for(worker(), stops())", "missing"),
        ("asyncio.wait_for(worker(), 1) if x else rest()", "evidenced"),
        ("asyncio.wait_for(worker(), 1) if x else stops()", "evidenced"),
    ],
)
def test_worker_of_an_arm_that_raises_never_runs(
    tmp_path: Path, form: str, value: str, expected: str
) -> None:
    """Nothing can await a value if making it raised."""
    body = form.format(f"asyncio.shield({value})")
    source = f"{_RUNNERS}def stops(): raise OSError\nasync def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == expected, body
