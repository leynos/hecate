"""Check that a name only identifies what Python would find under it.

Each program looks as if ``run`` reaches ``target``, or as if it does not. An
alias, a scope, a decorator or an operator gives it another meaning.
"""

from __future__ import annotations

import textwrap
import typing as typ

import pytest
from call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_CLASSES = """
import asyncio, builtins, contextlib, dataclasses
class Worker:
    def start(self): target()
class Idle:
    def start(self): ...
"""
_COROUTINES = """
import asyncio, contextlib
async def worker(): target()
async def other(): ...
"""
_ALLOCATED = """
class Service:
{}
    def __init__(self): target()
def run(x): Service()
"""


@pytest.mark.parametrize(
    ("allocator", "expected"),
    [
        ("made = object.__new__(cls)\nreturn made", "evidenced"),
        ("if x: made = object.__new__(cls)\nreturn made", "unknown"),
        ("if False: x = object.__new__(cls)\nreturn x", "unknown"),
        ("x = object.__new__(cls)\nreturn x", "unknown"),
        (
            (
                "def swap():\n    nonlocal cls\n    cls = object\nswap()\n"
                "return object.__new__(cls)"
            ),
            "unknown",
        ),
        (
            (
                "made = object.__new__(cls)\ndef swap():\n    nonlocal made\n"
                "    made = None\nswap()\nreturn made"
            ),
            "unknown",
        ),
        (
            (
                "made = object.__new__(cls)\ndef look():\n    return made\nlook()\n"
                "return made"
            ),
            "evidenced",
        ),
        (
            (
                "made = object.__new__(cls)\ndef look():\n    nonlocal made, cls\n"
                "    return made\nlook()\nreturn made"
            ),
            "evidenced",
        ),
    ],
)
def test_allocator_returns_only_what_it_certainly_made(
    tmp_path: Path, allocator: str, expected: str
) -> None:
    """A parameter, a branch or a nested function can change the result."""
    body = textwrap.indent(allocator, " " * 8)
    source = _ALLOCATED.format(f"    def __new__(cls, x=None):\n{body}")
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    "use",
    ["Broken().start()", "made = Broken()\n    made.start()"],
    ids=["direct", "held"],
)
def test_call_without_an_instance_reaches_no_method(tmp_path: Path, use: str) -> None:
    """``__new__`` may return something that lacks the class's methods."""
    source = (
        "class Broken:\n    def __new__(cls): return None\n"
        f"    def start(self): target()\ndef run(x):\n    {use}\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


def test_unsettled_instance_settles_no_later_step(tmp_path: Path) -> None:
    """Entering what may not be an instance could raise."""
    source = (
        "class Manager:\n    def __new__(cls): return None\n"
        "    async def __aenter__(self): ...\n"
        "    async def __aexit__(self, *details): ...\n"
        "def make(): return Manager()\n"
        "async def run(x):\n    async with make(): target()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


_RECEIVERS = {
    "static": ("@staticmethod", "value.start()", "unknown"),
    "static-alias": ("@static", "value.start()", "unknown"),
    "static-qualified": ("@builtins.staticmethod", "value.start()", "unknown"),
    "class": ("@classmethod", "value().start()", "evidenced"),
    "class-alias": ("@bound", "value().start()", "evidenced"),
    "class-qualified": ("@builtins.classmethod", "value().start()", "evidenced"),
}


@pytest.mark.parametrize("case", _RECEIVERS.values(), ids=_RECEIVERS)
def test_receiver_depends_on_what_the_decorator_is(
    tmp_path: Path, case: tuple[str, str, str]
) -> None:
    """An alias of ``staticmethod`` leaves the first parameter unidentified."""
    decorator, body, expected = case
    argument = "" if expected == "evidenced" else "Idle()"
    source = (
        f"{_CLASSES}static = staticmethod\nbound = classmethod\n"
        f"class Local(Worker):\n    {decorator}\n    def go(value): {body}\n"
        f"def run(x): Local.go({argument})\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


_SWAPS = "def swap(item): return Idle\ndef loud(item): return target\n"
_REPLACED = {
    "own-method": (
        "@swap\nclass Own:\n    def start(self): target()\ndef run(x): Own().start()",
        "unknown",
    ),
    "inherited-method": (
        "@swap\nclass Own(Worker): ...\ndef run(x): Own().start()",
        "unknown",
    ),
    "decorated-base": (
        (
            "@swap\nclass Own(Worker): ...\nclass Child(Own): ...\n"
            "def run(x): Child().start()"
        ),
        "unknown",
    ),
    "local-class": (
        "def run(x):\n    @swap\n    class Own(Worker): ...\n    Own().start()",
        "unknown",
    ),
    "another-class": (
        (
            "class Loud:\n    def __init__(self): target()\n"
            "def pick(item): return Loud\n@pick\nclass Own: ...\ndef run(x): Own()"
        ),
        "unknown",
    ),
    "another-function": ("@loud\ndef calm(): ...\ndef run(x): calm()", "unknown"),
    "another-method": (
        "class Own:\n    @loud\n    def calm(self): ...\ndef run(x): Own().calm()",
        "unknown",
    ),
    "metaclass": (
        (
            "class Meta(type):\n    def __call__(cls): return Idle()\n"
            "class Own(Worker, metaclass=Meta): ...\ndef run(x): Own().start()"
        ),
        "unknown",
    ),
    "inherited-metaclass": (
        (
            "class Meta(type):\n    def __call__(cls): target()\n"
            "class Base(metaclass=Meta): ...\nclass Own(Base): ...\ndef run(x): Own()"
        ),
        "unknown",
    ),
    "dataclass": (
        (
            "@dataclasses.dataclass(frozen=True)\nclass Own(Worker): ...\n"
            "def run(x): Own().start()"
        ),
        "evidenced",
    ),
    "abstract": (
        (
            "import abc\nclass Own(Worker, metaclass=abc.ABCMeta): ...\n"
            "def run(x): Own().start()"
        ),
        "evidenced",
    ),
}


@pytest.mark.parametrize("case", _REPLACED.values(), ids=_REPLACED)
def test_decorator_or_metaclass_can_replace_a_definition(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """The name then leads to something else than its definition."""
    body, expected = case
    source = f"{_CLASSES}{_SWAPS}{body}\n"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("alias", "expected"), [("Idle", "missing"), ("Worker", "evidenced")]
)
def test_local_class_takes_its_base_from_the_function(
    tmp_path: Path, alias: str, expected: str
) -> None:
    """A local name hides the module's class of the same name."""
    source = (
        f"{_CLASSES}class Base(Worker): ...\ndef run(x):\n    Base = {alias}\n"
        "    class Child(Base): ...\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    "binding",
    [
        "start, marker = hit, None",
        "[start] = [hit]",
        "if x: start = hit",
        "for start in [hit]: ...",
        "with x: start = hit",
        "marker = (start := hit)",
    ],
)
def test_any_class_binding_can_supply_a_method(tmp_path: Path, binding: str) -> None:
    """A class attribute can hold a function that another name defines."""
    source = (
        "x = contextlib = None\ndef hit(self): target()\n"
        f"class Holder:\n    {binding}\ndef run(x): Holder().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


_SCOPES = {
    "comprehension-target": ("[None for target in ()]\ntarget()", "evidenced"),
    "comprehension-body": ("[target() for target in [print]]", "unknown"),
    "comprehension-first-iterable": ("[y for target in target()]", "evidenced"),
    "comprehension-later-iterable": (
        "[y for target in [print] for y in target()]",
        "unknown",
    ),
    "comprehension-walrus": ("[(target := print) for y in [1]]\ntarget()", "missing"),
    "default-walrus": ("def inner(y=(target := print)): ...\ntarget()", "missing"),
    "lambda-default-walrus": (
        "inner = lambda y=(target := print): y\ntarget()",
        "missing",
    ),
    "base-walrus": ("class Inner((target := object)): ...\ntarget()", "missing"),
    "decorator-walrus": ("@(target := print)\ndef inner(): ...\ntarget()", "missing"),
    "nested-body-walrus": ("def inner(): (target := print)\ntarget()", "evidenced"),
}


@pytest.mark.parametrize("case", _SCOPES.values(), ids=_SCOPES)
def test_name_belongs_to_the_scope_that_binds_it(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """A comprehension has its own scope, and a header has the outer one."""
    body, expected = case
    source = f"def run(x):\n{textwrap.indent(body, '    ')}\n"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    "case",
    [
        ("", "x", "missing"),
        ("y = 1", "y", "missing"),
        ("for y in x:", "y", "missing"),
        ("y, z = 1, 2", "y", "missing"),
        ("", "x.name", "evidenced"),
        ("", "sys", "evidenced"),
        ("if x: y = 1", "y", "evidenced"),
        ("del x", "x", "evidenced"),
        ("try: x.go()\nexcept ValueError as y: ...", "y", "evidenced"),
    ],
)
@pytest.mark.parametrize("form", ["{}", "z = {}"], ids=["discarded", "assigned"])
def test_reading_a_bound_name_cannot_raise(
    tmp_path: Path, form: str, case: tuple[str, str, str]
) -> None:
    """Only a name that may be unbound gives the handler a way in."""
    setup, read, expected = case
    attempt = f"try: {form.format(read)}\nexcept Exception: target()"
    if setup.endswith(":"):
        attempt = textwrap.indent(attempt, "    ")
    source = f"def run(x):\n{textwrap.indent(f'{setup}\n{attempt}', '    ')}\n"
    assert call_outcome(tmp_path, source) == expected, source


_OPERANDS = {
    "and-left": ("await (worker() and other())", "missing"),
    "and-left-held": ("held = worker()\n    await (held and other())", "missing"),
    "and-left-run": ("asyncio.run(worker() and other())", "missing"),
    "and-right": ("await (other() and worker())", "evidenced"),
    "or-left": ("await (worker() or other())", "evidenced"),
    "or-left-held": ("held = worker()\n    await (held or other())", "evidenced"),
    "or-right": ("await (other() or worker())", "missing"),
    "nested-or": ("await ((other() or x) or worker())", "missing"),
    "nested-and": ("await ((other() and worker()) or other())", "evidenced"),
    "or-false-manager": ("with False_() or contextlib.nullcontext(): ...", "unknown"),
    "and-false-manager": ("with False_() and contextlib.nullcontext(): ...", "unknown"),
    "or-true-manager": ("with True_() or contextlib.nullcontext(): ...", "evidenced"),
    "or-nothing": ("with nothing() or contextlib.nullcontext(): target()", "evidenced"),
}


@pytest.mark.parametrize("case", _OPERANDS.values(), ids=_OPERANDS)
def test_operator_decides_which_operand_is_the_result(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """A coroutine is always true, so ``and`` never gives the left one."""
    body, expected = case
    source = (
        f"{_COROUTINES}def nothing(): return None\n"
        "class True_:\n    def __enter__(self): target()\n"
        "    def __exit__(self, *details): ...\n"
        "class False_(True_):\n    def __bool__(self): return False\n"
        f"async def run(x):\n    {body}\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("callee", "expected"),
    [
        ("functools.partial(asyncio.wait_for, timeout=1)", "evidenced"),
        ("functools.partial(asyncio.wait_for, other())", "unknown"),
        (
            (
                "functools.partial("
                "functools.partial(asyncio.wait_for, other()), timeout=1)"
            ),
            "unknown",
        ),
    ],
)
def test_bound_argument_takes_the_first_place(
    tmp_path: Path, callee: str, expected: str
) -> None:
    """``partial`` leaves later arguments in later positions."""
    source = f"{_COROUTINES}async def run(x):\n    await {callee}(worker())\n"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize("bound", ["", ", 1"])
def test_partial_exit_still_ends_the_program(tmp_path: Path, bound: str) -> None:
    """A bound argument does not change that ``sys.exit`` never returns."""
    source = (
        f"def run(x):\n    leave = functools.partial(sys.exit{bound})\n"
        "    leave()\n    target()\n"
    )
    assert call_outcome(tmp_path, source) == "missing", source


@pytest.mark.parametrize(
    "source",
    [
        (
            "if sys.argv:\n    from asyncio import run as go\n"
            "else:\n    def go(item): item.close()\ndef run(x): go(worker())\n"
        ),
        "def run(x):\n    if x: from asyncio import run as go\n    go(worker())\n",
    ],
    ids=["other-function", "unbound"],
)
def test_runner_in_doubt_runs_nothing_for_certain(tmp_path: Path, source: str) -> None:
    """A branch decides whether the callee runs its argument."""
    source = f"{_COROUTINES}{source}"
    assert call_outcome(tmp_path, source) == "unknown", source
