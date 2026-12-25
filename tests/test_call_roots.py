"""Check that a definition counts only if its name certainly leads to it.

A branch may leave a name unbound, and a decorator may put something else in
the place of a function. Either way the body in the source proves nothing.
"""

from __future__ import annotations

import textwrap
import typing as typ

import pytest
from call_fixtures import analyse, call_outcome

from hecate.call_refs import UNBOUND
from hecate.call_resolution import Resolver

if typ.TYPE_CHECKING:
    from pathlib import Path

_DECORATORS = """
import abc, contextlib, dataclasses
from functools import cache, lru_cache, wraps
SIZE = 128
SMALL = SIZE // 2
def quiet(): ...
def replace(function): return quiet
def other(): ...
class Quiet:
    def __init__(self, cls): ...
    def go(self): ...
"""
_CONDITIONAL_ROOTS = {
    "never": ("if False:\n    def run(): target()", "unknown"),
    "perhaps": ("if sys.argv:\n    def run(): target()", "unknown"),
    "try": ("try:\n    def run(): target()\nexcept OSError: ...", "unknown"),
    "without-target": ("if sys.argv:\n    def run(): ...", "unknown"),
    "always": ("def run(): target()", "evidenced"),
    "with": ("with open('x'):\n    def run(): target()", "evidenced"),
    "target-in-branch": (
        "if sys.argv:\n    def target(): ...\ndef run(): target()",
        "unknown",
    ),
}
_FORMS = {
    "cache-of-another": ("@lru_cache(replace)", "unknown"),
    "cache-of-another-by-name": ("@lru_cache(maxsize=replace)", "unknown"),
    "cache-with-unknown-options": ("@lru_cache(**OPTIONS)", "unknown"),
    "plain-cache-of-another": ("@cache(replace)", "unknown"),
    "static-of-another": ("@staticmethod(replace)", "unknown"),
    "final-of-another": ("@typing.final(replace)", "unknown"),
    "abstract-of-another": ("@abc.abstractmethod(replace)", "unknown"),
    "wraps-another-twice": ("@wraps(other)(replace)", "unknown"),
    "wraps-this": ("@wraps", "unknown"),
    "bare-cache": ("@lru_cache", "evidenced"),
    "empty-cache": ("@lru_cache()", "evidenced"),
    "cache-of-a-class": ("@lru_cache(maxsize=Quiet)", "unknown"),
    "cache-of-a-method": ("@lru_cache(maxsize=quiet.__call__)", "unknown"),
    "cache-of-a-method-by-place": ("@lru_cache(quiet.__call__)", "unknown"),
    "cache-with-computed-flag": ("@lru_cache(typed=bool(SIZE))", "evidenced"),
    "sized-cache": ("@lru_cache(128)", "evidenced"),
    "unlimited-cache": ("@lru_cache(maxsize=None, typed=True)", "evidenced"),
    "named-size": ("@lru_cache(SIZE)", "evidenced"),
    "computed-size": ("@lru_cache(maxsize=2 ** 10)", "evidenced"),
    "named-computed-size": ("@lru_cache(maxsize=SMALL)", "evidenced"),
    "wraps-another": ("@wraps(other)", "evidenced"),
}
_CLASS_FORMS = {
    "dataclass-of-another": ("@dataclasses.dataclass(Quiet)", "unknown"),
    "final-of-another": ("@typing.final(Quiet)", "unknown"),
    "dataclass-options": ("@dataclasses.dataclass(frozen=True)", "evidenced"),
    "bare-dataclass": ("@dataclasses.dataclass", "evidenced"),
}
_CLASS_SCOPES = {
    "rebound-static": (
        "staticmethod = replace\n@staticmethod\ndef go(): target()",
        "unknown",
    ),
    "rebound-class": (
        "classmethod = replace\n@classmethod\ndef go(cls): target()",
        "unknown",
    ),
    "defined-in-class": (
        "def staticmethod(f): return quiet\n@staticmethod\ndef go(): target()",
        "unknown",
    ),
    "imported-in-class": (
        "from .other import staticmethod\n@staticmethod\ndef go(): target()",
        "unknown",
    ),
    "bound-in-loop": (
        ("for staticmethod in [replace]:\n    @staticmethod\n    def go(): target()"),
        "unknown",
    ),
    "plain-static": ("@staticmethod\ndef go(): target()", "evidenced"),
    "bound-by-this-method": ("@cache\ndef cache(): ...", "missing"),
    "bound-afterwards": (
        "@staticmethod\ndef go(): target()\nstaticmethod = replace",
        "evidenced",
    ),
    "bound-by-lambda": (
        "key = lambda staticmethod: 1\n@staticmethod\ndef go(): target()",
        "evidenced",
    ),
}


@pytest.mark.parametrize("case", _CONDITIONAL_ROOTS.values(), ids=_CONDITIONAL_ROOTS)
def test_root_in_a_branch_may_not_exist(tmp_path: Path, case: tuple[str, str]) -> None:
    """The body proves nothing if the module may never bind the name."""
    source, expected = case
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("name", "is_replaceable"),
    [("app.Sometimes.run", True), ("app.Always.run", False), ("app.Always.may", True)],
)
def test_method_exists_only_with_its_class(
    tmp_path: Path, name: str, *, is_replaceable: bool
) -> None:
    """A method of a conditional class is found, but may not be there."""
    program = analyse(
        tmp_path,
        "import sys\n"
        "if sys.argv:\n    class Sometimes:\n        def run(self): ...\n"
        "class Always:\n    def run(self): ...\n"
        "    if sys.argv:\n        def may(self): ...\n",
    )
    resolver = Resolver(program.index, program.origins)
    found = resolver.lookup(name)
    assert found is not None, f"{name} names one definition"
    assert found.name == name, f"expected {name}, got {found.name}"
    assert found != UNBOUND, "an absent binding is not a definition"
    assert resolver.is_replaceable(name) is is_replaceable, name


@pytest.mark.parametrize("case", _FORMS.values(), ids=_FORMS)
def test_decorator_keeps_a_function_only_in_the_right_form(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """Called with a function, most decorators decorate that one instead."""
    decorator, expected = case
    source = f"{_DECORATORS}{decorator}\ndef run(): target()\n"
    assert call_outcome(tmp_path, source) == expected, decorator


@pytest.mark.parametrize("case", _CLASS_FORMS.values(), ids=_CLASS_FORMS)
def test_decorator_keeps_a_class_only_in_the_right_form(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """Called with a class, a decorator gives that class or an instance."""
    decorator, expected = case
    source = (
        f"{_DECORATORS}{decorator}\n"
        "class Service:\n    def go(self): target()\n"
        "def run(): Service().go()\n"
    )
    assert call_outcome(tmp_path, source) == expected, decorator


@pytest.mark.parametrize("case", _CLASS_SCOPES.values(), ids=_CLASS_SCOPES)
def test_class_body_names_its_own_decorators(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """A class body finds a name that it has bound before any outer one."""
    body, expected = case
    source = (
        f"{_DECORATORS}class Service:\n{textwrap.indent(body, '    ')}\n"
        f"def run(): Service.{'cache' if 'def cache' in body else 'go'}()\n"
    )
    assert call_outcome(tmp_path, source) == expected, body


def test_class_body_names_its_own_bases(tmp_path: Path) -> None:
    """A nested class can extend one that only its own class defines."""
    source = (
        "class Base:\n    def go(self): target()\n"
        "class Outer:\n"
        "    class Base:\n        def go(self): ...\n"
        "    class Service(Base): ...\n"
        "def run(): Outer.Service().go()\n"
    )
    assert call_outcome(tmp_path, source) != "evidenced", source


def test_unidentified_decorator_leaves_the_receiver_open(tmp_path: Path) -> None:
    """A decorator that the class rebinds can pass a method anything."""
    source = (
        "import builtins\n"
        "class Service:\n"
        "    staticmethod = builtins.staticmethod\n"
        "    @staticmethod\n"
        "    def go(other): other.stop()\n"
        "    def stop(self): ...\n"
        "class Other:\n    def stop(self): target()\n"
        "def run(): Service.go(Other())\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source
