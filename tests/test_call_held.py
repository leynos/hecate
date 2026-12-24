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
