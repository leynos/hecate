"""Index of the functions and classes in the scanned packages.

The index is built only for a project that declares obligations. It records
where each callable is defined and which attribute names could hold one, and
leaves the meaning of a name to :mod:`hecate.call_resolution`.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import typing as typ

from .call_stores import Source, Store, attribute_stores, method_sources
from .inner_names import class_body_uses, expression_names
from .scope_names import (
    branch_names,
    own_nodes,
    scope_bindings,
    statement_names,
)
from .source import parse_source

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from .imports import DiscoveredModule, Discovery

type FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dc.dataclass(frozen=True, slots=True, eq=False)
class FunctionInfo:
    """One function definition, compared by identity.

    Attributes
    ----------
    name : str
        The qualified name.
    module : str
        The module that holds the definition.
    node : FunctionNode
        The definition's syntax tree.
    source_path : Path
        The file that holds the definition.
    owner : str | None
        The qualified name of the class that defines this method.
    parent : FunctionInfo | None
        The function whose body defines this one.
    """

    name: str
    module: str
    node: FunctionNode
    source_path: Path
    owner: str | None = None
    parent: FunctionInfo | None = None


@dc.dataclass(frozen=True, slots=True, eq=False)
class ClassInfo:
    """One class definition and the methods its body defines.

    Attributes
    ----------
    name : str
        The qualified name.
    module : str
        The module that holds the definition.
    node : ast.ClassDef
        The definition's syntax tree.
    methods : dict[str, FunctionInfo]
        The methods by unqualified name.
    assigned : frozenset[str]
        The names that the body binds by other means than a function.
    """

    name: str
    module: str
    node: ast.ClassDef
    methods: dict[str, FunctionInfo] = dc.field(default_factory=dict)
    assigned: frozenset[str] = frozenset()

    def binds(self, name: str) -> bool:
        """Return whether the body defines a method or assigns an attribute.

        Parameters
        ----------
        name : str
            The unqualified name.

        Returns
        -------
        bool
            Whether the body binds the name in any way.
        """
        return name in self.methods or name in self.assigned


@dc.dataclass(slots=True)
class CallIndex:
    """Every callable definition in the scanned packages.

    Attributes
    ----------
    functions : dict[str, FunctionInfo]
        Functions and methods by qualified name.
    classes : dict[str, ClassInfo]
        Classes by qualified name.
    aliases : dict[str, ast.expr]
        Values of plain module-level assignments, by qualified name.
    by_name : dict[str, list[FunctionInfo]]
        Functions and methods by unqualified name.
    fields : set[str]
        Attribute names that a class or an assignment gives a value.
    stores : dict[str, set[Store]]
        The assignments to each attribute name.
    sources : dict[str, list[Source]]
        The places that read each attribute name.
    scopes : dict[ast.expr, FunctionInfo]
        The function that evaluates each expression inside one.
    shadowed : set[ast.Name]
        The names that a comprehension or a lambda binds for itself.
    class_uses : set[ast.Name]
        The names in a class body that the class has bound by then.
    rebound : set[str]
        Module names whose value depends on control flow or on a call.
    conditional : set[str]
        Module names and methods whose definition may not be in place, because
        a branch holds it or another statement replaces the method.
    """

    functions: dict[str, FunctionInfo] = dc.field(default_factory=dict)
    classes: dict[str, ClassInfo] = dc.field(default_factory=dict)
    aliases: dict[str, ast.expr] = dc.field(default_factory=dict)
    by_name: dict[str, list[FunctionInfo]] = dc.field(default_factory=dict)
    fields: set[str] = dc.field(default_factory=set)
    stores: dict[str, set[Store]] = dc.field(default_factory=dict)
    sources: dict[str, list[Source]] = dc.field(default_factory=dict)
    scopes: dict[ast.expr, FunctionInfo] = dc.field(default_factory=dict)
    shadowed: set[ast.Name] = dc.field(default_factory=set)
    class_uses: set[ast.Name] = dc.field(default_factory=set)
    rebound: set[str] = dc.field(default_factory=set)
    conditional: set[str] = dc.field(default_factory=set)


@dc.dataclass(frozen=True, slots=True)
class _Container:
    """Where a definition appears."""

    prefix: str
    source: DiscoveredModule
    owner: ClassInfo | None = None
    parent: FunctionInfo | None = None


def is_inner(index: CallIndex, name: ast.Name) -> bool:
    """Return whether a name belongs to an expression or a class body.

    Parameters
    ----------
    index : CallIndex
        The index that covers the module.
    name : ast.Name
        The use of the name.

    Returns
    -------
    bool
        ``True`` when no function or module binds what the name reads.
    """
    return name in index.shadowed or name in index.class_uses


def build_call_index(discoveries: tuple[Discovery, ...]) -> CallIndex:
    """Parse and index every discovered module.

    The first record for a dotted name wins, as it does for namespaces.

    Parameters
    ----------
    discoveries : tuple[Discovery, ...]
        The package roots that this run already walked.

    Returns
    -------
    CallIndex
        The index of every definition.

    Raises
    ------
    SourceError
        If a module cannot be read or parsed.
    """
    index = CallIndex()
    seen: set[str] = set()
    for discovery in discoveries:
        for source in discovery.modules:
            if source.module in seen:
                continue
            seen.add(source.module)
            _index_module(index, source)
    return index


def _index_module(index: CallIndex, source: DiscoveredModule) -> None:
    """Add one module's definitions, aliases and attribute names."""
    tree = parse_source(source.source_path)
    _index_body(index, tree.body, _Container(source.module, source))
    _index_module_names(index, tree, source.module)
    index.shadowed.update(expression_names(tree))
    for store in attribute_stores(tree):
        index.stores.setdefault(store.name, set()).add(store)
        index.fields.add(store.name)
    for read in method_sources(tree, source.module):
        index.sources.setdefault(read.name, []).append(read)
    for node in ast.walk(tree):
        match node:
            case ast.Global(names=names):
                index.rebound.update(f"{source.module}.{name}" for name in names)
            case ast.ClassDef(body=body):
                index.fields.update(_class_fields(body))


def _index_module_names(index: CallIndex, tree: ast.Module, module: str) -> None:
    """Record module aliases, and the names whose value is in doubt."""
    bound: set[str] = set()
    for name, value in statement_names(tree.body):
        qualified = f"{module}.{name}"
        if qualified in bound:
            index.rebound.add(qualified)
        bound.add(qualified)
        if value is not None:
            index.aliases[qualified] = value
    index.conditional.update(f"{module}.{name}" for name in branch_names(tree.body))


def _class_fields(body: list[ast.stmt]) -> cabc.Iterator[str]:
    """Yield the names a class body declares, or binds other than by ``def``."""
    yield from (name for name, _ in scope_bindings(body, functions=False))
    for node in own_nodes(body):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            yield node.target.id


def _index_body(
    index: CallIndex, body: cabc.Iterable[ast.AST], container: _Container
) -> None:
    """Index the definitions a body makes, at any level of control flow."""
    for node in own_nodes(body):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            _index_function(index, node, container)
        elif isinstance(node, ast.ClassDef):
            _index_class(index, node, container)


def _index_function(
    index: CallIndex, node: FunctionNode, container: _Container
) -> None:
    """Index one function and the definitions nested in it."""
    owner = container.owner
    info = FunctionInfo(
        name=f"{container.prefix}.{node.name}",
        module=container.source.module,
        node=node,
        source_path=container.source.source_path,
        owner=owner.name if owner else None,
        parent=container.parent,
    )
    index.functions[info.name] = info
    index.by_name.setdefault(node.name, []).append(info)
    if owner is not None:
        owner.methods[node.name] = info
    # A nested function takes over its own body afterwards, which leaves its
    # defaults and decorators here, where Python evaluates them.
    for statement in node.body:
        expressions = (
            item for item in ast.walk(statement) if isinstance(item, ast.expr)
        )
        index.scopes.update(dict.fromkeys(expressions, info))
    nested = _Container(f"{info.name}.<locals>", container.source, parent=info)
    _index_body(index, node.body, nested)


def _index_class(index: CallIndex, node: ast.ClassDef, container: _Container) -> None:
    """Index one class and its methods."""
    assigned = frozenset(name for name, _ in scope_bindings(node.body, functions=False))
    info = ClassInfo(
        name=f"{container.prefix}.{node.name}",
        module=container.source.module,
        node=node,
        assigned=assigned,
    )
    index.classes[info.name] = info
    index.class_uses.update(class_body_uses(node.body))
    nested = _Container(
        info.name, container.source, owner=info, parent=container.parent
    )
    _index_body(index, node.body, nested)
    doubtful = {*branch_names(node.body), *assigned} & info.methods.keys()
    index.conditional.update(info.methods[name].name for name in doubtful)
