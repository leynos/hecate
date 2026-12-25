"""Check which context-manager code a ``with`` statement can reach.

``with`` and ``async with`` call different methods, and nothing after the body
runs unless control can leave the body. Each case is one small program, in
which only the code under test calls ``target``.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.obligations import Action

if typ.TYPE_CHECKING:
    from pathlib import Path

_METHODS = {
    "__enter__": "def __enter__(self): {}",
    "__exit__": "def __exit__(self, *args): {}",
    "__aenter__": "async def __aenter__(self): {}",
    "__aexit__": "async def __aexit__(self, *args): {}",
}
_SYNC = "def run(x):\n    with {}:\n        {}\n"
_ASYNC = "async def run(x):\n    async with {}:\n        {}\n"
_ENDLESS = "while True: pass"


def _manager(calling: str, statement: str = "target()") -> str:
    """Return a class with both protocols, one method of which does something."""
    methods = [
        method.format(statement if name == calling else "...")
        for name, method in _METHODS.items()
    ]
    return "class Manager:\n    " + "\n    ".join(methods) + "\n"


def _generator(before: str, after: str, *, is_async: bool = False) -> str:
    """Return a context manager written as a generator function."""
    prefix, keyword = ("async", "async ") if is_async else ("", "")
    return (
        f"import contextlib\n@contextlib.{prefix}contextmanager\n"
        f"{keyword}def manager():\n    {before}\n    yield\n    {after}\n"
    )


@pytest.mark.parametrize("method", _METHODS)
@pytest.mark.parametrize("run", [_SYNC, _ASYNC], ids=["with", "async-with"])
def test_statement_calls_only_its_own_protocol(
    tmp_path: Path, run: str, method: str
) -> None:
    """The methods of the other protocol never run."""
    source = _manager(method) + run.format("Manager()", "...")
    is_called = (run is _ASYNC) == method.startswith("__a")
    expected = "evidenced" if is_called else "missing"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize("method", ["__enter__", "__exit__"])
def test_every_item_keeps_its_protocol(tmp_path: Path, method: str) -> None:
    """The second item of ``async with`` is entered asynchronously as well."""
    run = _ASYNC.format("Other(), Manager()", "...")
    other = _manager("none").replace("Manager", "Other")
    assert call_outcome(tmp_path, other + _manager(method) + run) == "missing", run
    asynchronous = method.replace("__", "__a", 1)
    (tmp_path / "second").mkdir()
    source = other + _manager(asynchronous) + run
    assert call_outcome(tmp_path / "second", source) == "evidenced", source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (_ENDLESS, "missing"),
        ("x()", "evidenced"),
        ("return", "evidenced"),
        ("raise ValueError", "evidenced"),
    ],
    ids=["endless", "completes", "returns", "raises"],
)
@pytest.mark.parametrize(
    "manager",
    [
        _manager("__exit__") + "manager = Manager\n",
        _generator("...", "target()"),
        _generator("...", "...").replace(
            "yield", "try:\n        yield\n    finally:\n        target()"
        ),
    ],
    ids=["class", "generator", "generator-finally"],
)
def test_exit_needs_a_way_out_of_the_body(
    tmp_path: Path, manager: str, body: str, expected: str
) -> None:
    """Exit code runs however control leaves the body, but only if it can."""
    source = manager + _SYNC.format("manager()", body)
    outcome = call_outcome(tmp_path, source)
    if "yield" in manager and body == "raise ValueError":
        # The exception surfaces at the yield, and only ``finally`` survives it.
        expected = "unknown"
    assert outcome == expected, f"{outcome} for\n{source}"


@pytest.mark.parametrize("before", ["target()", "x = target()"])
def test_entry_does_not_need_the_body_to_end(tmp_path: Path, before: str) -> None:
    """A worker that starts before an endless body has started."""
    source = _generator(before, "...") + _SYNC.format("manager()", _ENDLESS)
    assert call_outcome(tmp_path, source) == "evidenced", source


def test_early_yield_does_not_move_later_code_to_the_exit(tmp_path: Path) -> None:
    """Code on a path of its own still runs on entry, before the body."""
    source = (
        "import contextlib\n@contextlib.contextmanager\ndef manager(x):\n"
        "    if x:\n        yield\n        return\n    target()\n    yield\n"
        + _SYNC.format("manager(x)", _ENDLESS)
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


@pytest.mark.parametrize(
    ("manager", "expected"),
    [
        # A subclass could replace the method, but not the function.
        (
            _manager("__enter__", "raise ValueError") + "manager = Manager\n",
            "unknown",
        ),
        (_generator("raise ValueError", "..."), "missing"),
    ],
    ids=["class", "generator"],
)
def test_body_needs_the_entry_to_return(
    tmp_path: Path, manager: str, expected: str
) -> None:
    """Nothing certain follows an entry that always raises."""
    source = manager + _SYNC.format("manager()", "target()")
    assert call_outcome(tmp_path, source) == expected, source


def test_entry_needs_the_constructor_to_return(tmp_path: Path) -> None:
    """Nothing certain follows a constructor that always raises."""
    broken = "    def __init__(self): raise ValueError\n"
    source = _manager("__enter__") + broken + _SYNC.format("Manager()", "...")
    assert call_outcome(tmp_path, source) == "unknown", source


_AFTER = "def run(x):\n    with manager():\n        {}\n    target()\n"


@pytest.mark.parametrize(
    ("manager", "body", "expected"),
    [
        (_generator("raise ValueError", "..."), "...", "missing"),
        (_generator("...", "raise ValueError"), "...", "missing"),
        (_generator("...", "return"), "...", "evidenced"),
        (_generator("...", "..."), "raise ValueError", "missing"),
        (
            _generator("...", "...").replace(
                "yield", "try:\n        yield\n    except ValueError:\n        ..."
            ),
            "raise ValueError",
            "unknown",
        ),
        (
            _manager("__exit__", "return True") + "manager = Manager\n",
            "raise ValueError",
            "unknown",
        ),
        (
            _manager("__exit__", "return False") + "manager = Manager\n",
            "raise ValueError",
            "missing",
        ),
    ],
    ids=[
        "entry-raises",
        "exit-raises",
        "exit-returns",
        "exception-escapes",
        "generator-may-catch",
        "method-may-suppress",
        "method-never-suppresses",
    ],
)
def test_code_after_the_statement_needs_a_way_past_it(
    tmp_path: Path, manager: str, body: str, expected: str
) -> None:
    """Later code depends on the entry, the body and the exit together."""
    source = manager + _AFTER.format(body)
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("run", [_SYNC, _ASYNC], ids=["with", "async-with"])
@pytest.mark.parametrize("kind", ["generator", "class"])
def test_wrong_statement_does_not_enter(
    tmp_path: Path, kind: str, run: str, *, is_async: bool
) -> None:
    """Python refuses a manager that lacks the statement's protocol."""
    methods = ("__aenter__", "__aexit__") if is_async else ("__enter__", "__exit__")
    definition = (
        _generator("...", "...", is_async=is_async).replace("def manager", "def target")
        if kind == "generator"
        else "class target:\n    "
        + "\n    ".join(_METHODS[name].format("...") for name in methods)
        + "\n"
    )
    source = definition + run.format("target()", "...")
    expected = "evidenced" if (run is _ASYNC) == is_async else "missing"
    assert call_outcome(tmp_path, source, Action.ENTER) == expected, source
