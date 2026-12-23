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
    "overridden-base": (
        "(contextlib.AbstractContextManager)",
        f"__enter__ = None\n    {_EXIT}",
        ("unknown", "unknown"),
    ),
    "overridden-async-base": (
        "(contextlib.AbstractAsyncContextManager)",
        f"__aenter__ = None\n    {_AEXIT}",
        ("unknown", "unknown"),
    ),
    "earlier-base": (
        "(sys.Base, contextlib.AbstractContextManager)",
        _EXIT,
        ("unknown", "unknown"),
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
    """The body runs exactly as surely as the statement can enter."""
    word, base, body, entry = case
    source = _define("Service", base, body) + _run(word, "Service", "target()")
    assert call_outcome(tmp_path, source) == entry, source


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


@pytest.mark.parametrize("prefix", ["", "async "], ids=["with", "async-with"])
def test_entry_method_shares_the_doubt_about_the_exit(
    tmp_path: Path, prefix: str
) -> None:
    """Python looks for the exit method before it runs the entry method."""
    name = "__aenter__" if prefix else "__enter__"
    source = (
        f"class Service(sys.Base):\n    {prefix}def {name}(self): target()\n"
        f"{_run(f'{prefix}with', 'Service', '...')}"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize("method", ["__new__", "__init__", "__enter__", "__exit__"])
@pytest.mark.parametrize(
    "definition",
    [
        "{0} = helper",
        "def {0}(self, *_): ...\n    {0} = helper",
        (
            "if sys.argv:\n        def {0}(self, *_): target()\n"
            "    else:\n        def {0}(self, *_): ..."
        ),
    ],
    ids=["assigned", "replaced", "branches"],
)
def test_replaced_method_is_not_ignored(
    tmp_path: Path, method: str, definition: str
) -> None:
    """A special method that is not one plain ``def`` could call anything."""
    methods = {"__enter__": _ENTER, "__exit__": _EXIT}
    lines = "\n    ".join((methods | {method: definition.format(method)}).values())
    source = (
        "def helper(*_): target()\n"
        f"class Service:\n    {lines}\ndef run(x):\n    with Service(): ...\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    "definition",
    ["__call__ = helper", "def __call__(self): ...\n    __call__ = helper"],
    ids=["assigned", "replaced"],
)
def test_replaced_call_method_is_not_ignored(tmp_path: Path, definition: str) -> None:
    """Calling an instance could run whatever replaced its method."""
    source = (
        "def helper(*_): target()\n"
        f"class Service:\n    {definition}\ndef run(x):\n    Service()()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize("case", _CASES)
def test_stored_manager_needs_the_same_protocol(tmp_path: Path, case: _Case) -> None:
    """Naming the instance first does not change what the statement accepts."""
    word, base, body, entry = case
    run = _run(word, "made", "target()").replace("made()", "made")
    run = run.replace("(x):\n", "(x):\n    made = Service()\n")
    source = _define("Service", base, body) + run
    assert call_outcome(tmp_path, source) == entry, source


@pytest.mark.parametrize("method", ["__enter__", "__exit__", "__aenter__", "__aexit__"])
def test_replaced_method_of_a_forwarded_manager(tmp_path: Path, method: str) -> None:
    """Code outside the scan may enter a manager that it receives."""
    source = (
        "def helper(*_): target()\n"
        f"class Service:\n    {method} = helper\n"
        "def run(x):\n    x.enter(Service())\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source
