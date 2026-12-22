"""Index of the functions and classes in the scanned packages.

The index is built only for a project that declares obligations. It records
where each callable is defined and which attribute names could hold one, and
leaves the meaning of a name to :mod:`hecate.call_resolution`.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import typing as typ

from .source import parse_source

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from .imports import DiscoveredModule, Discovery

type FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

_NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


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
    """

    name: str
    module: str
    node: ast.ClassDef
    methods: dict[str, FunctionInfo] = dc.field(default_factory=dict)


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
    rebound : set[str]
        Module names whose value depends on control flow or on a call.
    """

    functions: dict[str, FunctionInfo] = dc.field(default_factory=dict)
    classes: dict[str, ClassInfo] = dc.field(default_factory=dict)
    aliases: dict[str, ast.expr] = dc.field(default_factory=dict)
    by_name: dict[str, list[FunctionInfo]] = dc.field(default_factory=dict)
    fields: set[str] = dc.field(default_factory=set)
    rebound: set[str] = dc.field(default_factory=set)


@dc.dataclass(frozen=True, slots=True)
class _Container:
    """Where a definition appears."""

    prefix: str
    source: DiscoveredModule
    owner: ClassInfo | None = None
    parent: FunctionInfo | None = None


def own_nodes(roots: cabc.Iterable[ast.AST]) -> cabc.Iterator[ast.AST]:
    """Yield nodes in source order without entering a nested scope's body.

    Parameters
    ----------
    roots : cabc.Iterable[ast.AST]
        The nodes to start from.

    Yields
    ------
    ast.AST
        A node. A nested definition is yielded, because it binds a name.
    """
    pending = list(roots)[::-1]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _NESTED_SCOPES):
            pending.extend([*ast.iter_child_nodes(node)][::-1])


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
    for node in ast.walk(tree):
        match node:
            case ast.Attribute(attr=name, ctx=ast.Store()):
                index.fields.add(name)
            case ast.Global(names=names):
                index.rebound.update(f"{source.module}.{name}" for name in names)
            case ast.ClassDef(body=body):
                index.fields.update(_class_fields(body))


def _index_module_names(index: CallIndex, tree: ast.Module, module: str) -> None:
    """Record module aliases and the names that more than one statement binds."""
    bound: set[str] = set()
    for node in own_nodes(tree.body):
        alias = plain_assignment(node)
        name = _defined_name(node) if alias is None else alias[0].id
        if name is None:
            continue
        qualified = f"{module}.{name}"
        if qualified in bound:
            index.rebound.add(qualified)
        bound.add(qualified)
        if alias is not None:
            index.aliases[qualified] = alias[1]


def _defined_name(node: ast.AST) -> str | None:
    """Return the name a definition binds, ignoring ``typing.overload`` stubs."""
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return None
    decorators = {
        ast.unparse(item).rsplit(".", maxsplit=1)[-1] for item in node.decorator_list
    }
    return None if "overload" in decorators else node.name


def plain_assignment(node: ast.AST) -> tuple[ast.Name, ast.expr] | None:
    """Return the parts of an assignment to one plain name.

    Parameters
    ----------
    node : ast.AST
        The statement to examine.

    Returns
    -------
    tuple[ast.Name, ast.expr] | None
        The target and the value, or ``None`` for any other statement.
    """
    match node:
        case ast.Assign(targets=[ast.Name() as target], value=value):
            return target, value
        case ast.AnnAssign(target=ast.Name() as target, value=ast.expr() as value):
            return target, value
        case ast.NamedExpr(target=target, value=value):
            return target, value
        case _:
            return None


def _class_fields(body: list[ast.stmt]) -> cabc.Iterator[str]:
    """Yield the names a class body declares or assigns directly."""
    for node in body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        yield from (target.id for target in targets if isinstance(target, ast.Name))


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
    nested = _Container(f"{info.name}.<locals>", container.source, parent=info)
    _index_body(index, node.body, nested)


def _index_class(index: CallIndex, node: ast.ClassDef, container: _Container) -> None:
    """Index one class and its methods."""
    info = ClassInfo(
        name=f"{container.prefix}.{node.name}",
        module=container.source.module,
        node=node,
    )
    index.classes[info.name] = info
    nested = _Container(
        info.name, container.source, owner=info, parent=container.parent
    )
    _index_body(index, node.body, nested)
