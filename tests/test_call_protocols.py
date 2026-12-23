"""Check what a class must define before ``with`` can enter it.

Python looks up both the entry and the exit method first, and raises
``TypeError`` when either is absent. It calls the special methods itself, so an
``async def`` in place of a plain method only creates a coroutine.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.obligations import Action

if typ.TYPE_CHECKING:
    from pathlib import Path

_ENTER = "def __enter__(self): ..."
_EXIT = "def __exit__(self, *_): ..."
_AENTER = "async def __aenter__(self): ..."
_AEXIT = "async def __aexit__(self, *_): ..."

type _Case = tuple[str, str, str, str]

#: A base list and a body, with the outcome for ``with`` and ``async with``.
_CLASSES = {
    "neither": ("", "...", ("missing", "missing")),
    "sync": ("", f"{_ENTER}\n    {_EXIT}", ("evidenced", "missing")),
    "async": ("", f"{_AENTER}\n    {_AEXIT}", ("missing", "evidenced")),
    "no-exit": ("", _ENTER, ("missing", "missing")),
    "no-entry": ("", _EXIT, ("missing", "missing")),
    "no-async-exit": ("", _AENTER, ("missing", "missing")),
    "mixed": ("", f"{_ENTER}\n    {_AEXIT}", ("missing", "missing")),
    "outside-base": ("(sys.Base)", "...", ("unknown", "unknown")),
    "outside-base-exit": ("(sys.Base)", _EXIT, ("unknown", "unknown")),
    "abstract-base": (
        "(contextlib.AbstractContextManager)",
        _EXIT,
        ("evidenced", "unknown"),
    ),
    "abstract-async-base": (
        "(contextlib.AbstractAsyncContextManager)",
        _AEXIT,
        ("unknown", "evidenced"),
    ),
    "assigned": ("", f"{_EXIT}\n    __enter__ = quiet", ("unknown", "missing")),
    "metaclass": ("(metaclass=sys.Meta)", "...", ("unknown", "unknown")),
}
_CASES = [
    pytest.param((word, base, body, outcome), id=f"{name}-{word}")
    for name, (base, body, outcomes) in _CLASSES.items()
    for word, outcome in zip(("with", "async with"), outcomes, strict=True)
]


def _define(name: str, base: str, body: str) -> str:
    """Return the definition of one manager."""
    return f"import contextlib\nclass {name}{base}:\n    {body}\n"


def _run(word: str, manager: str, inside: str) -> str:
    """Return an entry point that enters one manager."""
    word = word.removesuffix("with")
    return f"{word}def run(x):\n    {word}with {manager}():\n        {inside}\n"


@pytest.mark.parametrize("case", _CASES)
def test_entry_needs_both_methods(tmp_path: Path, case: _Case) -> None:
    """An ``enter`` obligation needs a class that the statement accepts."""
    word, base, body, expected = case
    source = _define("target", base, body) + _run(word, "target", "...")
    assert call_outcome(tmp_path, source, Action.ENTER) == expected, source


@pytest.mark.parametrize("case", _CASES)
def test_body_needs_a_statement_that_can_succeed(tmp_path: Path, case: _Case) -> None:
    """The body does not run if the statement certainly raises."""
    word, base, body, entry = case
    source = _define("Service", base, body) + _run(word, "Service", "target()")
    expected = "missing" if entry == "missing" else "evidenced"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("method", "use"),
    [
        ("__new__", "Service()"),
        ("__init__", "Service()"),
        ("__enter__", "with Service(): ..."),
        ("__exit__", "with Service(): ..."),
    ],
)
@pytest.mark.parametrize("form", ["async def", "generator"])
def test_implicit_call_does_not_run_a_deferred_body(
    tmp_path: Path, method: str, use: str, form: str
) -> None:
    """Python calls these methods and neither awaits nor iterates the result."""
    keyword, body = ("async def", "target()")
    if form == "generator":
        keyword, body = ("def", "target(); yield")
    methods = {"__enter__": _ENTER, "__exit__": _EXIT} | {
        method: f"{keyword} {method}(self, *_): {body}"
    }
    lines = "\n    ".join(methods.values())
    source = f"class Service:\n    {lines}\ndef run(x):\n    {use}\n"
    assert call_outcome(tmp_path, source) == "missing", source


def test_coroutine_allocator_does_not_make_an_instance(tmp_path: Path) -> None:
    """``__init__`` cannot run on the coroutine that a call returns."""
    source = (
        "class Service:\n    async def __new__(cls): return object.__new__(cls)\n"
        "    def __init__(self): target()\ndef run(x):\n    Service()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source
