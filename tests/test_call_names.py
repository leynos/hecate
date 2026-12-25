"""Check the helpers that tell what a name, or its decorator, stands for."""

from __future__ import annotations

import ast
import typing as typ

import pytest
from call_fixtures import analyse

from hecate.call_decorators import decorator_names, replaces_class, replaces_function
from hecate.call_kinds import is_always_true
from hecate.call_recording import SiteRecorder
from hecate.call_refs import Opaque, Scope
from hecate.call_resolution import Resolver
from hecate.call_sites import Use
from hecate.call_supply import is_outside
from hecate.inner_names import class_body_uses, expression_names
from hecate.scope_names import (
    annotated_names,
    declared_names,
    header_parts,
    own_nodes,
    rebound_names,
)
from hecate.settled_names import SettledNames

if typ.TYPE_CHECKING:
    from pathlib import Path

_DEFINITIONS = """
import abc, dataclasses, functools
from other import wrap
def scanned(item): return item
class Meta(type): ...

@functools.cache
@wrap
def outside(): ...
@scanned
def inside(): ...
@dataclasses.dataclass(frozen=True)
class Data: ...
@wrap
class Wrapped: ...
class Abstract(metaclass=abc.ABCMeta): ...
class Made(metaclass=Meta): ...
class Bare: ...
class Sized:
    def __len__(self): ...
class Unmade:
    def __new__(cls): ...
async def coroutine(): ...
def plain(): ...
"""


def _resolver(root: Path, source: str = _DEFINITIONS) -> Resolver:
    """Return a resolver for one module, ``app``."""
    program = analyse(root, source)
    return Resolver(program.index, program.origins)


def test_decorators_outside_the_scan_have_names(tmp_path: Path) -> None:
    """A scanned decorator has none, because it could do anything."""
    resolver = _resolver(tmp_path)
    found = {
        name: [*decorator_names(function.node, Scope("app"), resolver.resolve)]
        for name, function in resolver.index.functions.items()
    }
    assert found["app.outside"] == ["functools.cache", "other.wrap"], found
    assert found["app.inside"] == [None], found


def test_only_a_scanned_decorator_supplies_another_function(tmp_path: Path) -> None:
    """One outside the scan knows of no other scanned function."""
    resolver = _resolver(tmp_path)
    found = {
        name
        for name, function in resolver.index.functions.items()
        if replaces_function(function.node, Scope("app"), resolver.resolve)
    }
    assert found == {"app.inside"}, found


def test_unknown_class_decorator_or_scanned_metaclass_replaces(tmp_path: Path) -> None:
    """``dataclass`` and ``ABCMeta`` keep the class as its body shows it."""
    resolver = _resolver(tmp_path)
    found = {
        name
        for name, cls in resolver.index.classes.items()
        if replaces_class(cls.node, Scope("app"), resolver.resolve)
    }
    assert found == {"app.Wrapped", "app.Made"}, found


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("wrap", True),
        ("wrap(1, key='x')", True),
        ("wrap(plain).method", True),
        ("wrap(plain)", False),
        ("wrap(wrap(plain))", False),
        ("[plain]", False),
        ("plain", False),
        ("Bare()", False),
        ("unknown", False),
    ],
)
def test_outside_value_may_hold_what_its_maker_received(
    tmp_path: Path, value: str, *, expected: bool
) -> None:
    """Only a method of the made object is taken not to return it."""
    resolver = _resolver(tmp_path)
    refs = resolver.resolve(ast.parse(value, mode="eval").body, Scope("app"))
    assert is_outside(refs, resolver.resolve) is expected, value


@pytest.mark.parametrize(
    ("callee", "expected"),
    [
        ("coroutine", True),
        ("Bare", True),
        ("plain", False),
        ("Sized", False),
        ("Unmade", False),
        ("unknown", False),
    ],
)
def test_truth_of_a_result_is_certain_only_without_a_method(
    tmp_path: Path, callee: str, *, expected: bool
) -> None:
    """``__len__`` can make an instance false, as ``__bool__`` can."""
    resolver = _resolver(tmp_path)
    refs = resolver.resolve(ast.Name(callee, ast.Load()), Scope("app"))
    assert is_always_true(refs, resolver) is expected, callee


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("@d\ndef f(a: n = b, *, c=e) -> n: body", ["d", "b", "e"]),
        ("@d\nclass C(b, metaclass=m): body", ["d", "b", "m"]),
        ("lambda a=b: body", ["b"]),
    ],
)
def test_header_belongs_to_the_enclosing_scope(
    source: str, expected: list[str]
) -> None:
    """Neither the body nor an annotation does."""
    body = ast.parse(source).body
    names = [node.id for node in own_nodes(body) if isinstance(node, ast.Name)]
    assert names == expected, source
    definition = body[0].value if isinstance(body[0], ast.Expr) else body[0]
    assert isinstance(definition, ast.FunctionDef | ast.ClassDef | ast.Lambda), (
        "each program holds one definition"
    )
    assert [ast.unparse(part) for part in header_parts(definition)] == expected, source


@pytest.mark.parametrize(
    ("source", "columns"),
    [
        ("[a for a in a]", [1, 7]),
        ("[a for b in c for a in a]", [1, 18, 23]),
        ("[a for b[a] in c]", []),
        ("[a for b in c]; a", []),
        ("lambda a: a", [10]),
        ("lambda a=a: a", [12]),
        ("lambda *a, b=a: (a, b)", [17]),
        ("lambda: (a := 1) or a", [9, 20]),
        ("lambda: [a := b for b in c] and a", [9, 32]),
        ("lambda: [b for a in c] and a", [15]),
        ("lambda b: a", []),
        ("lambda: lambda a: a", [18]),
        ("lambda: lambda b=(a := 1): a", [18, 27]),
    ],
)
def test_expression_owns_what_it_binds(source: str, columns: list[int]) -> None:
    """An iterable, a default and what a subscript reads can belong outside."""
    names = expression_names(ast.parse(source))
    found = sorted(name.col_offset for name in names if name.id == "a")
    assert found == columns, source


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        ("a", []),
        ("a = 1\na", [2]),
        ("a\na = 1", []),
        ("@a\ndef a(): ...", []),
        ("def a(): ...\n@a.setter\ndef a(b=a): ...", [2, 3]),
        ("import a\nclass b(a): ...", [2]),
        ("for a in b:\n    a", [2]),
        ("a = 1\ndef b(): a", []),
        ("a: int\na", []),
        ("b = lambda a: a\na", []),
    ],
)
def test_class_reads_what_it_has_bound(body: str, lines: list[int]) -> None:
    """A name belongs to the class only after the class binds it."""
    names = class_body_uses(ast.parse(body).body)
    found = sorted(name.lineno for name in names if name.id == "a")
    assert found == lines, body


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("a: int", {"a"}),
        ("a: int = 1", {"a"}),
        ("if b:\n    a: int", {"a"}),
        ("(a): int", set()),
        ("a.b: int", set()),
        ("def b():\n    a: int", set()),
    ],
)
def test_annotation_declares_a_plain_name(body: str, expected: set[str]) -> None:
    """Parentheses keep the target from belonging to the scope."""
    assert annotated_names(own_nodes(ast.parse(body).body)) == expected, body


def test_declarations_are_listed_by_kind() -> None:
    """``global`` and ``nonlocal`` are asked for separately."""
    nodes = [*ast.walk(ast.parse("global a, b\nnonlocal c"))]
    assert declared_names(nodes, (ast.Global,)) == {"a", "b"}, "two globals"
    assert declared_names(nodes, (ast.Nonlocal,)) == {"c"}, "one nonlocal"


def test_nested_scope_rebinds_only_what_it_binds() -> None:
    """Declaring a name ``nonlocal`` in order to read it changes nothing."""
    source = (
        "def f(a, b, c):\n    c = 1\n    def look():\n        nonlocal a\n        a\n"
        "    def swap():\n        nonlocal b\n        b = 1\n        d = 2\n"
    )
    (function,) = ast.parse(source).body
    assert rebound_names(function) == {"b"}, "only one name is bound again"


def test_binding_lasts_as_long_as_its_region(tmp_path: Path) -> None:
    """A name that ``del`` mentions is never sure to have a value."""
    resolver = _resolver(tmp_path, "def run(x, y):\n    del y\n    z = 1\n")
    names = SettledNames(resolver, resolver.index.functions["app.run"])
    assert names.is_bound("x"), "a parameter has a value from the start"
    assert not names.is_bound("y"), "a statement deletes this parameter"
    with names.region():
        names.assign("z")
        assert names.is_bound("z"), "the binding covers the rest of its branch"
    assert not names.is_bound("z"), "the branch may not have run"


def test_one_expression_is_written_out_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unidentified call adds a site for every method it could reach."""
    methods = "".join(f"    def hook{number}(self): ...\n" for number in range(5))
    source = f"from other import Base\nclass Child(Base):\n{methods}"
    recorder = SiteRecorder(_resolver(tmp_path, source))
    node = ast.parse("value.start()", mode="eval").body
    written: list[ast.AST] = []
    unparse = ast.unparse

    def count(item: ast.AST) -> str:
        """Note each expression that is written out."""
        written.append(item)
        return unparse(item)

    monkeypatch.setattr(ast, "unparse", count)
    recorder.record((Opaque("start"),), Use.CALL, node, is_settled=True)
    assert len(recorder.sites) == 5, "each hook must have a site"
    assert len(written) == 1, "the hooks must share one text"
