"""Resolve literal importlib calls without executing code or creating bindings.

Index the whole scope before checking its calls. A later assignment can make
a name local even when it follows the call. Only an unconditional import with
no competing definition can establish the identity of a loader.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import itertools
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dc.dataclass(frozen=True, slots=True)
class LiteralImport:
    """A dependency at a call site, with no implied namespace export.

    Attributes
    ----------
    target : str
        Absolute dotted module name.
    lineno : int
        One-based line of the call.
    col_offset : int
        Zero-based UTF-8 byte offset on that line.
    """

    target: str
    lineno: int
    col_offset: int


type _Scope = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
type _Loader = typ.Literal["module", "function"]


@dc.dataclass(frozen=True, slots=True)
class _Binding:
    """An unconditional loader import with its original source position."""

    kind: _Loader
    position: tuple[int, int]

    def precedes(self, kind: _Loader, position: tuple[int, int]) -> bool:
        """Check that a call uses this spelling after the import."""
        return self.kind == kind and self.position < position


type _Bindings = dict[str, _Binding | None]


def _imports(
    node: ast.Import | ast.ImportFrom,
) -> cabc.Iterator[tuple[str, _Loader | None]]:
    """Yield each bound name and loader kind, if any, for an import."""
    for alias in node.names:
        if isinstance(node, ast.Import):
            name = alias.asname or alias.name.partition(".")[0]
            yield name, "module" if alias.name == "importlib" else None
        else:
            is_loader = (node.level, node.module, alias.name) == (
                0,
                "importlib",
                "import_module",
            )
            yield alias.asname or alias.name, "function" if is_loader else None


def _shadow(node: ast.AST) -> str | None:
    """Return a local name that could hide a loader, such as a pattern capture."""
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return name
        case (
            ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.ClassDef()
            | ast.TypeVar()
            | ast.TypeVarTuple()
            | ast.ParamSpec()
        ):
            return node.name
        case ast.MatchAs() | ast.MatchStar() | ast.ExceptHandler():
            return node.name
        case ast.MatchMapping():
            return node.rest
        case ast.arg():
            return node.arg
        case _:
            return None


def _outer_expressions(node: ast.AST) -> cabc.Iterator[ast.AST]:
    """Visit defaults and decorators in the enclosing namespace."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        yield from node.args.defaults
        yield from (arg for arg in node.args.kw_defaults if arg is not None)
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        yield from node.decorator_list


def _nodes(scope: _Scope) -> cabc.Iterator[ast.AST]:
    """Yield names, calls and child scopes without entering nested bodies."""
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        yield from (
            arg for arg in ast.iter_child_nodes(scope.args) if isinstance(arg, ast.arg)
        )
    if not isinstance(scope, ast.Module):
        yield from scope.type_params
    yield from _walk(list(scope.body))


def _walk(pending: list[ast.AST]) -> cabc.Iterator[ast.AST]:
    """Traverse a body or class header without crossing a scope boundary."""
    while pending:
        node = pending.pop()
        yield node
        if isinstance(
            node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda
        ):
            pending.extend(_outer_expressions(node))
        elif isinstance(node, ast.TypeAlias):
            # Only the alias name binds here. Its value has a deferred scope.
            yield node.name
        elif not isinstance(
            node, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
        ):
            pending.extend(ast.iter_child_nodes(node))


def _definitions(
    node: ast.AST, direct: set[ast.stmt]
) -> cabc.Iterator[tuple[str, _Binding | None]]:
    """Treat conditional imports as shadows even if they name importlib."""
    if isinstance(node, ast.Import | ast.ImportFrom):
        position = (node.lineno, node.col_offset)
        for name, kind in _imports(node):
            binding = _Binding(kind, position) if kind and node in direct else None
            yield name, binding
    elif (name := _shadow(node)) is not None:
        yield name, None


def _declarations(nodes: cabc.Iterable[ast.AST]) -> set[ast.AST]:
    """Annotation-only targets have Store context but receive no value."""
    return {
        node.target
        for node in nodes
        if isinstance(node, ast.AnnAssign) and node.value is None
    }


def _bindings(nodes: list[ast.AST], scope: _Scope) -> _Bindings:
    """Exclude multiply defined names regardless of traversal order."""
    direct = set(scope.body)
    declarations = _declarations(nodes)
    bindings: _Bindings = {}
    definitions = (
        _definitions(node, direct) for node in nodes if node not in declarations
    )
    for name, binding in itertools.chain.from_iterable(definitions):
        bindings[name] = None if name in bindings else binding
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        # Function declarations hide outer values but retain local imports.
        local_names = (item.id for item in declarations if isinstance(item, ast.Name))
        return dict.fromkeys(local_names) | bindings
    return bindings


def _name_argument(call: ast.Call) -> ast.expr | None:
    """Match the two import_module parameters without expanding arguments."""
    match call.args, call.keywords:
        case [name], [] | [ast.keyword(arg="package")]:
            return name
        case [name, package], [] if not isinstance(package, ast.Starred):
            return name
        case [], [ast.keyword(arg="name", value=name)]:
            return name
        case [], [ast.keyword(arg="name", value=name), ast.keyword(arg="package")]:
            return name
        case [], [ast.keyword(arg="package"), ast.keyword(arg="name", value=name)]:
            return name
        case _:
            return None


def _target(call: ast.Call) -> str | None:
    """Accept only absolute dotted identifiers in a literal string."""
    match _name_argument(call):
        case ast.Constant(value=str() as value) if all(
            map(str.isidentifier, value.split("."))
        ):
            return value
        case _:
            return None


def _loader(func: ast.expr) -> tuple[str, _Loader] | None:
    """Recognize a bare function alias or a module alias with import_module."""
    match func:
        case ast.Name(id=name):
            return name, "function"
        case ast.Attribute(value=ast.Name(id=name), attr="import_module"):
            return name, "module"
        case _:
            return None


def _resolve(call: ast.Call, bindings: _Bindings) -> LiteralImport | None:
    """Resolve a call only when the loader precedes it in the source."""
    loader = _loader(call.func)
    if loader is None:
        return None
    name, kind = loader
    binding = bindings.get(name)
    position = (call.lineno, call.col_offset)
    if not binding or not binding.precedes(kind, position):
        return None
    target = _target(call)
    return LiteralImport(target, *position) if target else None


def _loader_aliases(tree: ast.Module) -> dict[_Loader, set[str]]:
    """Group loader spellings that may share a mutated importlib module."""
    aliases: dict[_Loader, set[str]] = {"module": set(), "function": set()}
    imports = (
        node for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)
    )
    for name, kind in itertools.chain.from_iterable(map(_imports, imports)):
        if kind is not None:
            aliases[kind].add(name)
    return aliases


def _uncertain(tree: ast.Module) -> set[str]:
    """Account for writes across scopes without simulating execution."""
    names: set[str] = set()
    writes: set[str] = set()
    declarations = _declarations(ast.walk(tree))
    for node in ast.walk(tree):
        match node:
            case ast.Global() | ast.Nonlocal():
                names.update(node.names)
            # Assignment expressions can escape comprehension scope.
            case ast.NamedExpr(target=ast.Name(id=name)):
                names.add(name)
            case ast.Attribute(
                value=ast.Name(id=name),
                attr="import_module",
                ctx=ast.Store() | ast.Del(),
            ) if node not in declarations:
                writes.add(name)
    if writes:
        aliases = _loader_aliases(tree)
        if writes & aliases["module"]:
            names.update(aliases["module"], aliases["function"])
    return names


def _class_bindings(node: ast.ClassDef, outer: _Bindings) -> _Bindings:
    """Keep type parameters in scope even when methods skip class attributes."""
    return outer | dict.fromkeys(filter(None, map(_shadow, node.type_params)))


def _base_imports(node: ast.ClassDef, outer: _Bindings) -> cabc.Iterator[LiteralImport]:
    """Resolve bases before class attributes exist, including metaclass arguments."""
    bindings = _class_bindings(node, outer)
    for expr in _walk([*node.bases, *node.keywords]):
        if isinstance(expr, ast.Call) and (edge := _resolve(expr, bindings)):
            yield edge


def collect_literal_imports(tree: ast.Module) -> list[LiteralImport]:
    """Find supported absolute importlib dependencies in parsed source.

    For example, a call through an imported alias of ``import_module``
    contributes a dependency at the call site without exporting the target.

    Parameters
    ----------
    tree : ast.Module
        Parsed project source. No project code is executed.

    Returns
    -------
    list[LiteralImport]
        Supported call sites in traversal order, before source-order merging.
    """
    results: list[LiteralImport] = []
    ambiguous = _uncertain(tree)

    def scan(scope: _Scope, inherited: _Bindings) -> None:
        """Index this scope before resolving its calls and child scopes."""
        nodes = list(_nodes(scope))
        local = _bindings(nodes, scope)
        visible = {} if "*" in local else inherited | local
        for name in ambiguous:
            visible.pop(name, None)
        # Methods and nested classes cannot close over a class namespace.
        enclosing = (
            _class_bindings(scope, inherited)
            if isinstance(scope, ast.ClassDef)
            else visible
        )
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                results.extend(_base_imports(node, visible))
                scan(node, enclosing)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                scan(node, enclosing)
            elif isinstance(node, ast.Call) and (edge := _resolve(node, visible)):
                results.append(edge)

    scan(tree, {})
    return results
