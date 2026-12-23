"""Test which uses of a callable the flow and resolution rules reach."""

from __future__ import annotations

import typing as typ

import pytest

from tests.call_fixtures import body_outcome, call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_BODIES = {
    "while-false": ("while False:\n    target()", "missing"),
    "while-else": ("while x:\n    pass\nelse:\n    target()", "evidenced"),
    "handler-of-harmless-suite": (
        "try:\n    return\nexcept ValueError:\n    target()",
        "missing",
    ),
    "chained-operand": ("0 < x < target()", "evidenced"),
    "break-leaves-endless-loop": (
        "while True:\n    if x:\n        break\ntarget()",
        "evidenced",
    ),
    "inner-break-stays-inside": (
        "while True:\n    for y in x:\n        break\ntarget()",
        "missing",
    ),
    "after-continue": ("for y in x:\n    continue\n    target()", "missing"),
    "after-loop-with-continue": ("for y in x:\n    continue\ntarget()", "evidenced"),
    "both-branches-return": (
        "if x:\n    return\nelse:\n    return\ntarget()",
        "missing",
    ),
    "one-branch-returns": ("if x:\n    return\ntarget()", "evidenced"),
    "after-exit": ("sys.exit()\ntarget()", "missing"),
    "after-raise": ("raise ValueError(target())", "evidenced"),
    "handler": (
        "try:\n    return x()\nexcept ValueError:\n    target()",
        "evidenced",
    ),
    "exhaustive-match": (
        "match x:\n    case 1:\n        return\n    case _:\n        return\ntarget()",
        "missing",
    ),
    "open-match": ("match x:\n    case 1:\n        return\ntarget()", "evidenced"),
    "disabled-guard": ("match x:\n    case 1 if False:\n        target()", "missing"),
    "type-checking": ("if typing.TYPE_CHECKING:\n    target()", "missing"),
    "short-circuit": ("False and target()", "missing"),
    "conditional-expression": ("y = target() if x else None", "evidenced"),
    "dead-arm": ("y = target() if False else None", "missing"),
    "comprehension": ("y = [target() for z in x]", "evidenced"),
    "generator-expression-unused": ("y = (target() for z in x)", "unknown"),
    "generator-expression-consumed": ("sum(target() for z in x)", "evidenced"),
    "generator-expression-iterated": (
        "for y in (target() for z in x): ...",
        "evidenced",
    ),
    "generator-expression-source": ("y = (z for z in target())", "evidenced"),
    "generator-expression-as-start": ("sum([], (target() for z in x))", "unknown"),
    "generator-expression-false-filter": (
        "list(target() for z in x if False)",
        "missing",
    ),
    "generator-expression-open-filter": (
        "list(target() for z in x if z)",
        "evidenced",
    ),
    "comprehension-filter-order": (
        "[z for y in x if False for z in target()]",
        "missing",
    ),
    "comprehension-shadows-target": ("[target() for target in x]", "unknown"),
    "assert-false": ("assert False\ntarget()", "missing"),
    "assert-open": ("assert x\ntarget()", "evidenced"),
    "type-alias": ("type T = target()", "missing"),
    "class-body": ("class A:\n    y = target()", "unknown"),
    "match-stops-at-wildcard": (
        "match x:\n    case _ if True:\n        return\n    case _:\n        target()",
        "missing",
    ),
    "match-continues-after-pattern": (
        "match x:\n    case 1 if True:\n        return\n    case _:\n        target()",
        "evidenced",
    ),
    "match-falls-past-open-guard": (
        "match x:\n    case _ if x:\n        return\ntarget()",
        "evidenced",
    ),
    "typing-guard": ("if typing.TYPE_CHECKING:\n    target()", "missing"),
    "typing-guard-imported": (
        "from typing import TYPE_CHECKING as T\nif T:\n    target()",
        "missing",
    ),
    "typing-guard-lookalike": (
        "if x.TYPE_CHECKING:\n    target()",
        "evidenced",
    ),
    "closure-before-binding": (
        "def g():\n    start()\ng()\nstart = target",
        "unknown",
    ),
    "closure-over-unsettled-alias": (
        "if x:\n    a = target\nb = a\ndef g():\n    b()\ng()",
        "unknown",
    ),
    "closure-over-earlier-helper": (
        "def h():\n    target()\ndef g():\n    h()\ng()",
        "evidenced",
    ),
    "closure-rebinds-name": (
        ("a = target\ndef g():\n    nonlocal a\n    a = print\ng()\na()"),
        "unknown",
    ),
    "generator-expression-compared": ("max((target() for z in x), x)", "unknown"),
    "alias-from-other-branch": (
        "if x:\n    start = target\nelse:\n    start()",
        "unknown",
    ),
    "alias-from-same-branch": ("if x:\n    start = target\n    start()", "evidenced"),
    "alias-from-loop": ("for y in x:\n    start = target\nstart()", "unknown"),
    "alias-before-loop": ("start = target\nfor y in x:\n    start()", "evidenced"),
    "alias-of-unsettled-alias": (
        "if x:\n    a = target\nb = a\nb()",
        "unknown",
    ),
    "alias-after-suppressed-block": (
        (
            "import contextlib\nwith contextlib.suppress(ValueError):\n"
            "    start = target\nstart()"
        ),
        "unknown",
    ),
    "import-in-branch": (
        "if x:\n    from app.main import target as t\nt()",
        "unknown",
    ),
    "local-import": ("from app.main import target as t\nt()", "evidenced"),
    "closure-over-branch": (
        "if x:\n    start = target\ndef g():\n    start()\ng()",
        "unknown",
    ),
    "closure-over-suite": (
        "start = target\ndef g():\n    start()\ng()",
        "evidenced",
    ),
    "argument": ("print(target())", "evidenced"),
    "default-of-nested-function": ("def g(y=target()): ...", "evidenced"),
    "nested-function-unused": ("def g():\n    target()", "missing"),
    "nested-function-called": ("def g():\n    target()\ng()", "evidenced"),
    "lambda-unused": ("y = lambda: target()", "unknown"),
    "partial": ("functools.partial(target, 1)()", "evidenced"),
    "callback-to-library": ("sorted(x, key=target)", "unknown"),
    "shadowed-by-parameter": ("x()", "unknown"),
    "rebound-locally": ("target = x\ntarget()", "unknown"),
    "suppressed-raise": (
        (
            "import contextlib\nwith contextlib.suppress(ValueError):\n"
            "    raise ValueError\ntarget()"
        ),
        "evidenced",
    ),
}


@pytest.mark.parametrize("case", _BODIES.values(), ids=_BODIES.keys())
def test_reachability_follows_statement_order(
    tmp_path: Path, case: tuple[str, str]
) -> None:
    """Only a use that control can reach counts as evidence."""
    body, expected = case
    assert body_outcome(tmp_path, body) == expected, body


_MODULES = {
    "module-alias": ("start = target\ndef run():\n    start()", "evidenced"),
    "alias-bound-twice": (
        "start = print\nstart = target\ndef run():\n    start()",
        "unknown",
    ),
    "conditional-definition": (
        (
            "if sys.argv:\n    def go():\n        target()\n"
            "else:\n    def go(): ...\ndef run():\n    go()"
        ),
        "unknown",
    ),
    "overloaded": (
        (
            "@typing.overload\ndef go(x: int): ...\n@typing.overload\n"
            "def go(x: str): ...\ndef go(x):\n    target()\ndef run():\n    go(1)"
        ),
        "evidenced",
    ),
    "global-rebinding": (
        (
            "def go():\n    target()\ndef swap():\n    global go\n    go = print\n"
            "def run():\n    go()"
        ),
        "unknown",
    ),
    "self-referential-alias": ("a = b\nb = a\ndef run():\n    a()", "unknown"),
    "cyclic-bases": (
        "class A(B): ...\nclass B(A): ...\ndef run():\n    A().go()",
        "unknown",
    ),
    "inherited-from-outside": (
        (
            "import threading\nclass A(threading.Thread):\n    def run(self):\n"
            "        target()\ndef run(worker):\n    worker.start()"
        ),
        "unknown",
    ),
    "inherited-from-outside-instance": (
        (
            "import threading\nclass B(threading.Thread): ...\nclass A(B):\n"
            "    def run(self):\n        target()\ndef run():\n    A().start()"
        ),
        "unknown",
    ),
    "inherited-from-protocol": (
        (
            "import typing\nclass A(typing.Protocol[T]):\n    def go(self):\n"
            "        target()\ndef run(worker):\n    worker.start()"
        ),
        "missing",
    ),
    "external-method": ("def run(worker):\n    worker.start()", "missing"),
    "constructor": (
        "class A:\n    def __init__(self):\n        target()\ndef run():\n    A()",
        "evidenced",
    ),
    "callable-instance": (
        "class A:\n    def __call__(self):\n        target()\ndef run():\n    A()()",
        "evidenced",
    ),
    "classmethod": (
        (
            "class A:\n    @classmethod\n    def make(cls):\n        cls.go()\n"
            "    @staticmethod\n    def go():\n        target()\n"
            "def run():\n    A.make()"
        ),
        "evidenced",
    ),
    "field-callback": (
        (
            "class A:\n    def __init__(self, hook):\n        self.hook = hook\n"
            "    def go(self):\n        self.hook()\ndef run():\n    A(target).go()"
        ),
        "unknown",
    ),
    "generator-unused": (
        "def go():\n    target()\n    yield\ndef run():\n    go()",
        "missing",
    ),
    "generator-iterated": (
        "def go():\n    target()\n    yield\ndef run():\n    for _ in go(): ...",
        "evidenced",
    ),
}


@pytest.mark.parametrize("case", _MODULES.values(), ids=_MODULES.keys())
def test_resolution_never_guesses(tmp_path: Path, case: tuple[str, str]) -> None:
    """A name that could hold several values is undecided, not assumed."""
    source, expected = case
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("assert x, target()", "evidenced"),
        ("assert True, target()", "missing"),
        ("assert False, target()", "evidenced"),
        ("class A(target()): ...", "evidenced"),
        ("class A(metaclass=target()): ...", "evidenced"),
        ("isinstance(1, target())", "evidenced"),
        ("issubclass(int, (int, target()))", "evidenced"),
        ("f = lambda y=target(): y", "evidenced"),
        ("def g(y: target()) -> None: ...", "unknown"),
        ("def g() -> target(): ...", "unknown"),
        ("try:\n    x()\nexcept target(): ...", "evidenced"),
        ("with x as x[target()]: ...", "evidenced"),
        ("for x[target()] in x: ...", "evidenced"),
        ("[y for x[target()] in x]", "evidenced"),
        ("y = (z for x[target()] in x)", "unknown"),
    ],
)
def test_call_nested_in_syntax_is_found(
    tmp_path: Path, body: str, expected: str
) -> None:
    """A call counts wherever Python evaluates one, and only there."""
    assert body_outcome(tmp_path, body) == expected, body


@pytest.mark.parametrize(
    "body",
    [
        "isinstance(x, A)",
        "issubclass(x, (int, A))",
        "class B(A): ...",
        "x: A | int = 1",
    ],
)
def test_naming_a_class_does_not_use_it(tmp_path: Path, body: str) -> None:
    """A class named as a type cannot run what its constructor calls."""
    header = "class A:\n    def __init__(self):\n        target()\n"
    source = f"{header}def run(x):\n    {body}\n"
    assert call_outcome(tmp_path, source) == "missing", source


@pytest.mark.parametrize("empty", ["()", "[]", "{}", "''", "b''", "(y := ())"])
@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("for x in {}:\n    target()", "missing"),
        ("for x in {}: ...\nelse:\n    target()", "evidenced"),
        ("for x in {}:\n    return\ntarget()", "evidenced"),
        ("[target() for x in {}]", "missing"),
        ("list(target() for x in {})", "missing"),
        ("[target() for y in x for z in {}]", "missing"),
        ("if {}:\n    target()", "missing"),
    ],
)
def test_empty_literal_has_no_items(
    tmp_path: Path, template: str, empty: str, expected: str
) -> None:
    """A loop over an empty literal skips its body but runs its ``else``."""
    assert body_outcome(tmp_path, template.replace("{}", empty, 1)) == expected, (
        f"{template!r} over {empty!r}"
    )


@pytest.mark.parametrize(
    ("literal", "expected"),
    [("(*x,)", "evidenced"), ("{**x}", "evidenced"), ("(*x, 1)", "missing")],
)
def test_unpacked_literal_may_be_empty(
    tmp_path: Path, literal: str, expected: str
) -> None:
    """Unpacking alone does not show that a literal holds an item."""
    body = f"for y in {literal}:\n    return\ntarget()"
    assert body_outcome(tmp_path, body) == expected, literal
