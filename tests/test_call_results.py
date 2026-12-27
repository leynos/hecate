"""Check that a use needs a result that Python can await, enter or iterate.

A plain function runs when it is called, whatever its caller does next. If it
returns something that the statement cannot use, Python raises there, so the
code that follows is not reached.
"""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.obligations import Action

if typ.TYPE_CHECKING:
    from pathlib import Path

_MAKERS = """
import asyncio
import contextlib
import threading
async def coroutine(): ...
def numbers(): yield 1
@contextlib.contextmanager
def manager(): yield
@contextlib.asynccontextmanager
async def async_manager(): yield
class Plain: ...
class Awaitable:
    def __await__(self): yield
class Items:
    def __getitem__(self, index): raise IndexError
class Manager:
    def __enter__(self): return self
    def __exit__(self, *_): ...
"""

#: Statements that need a certain kind of result before control goes on.
_USES = {
    "await": "await made(x)\n    target()",
    "run": "asyncio.run(made(x))\n    target()",
    "schedule": "asyncio.create_task(made(x))\n    target()",
    "with": "with made(x): target()",
    "async with": "async with made(x): target()",
    "for": "for _ in made(x): ...\n    target()",
    "list": "list(made(x))\n    target()",
}


def _outcome(root: Path, body: str, use: str) -> str:
    """Return whether the code after one use of ``made`` is reached."""
    source = f"{_MAKERS}def made(x):\n    {body}\n"
    return call_outcome(root, f"{source}async def run(x):\n    {_USES[use]}\n")


@pytest.mark.parametrize("use", _USES)
@pytest.mark.parametrize("body", ["...", "return None", "return 1", "return Plain()"])
def test_unsuitable_result_stops_the_caller(
    tmp_path: Path, body: str, use: str
) -> None:
    """Python raises at the statement, so nothing after it runs."""
    assert _outcome(tmp_path, body, use) == "missing", (body, use)


@pytest.mark.parametrize(
    ("body", "use"),
    [
        ("return coroutine()", "await"),
        ("return Awaitable()", "await"),
        ("return coroutine()", "schedule"),
        ("return asyncio.sleep(1)", "await"),
        ("return coroutine() if x else asyncio.sleep(1)", "await"),
        ("if x:\n        return coroutine()\n    return Awaitable()", "run"),
        ("return manager()", "with"),
        ("return Manager()", "with"),
        ("return threading.Lock()", "with"),
        ("return async_manager()", "async with"),
        ("return numbers()", "for"),
        ("return [x]", "for"),
        ("return 'text'", "list"),
        ("return (item for item in [x])", "list"),
        ("return Items()", "for"),
        ("while True:\n        return coroutine()", "await"),
        ("try:\n        return [x]\n    except ValueError:\n        raise", "for"),
        ("try: ...\n    finally:\n        return [x]", "for"),
        ("if x:\n        return [x]\n    else:\n        raise ValueError", "for"),
    ],
)
def test_suitable_result_lets_the_caller_go_on(
    tmp_path: Path, body: str, use: str
) -> None:
    """A function may hand on what another one makes."""
    assert _outcome(tmp_path, body, use) == "evidenced", (body, use)


@pytest.mark.parametrize(
    ("body", "use"),
    [
        ("return x", "await"),
        ("return x", "with"),
        ("return x.items", "for"),
        ("return Awaitable()", "schedule"),
        ("while True:\n        if x: break\n        return [x]", "for"),
        ("try:\n        return [x]\n    except ValueError: ...", "for"),
        ("with x:\n        return [x]", "for"),
        ("if x: return coroutine()", "await"),
        ("return coroutine() if x else None", "await"),
        ("if x: return made(x)\n    return coroutine()", "await"),
    ],
)
def test_undecided_result_leaves_doubt(tmp_path: Path, body: str, use: str) -> None:
    """A path past the statement exists only if the result suits it."""
    assert _outcome(tmp_path, body, use) == "unknown", (body, use)


@pytest.mark.parametrize(
    ("maker", "use"),
    [
        ("coroutine", "for"),
        ("coroutine", "async with"),
        ("numbers", "await"),
        ("manager", "await"),
        ("Plain", "for"),
        ("Plain", "await"),
    ],
)
def test_callable_of_the_wrong_kind_stops_the_caller(
    tmp_path: Path, maker: str, use: str
) -> None:
    """The same holds without a function in between."""
    body = _USES[use].replace("made(x)", f"{maker}()")
    source = f"{_MAKERS}async def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == "missing", body


_ENTRY = "class Worker:\n    {}\n    {}\nasync def run(x):\n    {}\n"
_EXIT = "async def __aexit__(self, *_): ..."


@pytest.mark.parametrize(
    ("enter", "body", "expected"),
    [
        ("def __aenter__(self): return None", "target()", "missing"),
        ("def __aenter__(self): return self.x", "target()", "unknown"),
        ("def __aenter__(self): return coroutine()", "target()", "evidenced"),
        ("async def __aenter__(self): ...", "target()", "evidenced"),
        ("def __aenter__(self): target()", "...", "evidenced"),
    ],
)
def test_async_entry_awaits_its_method(
    tmp_path: Path, enter: str, body: str, expected: str
) -> None:
    """The method runs, and then its result must be awaitable."""
    use = f"async with Worker(): {body}"
    source = _MAKERS + _ENTRY.format(enter, _EXIT, use)
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("leave", "expected"),
    [
        ("def __aexit__(self, *_): return None", "missing"),
        ("def __aexit__(self, *_): return coroutine()", "evidenced"),
        (_EXIT, "evidenced"),
    ],
)
def test_async_exit_awaits_its_method(
    tmp_path: Path, leave: str, expected: str
) -> None:
    """Leaving the statement fails if there is nothing to await."""
    use = "async with Worker(): ...\n    target()"
    enter = "async def __aenter__(self): ..."
    source = _MAKERS + _ENTRY.format(enter, leave, use)
    assert call_outcome(tmp_path, source) == expected, source


_FAILING_ENTRY = """\
async def fail(): raise ValueError
class stop:
    def __aenter__(self): return fail()
    async def __aexit__(self, *_): ..."""


@pytest.mark.parametrize(
    ("maker", "use"),
    [
        ("async def stop(): raise ValueError", "await"),
        ("async def stop():\n    while True: ...", "await"),
        (
            "@contextlib.contextmanager\ndef stop():\n    raise ValueError\n    yield",
            "with",
        ),
        (_FAILING_ENTRY, "async with"),
    ],
)
def test_returned_work_must_end_too(tmp_path: Path, maker: str, use: str) -> None:
    """Handing on a coroutine does not hide that it never returns."""
    source = f"{_MAKERS}{maker}\ndef made(x): return stop()\n"
    source += f"async def run(x):\n    {_USES[use]}\n"
    assert call_outcome(tmp_path, source) == "missing", source


def test_handler_sees_what_returned_work_raises(tmp_path: Path) -> None:
    """The exception still reaches the caller."""
    source = (
        "async def stop(): raise ValueError\ndef made(): return stop()\n"
        "async def run(x):\n    try: await made()\n    except ValueError: target()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


@pytest.mark.parametrize(
    ("keyword", "expected"), [("def", "missing"), ("async def", "evidenced")]
)
def test_scheduled_call_runs_a_plain_function_at_once(
    tmp_path: Path, keyword: str, expected: str
) -> None:
    """Only a coroutine's body waits for the task."""
    source = (
        f"import asyncio\n{keyword} stop(): raise ValueError\n"
        "async def run(x):\n    asyncio.create_task(stop())\n    target()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


def test_returned_manager_awaits_its_exit(tmp_path: Path) -> None:
    """A function in between does not hide that leaving fails."""
    use = "async with made(): ...\n    target()"
    enter = "async def __aenter__(self): ...\n"
    leave = "def __aexit__(self, *_): return None\ndef made(): return Worker()"
    source = _MAKERS + _ENTRY.format(enter, leave, use)
    assert call_outcome(tmp_path, source) == "missing", source


def test_overridable_method_is_only_doubtful(tmp_path: Path) -> None:
    """A subclass can return what a base method stub does not."""
    source = (
        "class Base:\n    def make(self): ...\n"
        "    async def run_it(self):\n        await self.make()\n        target()\n"
        "async def run(x):\n    await Base().run_it()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


_REFUSING = (
    "class target:\n    def __init__(self, x): raise ValueError\n"
    "    def __await__(self): yield"
)


@pytest.mark.parametrize(
    ("definition", "action", "expected"),
    [
        ("def target(x): ...", Action.AWAIT, "missing"),
        ("class target: ...", Action.AWAIT, "missing"),
        ("async def target(x): ...", Action.AWAIT, "evidenced"),
        ("def target(x): ...", Action.ENTER, "missing"),
        ("def target(x): return x", Action.ENTER, "unknown"),
        ("def target(x): ...", Action.CALL, "evidenced"),
        ("def target(x): raise ValueError", Action.AWAIT, "missing"),
        ("def target(x): raise ValueError", Action.ENTER, "missing"),
        ("def target(x): raise ValueError", Action.CALL, "evidenced"),
        ("def target(x):\n    while True: ...", Action.AWAIT, "missing"),
        ("def target(x): return stop()", Action.AWAIT, "missing"),
        ("async def target(x): raise ValueError", Action.AWAIT, "evidenced"),
        (_REFUSING, Action.AWAIT, "unknown"),
    ],
)
def test_failed_use_does_not_satisfy_the_action(
    tmp_path: Path, definition: str, action: Action, expected: str
) -> None:
    """An attempt that raises neither awaits nor enters the target."""
    use = "with target(x): ..." if action is Action.ENTER else "await target(x)"
    helper = "def stop(): raise ValueError\n"
    source = f"{helper}{definition}\nasync def run(x):\n    {use}\n"
    assert call_outcome(tmp_path, source, action) == expected, source
