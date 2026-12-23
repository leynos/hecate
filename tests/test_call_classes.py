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


_PATCHES = {
    "static-method": ("@staticmethod\ndef patch(worker): {}", "Other.patch(Child)"),
    "unknown-decorator": ("@sys.wrap\ndef patch(worker): {}", "Other().patch(Child)"),
    "wrapped-later": (
        "def patch(worker): {}\npatch = staticmethod(patch)",
        "Other().patch(Child)",
    ),
    "rebound-parameter": (
        "def patch(worker, other):\n    worker = other\n    {}",
        "Other().patch(Child)",
    ),
    "called-through-class": ("def patch(worker): {}", "Other.patch(Child)"),
    "called-through-alias": ("def patch(worker): {}", "Alias.patch(Child)"),
    "passed-through-class": ("def patch(worker): {}", "x(Other.patch, Child)"),
}


@pytest.mark.parametrize(
    "store",
    [
        "worker.start = quiet",
        "setattr(worker, 'start', quiet)",
        "object.__setattr__(worker, 'start', quiet)",
    ],
    ids=["assignment", "setattr", "dunder"],
)
@pytest.mark.parametrize(("method", "call"), _PATCHES.values(), ids=_PATCHES)
def test_method_can_patch_another_object(
    tmp_path: Path, method: str, call: str, store: str
) -> None:
    """A method's first parameter is its own instance only if Python binds it."""
    body = textwrap.indent(method.format(store), "    ")
    source = (
        "def quiet(*_): ...\nclass Root:\n    def start(self): target()\n"
        f"class Child(Root): ...\nclass Other:\n{body}\nAlias = Other\n"
        f"def run(x):\n    {call}\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("class Other:\n    def fit(self): self.start = print", "evidenced"),
        (
            (
                "class Other:\n    def fit(self): self.start = print\n"
                "class More(Other):\n    def fit(self): Other.fit(self)"
            ),
            "evidenced",
        ),
        (
            (
                "class Other:\n    @classmethod\n    def fit(cls): cls.start = print\n"
                "Other.fit()"
            ),
            "evidenced",
        ),
        (
            (
                "class Other:\n    @property\n    def fit(self): ...\n"
                "    @fit.setter\n    def fit(self, x): self.start = x"
            ),
            "evidenced",
        ),
        (
            "class Other:\n    def fit(self): setattr(self, 'start', print)",
            "evidenced",
        ),
        ("setattr(sys, 'start', print)", "unknown"),
        ("setattr(sys, 'stop', print)", "evidenced"),
        ("del Root.start", "unknown"),
        ("delattr(Root, 'start')", "unknown"),
    ],
    ids=[
        "instance",
        "explicit-base-call",
        "class-method",
        "setter",
        "setattr-instance",
        "setattr",
        "setattr-other-name",
        "deleted",
        "delattr",
    ],
)
def test_assigned_attribute_hides_only_what_it_can(
    tmp_path: Path, other: str, expected: str
) -> None:
    """An attribute set on a class's own instances leaves other classes alone."""
    source = (
        "class Root:\n    def start(self): target()\n"
        f"class Child(Root): ...\n{other}\ndef run(x):\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


def test_metaclass_can_patch_its_classes(tmp_path: Path) -> None:
    """A metaclass's first parameter is the class that it creates."""
    source = (
        "class Meta(type):\n    def __init__(cls, *_): cls.start = print\n"
        "class Root(metaclass=Meta):\n    def start(self): target()\n"
        "class Child(Root): ...\ndef run(x):\n    Child().start()\n"
    )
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
    "allocator-makes-a-built-in-subclass": (
        "def __new__(cls): return str.__new__(cls)\ndef __init__(self): target()",
        "evidenced",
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
