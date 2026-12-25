"""Check which method a call on a scanned class reaches.

Python looks a method up in the class's method resolution order. Constructing
an instance runs ``__new__`` and then, if that returns one, ``__init__``.
"""

from __future__ import annotations

import textwrap
import typing as typ

import pytest
from call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_BASE = "class Root:\n    def start(self): target()\n"
_QUIET = "class Quiet({}):\n    def start(self): ...\n"

_LOOKUPS = {
    "inherited": ("class Child(Root): ...", "evidenced"),
    "diamond": (
        "class Left(Root): ...\n"
        + _QUIET.format("Root")
        + "class Child(Left, Quiet): ...",
        "missing",
    ),
    "first-base": (_QUIET.format("") + "class Child(Root, Quiet): ...", "evidenced"),
    "second-base": (_QUIET.format("") + "class Child(Quiet, Root): ...", "missing"),
    "outside-first": (
        "import threading\nclass Child(threading.Thread, Root): ...",
        "unknown",
    ),
    "outside-last": (
        "import threading\nclass Child(Root, threading.Thread): ...",
        "evidenced",
    ),
    "passive-first": ("import abc\nclass Child(abc.ABC, Root): ...", "evidenced"),
    "hidden-by-attribute": ("class Child(Root): start = None", "unknown"),
    "hidden-in-first-base": (
        "class Plain: start = None\nclass Child(Plain, Root): ...",
        "unknown",
    ),
    "not-hidden-by-second-base": (
        "class Plain: start = None\nclass Child(Root, Plain): ...",
        "evidenced",
    ),
    "replaced-from-outside": (
        "class Child(Root): ...\nChild.start = print",
        "unknown",
    ),
    "replaced-through-self": (
        "class Child(Root):\n    def __init__(self): self.start = print",
        "unknown",
    ),
    "replaced-by-sibling-base": (
        (
            "class Plain:\n    def __init__(self): self.start = print\n"
            "class Child(Root, Plain): ..."
        ),
        "unknown",
    ),
    "same-name-in-unrelated-class": (
        (
            "class Other:\n    def __init__(self): self.start = print\n"
            "class Child(Root): ..."
        ),
        "evidenced",
    ),
    "stored-on-another-parameter": (
        (
            "class Other:\n    def fit(self, child): child.start = print\n"
            "class Child(Root): ..."
        ),
        "unknown",
    ),
    "impossible-order": (
        "class Left(Root): ...\nclass Child(Root, Left): ...",
        "unknown",
    ),
    "own-base": ("class Child(Child, Root): ...", "unknown"),
}


@pytest.mark.parametrize("case", _LOOKUPS.values(), ids=_LOOKUPS.keys())
def test_method_follows_the_resolution_order(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """The first class in Python's order supplies the method."""
    classes, expected = case
    source = f"{_BASE}{classes}\ndef run(x):\n    Child().start()\n"
    assert call_outcome(tmp_path, source) == expected, source


def test_generic_base_supplies_its_methods(tmp_path: Path) -> None:
    """Type arguments on a base do not hide the class."""
    source = (
        "class Root[T]:\n    def start(self): target()\n"
        "class Child(Root[int]): ...\ndef run(x):\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


@pytest.mark.parametrize(
    ("bases", "expected"),
    [
        ("Rebound", "unknown"),
        ("sys.Base, Root", "unknown"),
        ("sys.Base", "missing"),
        ("sys.make('Base')", "missing"),
        ("make('Base')", "unknown"),
    ],
    ids=["rebound", "outside-first", "outside", "outside-factory", "own-factory"],
)
def test_constructor_of_an_unsettled_base_is_not_ignored(
    tmp_path: Path, bases: str, expected: str
) -> None:
    """A base that may be a scanned class could run its constructor."""
    source = (
        "class Root:\n    def __init__(self): target()\n"
        "class Rebound(Root): ...\ndef make(name): return Root\n"
        f"class Child({bases}): ...\nRebound = None\n"
        "def run(x):\n    Child()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


_HIDING = {
    "import": "import os.path as start",
    "from-import": "from os import getcwd as start",
    "class": "class start: ...",
    "loop": "for start in [print]: ...",
    "walrus": "other = (start := print)",
    "deleted": "start = 1\n    del start",
}


@pytest.mark.parametrize("statement", _HIDING.values(), ids=_HIDING)
@pytest.mark.parametrize(
    "source",
    [
        "class Root:\n    def start(self): target()\nclass Child(Root):\n    {}\n",
        "class Child:\n    def start(self): target()\n    {}\n",
    ],
    ids=["inherited", "own"],
)
def test_any_binding_in_a_class_body_can_hide_a_method(
    tmp_path: Path, source: str, statement: str
) -> None:
    """A class attribute hides a method however the body binds it."""
    source = f"{source.format(statement)}def run(x):\n    Child().start()\n"
    assert call_outcome(tmp_path, source) == "unknown", source


_CONSTRUCTORS = {
    "allocator-calls": ("def __new__(cls): target()", "evidenced"),
    "initializer-calls": ("def __init__(self): target()", "evidenced"),
    "allocator-raises": (
        "def __new__(cls): raise ValueError\ndef __init__(self): target()",
        "unknown",
    ),
    "allocator-delegates": (
        "def __new__(cls): return super().__new__(cls)\ndef __init__(self): target()",
        "evidenced",
    ),
    "allocator-keeps-a-name": (
        (
            "def __new__(cls):\n    made = object.__new__(cls)\n    return made\n"
            "def __init__(self): target()"
        ),
        "evidenced",
    ),
    "allocator-makes-another-type": (
        "def __new__(cls): return int.__new__(int)\ndef __init__(self): target()",
        "unknown",
    ),
    "allocator-rebinds-its-class": (
        (
            "def __new__(cls):\n    cls = int\n    return object.__new__(cls)\n"
            "def __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-rebinds-the-instance": (
        (
            "def __new__(cls):\n    made = object.__new__(cls)\n    made = 0\n"
            "    return made\ndef __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-imports-its-class": (
        (
            "def __new__(cls):\n    from fractions import Fraction as cls\n"
            "    return object.__new__(cls)\ndef __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-imports-the-instance": (
        (
            "def __new__(cls):\n    made = object.__new__(cls)\n"
            "    import sys as made\n    return made\ndef __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-has-another-result": (
        (
            "def __new__(cls):\n    if sys.argv: return 0\n"
            "    return super().__new__(cls)\ndef __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-can-fall-through": (
        (
            "def __new__(cls):\n    if False: return object.__new__(cls)\n"
            "def __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-names-another-parent": (
        (
            "def __new__(cls): return super(Foreign, Foreign).__new__(cls)\n"
            "def __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-yields": (
        (
            "def __new__(cls):\n    yield\n    return object.__new__(cls)\n"
            "def __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-is-decorated": (
        (
            "@functools.wraps(quiet)\ndef __new__(cls): return object.__new__(cls)\n"
            "def __init__(self): target()"
        ),
        "unknown",
    ),
    "allocator-returns-another-type": (
        "def __new__(cls): return 0\ndef __init__(self): target()",
        "unknown",
    ),
}


@pytest.mark.parametrize("case", _CONSTRUCTORS.values(), ids=_CONSTRUCTORS.keys())
def test_construction_runs_both_methods_in_turn(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """``__init__`` runs only on an instance that ``__new__`` returns."""
    methods, expected = case
    body = textwrap.indent(methods, "    ")
    source = f"class Service:\n{body}\ndef run(x):\n    Service()\n"
    assert call_outcome(tmp_path, source) == expected, source


def test_built_in_allocator_makes_a_subclass_instance(tmp_path: Path) -> None:
    """``str.__new__`` accepts only a subclass of ``str``."""
    source = (
        "class Service(str):\n    def __new__(cls): return str.__new__(cls)\n"
        "    def __init__(self): target()\ndef run(x):\n    Service()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


def test_delegating_allocator_depends_on_the_next_one(tmp_path: Path) -> None:
    """``super().__new__`` can lead to a base that makes something else."""
    source = (
        "class Base:\n    def __new__(cls): return 0\n"
        "class Service(Base):\n    def __new__(cls): return super().__new__(cls)\n"
        "    def __init__(self): target()\ndef run(x):\n    Service()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.timeout(20)
def test_long_call_chain_takes_linear_time(tmp_path: Path) -> None:
    """Each link of a chain resolves its callee once, not twice."""
    chain = "x" + ".replace(x, x)" * 60
    source = f"def run(x):\n    {chain}\n    target()\n"
    assert call_outcome(tmp_path, source) == "evidenced", "the chain must not matter"
