"""Which names the statements of one scope bind, and how surely.

These helpers read a syntax tree without following any value.
:mod:`hecate.call_index` uses them for modules and classes, and
:mod:`hecate.call_locals` and :mod:`hecate.settled_names` for functions. The
name that a single node binds is :mod:`hecate.bound_names`.
"""

from __future__ import annotations

import ast
import typing as typ

from .bound_names import bound_name

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITIONS = (*_FUNCTIONS, ast.ClassDef)
_NESTED_SCOPES = (*_DEFINITIONS, ast.Lambda)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_BRANCHING = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Match,
    ast.Try,
    ast.TryStar,
)

type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp


def own_nodes(roots: cabc.Iterable[ast.AST]) -> cabc.Iterator[ast.AST]:
    """Yield nodes in source order without entering a nested scope's body.

    A nested definition's header belongs to the scope that makes it.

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
        is_nested = isinstance(node, _NESTED_SCOPES)
        inner = header_parts(node) if is_nested else ast.iter_child_nodes(node)
        pending.extend([*inner][::-1])


def header_parts(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda,
) -> list[ast.expr]:
    """Return what the enclosing scope evaluates to make a nested definition.

    Parameters
    ----------
    node : ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda
        The nested definition.

    Returns
    -------
    list[ast.expr]
        The decorators, and the defaults or bases. Annotations are left out,
        because Python may defer them.
    """
    if isinstance(node, ast.Lambda):
        return defaults(node.args)
    if isinstance(node, ast.ClassDef):
        keywords = [keyword.value for keyword in node.keywords]
        return [*node.decorator_list, *node.bases, *keywords]
    return [*node.decorator_list, *defaults(node.args)]


def defaults(arguments: ast.arguments) -> list[ast.expr]:
    """Return the default values that a definition evaluates.

    Parameters
    ----------
    arguments : ast.arguments
        The parameters of the definition.

    Returns
    -------
    list[ast.expr]
        The defaults, without the parameters that have none.
    """
    return [*arguments.defaults, *filter(None, arguments.kw_defaults)]


def parameters(arguments: ast.arguments) -> list[ast.arg]:
    """Return the parameters of one function in declared order.

    Parameters
    ----------
    arguments : ast.arguments
        The parameters node, whose defaults may hold lambdas with their own.

    Returns
    -------
    list[ast.arg]
        Every parameter of the function itself.
    """
    variadic = [arguments.vararg, *arguments.kwonlyargs, arguments.kwarg]
    return [*arguments.posonlyargs, *arguments.args, *filter(None, variadic)]


def statement_names(
    body: list[ast.stmt], *, functions: bool = True
) -> cabc.Iterator[tuple[str, ast.expr | None]]:
    """Yield each name a scope binds, with the value of a plain assignment.

    Imports are left out, because :mod:`hecate.namespaces` records them.

    Parameters
    ----------
    body : list[ast.stmt]
        The statements of a module or a class.
    functions : bool
        Whether to include the names of functions.

    Yields
    ------
    tuple[str, ast.expr | None]
        The name, and the value when one plain assignment gives it.
    """
    nodes = [*own_nodes(body)]
    skipped = {id(inner) for node in nodes for inner in _inert_targets(node)}
    if not functions:
        skipped |= {id(node) for node in nodes if isinstance(node, _FUNCTIONS)}
    for node in nodes:
        name, value = _bound_by(node)
        if name is not None and id(node) not in skipped:
            yield name, value


def scope_bindings(
    body: list[ast.stmt], *, functions: bool = True
) -> cabc.Iterator[tuple[str, ast.expr | None]]:
    """Yield what :func:`statement_names` does, and each imported name.

    Parameters
    ----------
    body : list[ast.stmt]
        The statements of a function or a class.
    functions : bool
        Whether to include the names of functions.

    Yields
    ------
    tuple[str, ast.expr | None]
        The name, and the value when one plain assignment gives it.
    """
    yield from statement_names(body, functions=functions)
    for node in own_nodes(body):
        if isinstance(node, ast.Import | ast.ImportFrom):
            yield from ((name, None) for name in imported_names(node))


def _bound_by(node: ast.AST) -> tuple[str | None, ast.expr | None]:
    """Return the name one node binds, with the value of a plain assignment."""
    alias = plain_assignment(node)
    if alias is not None:
        return alias[0].id, alias[1]
    if isinstance(node, _DEFINITIONS):
        return _defined_name(node), None
    return bound_name(node), None


def _inert_targets(node: ast.AST) -> cabc.Iterator[ast.AST]:
    """Yield targets that bind nothing here, or that their statement covers."""
    if isinstance(node, ast.comprehension):
        yield from ast.walk(node.target)
    elif isinstance(node, ast.AnnAssign):
        yield node.target
    elif (alias := plain_assignment(node)) is not None:
        yield alias[0]


def branch_names(body: list[ast.stmt]) -> cabc.Iterator[str]:
    """Yield the names that only some path through a scope binds.

    Parameters
    ----------
    body : list[ast.stmt]
        The statements of a module or a class.

    Yields
    ------
    str
        A name that a branch, a loop or a ``try`` statement binds.
    """
    yield from (name for name, _ in scope_bindings([*_branching(body)]))


def _branching(body: list[ast.stmt]) -> cabc.Iterator[ast.stmt]:
    """Yield the outermost statements whose suites may not run."""
    for statement in body:
        if isinstance(statement, _BRANCHING):
            yield statement
        elif isinstance(statement, ast.With | ast.AsyncWith):
            yield from _branching(statement.body)


def shadowed_names(tree: ast.Module) -> cabc.Iterator[ast.Name]:
    """Yield names that a lambda, comprehension or class body could rebind.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Yields
    ------
    ast.Name
        A use, inside such a scope, of a name that the scope binds.
    """
    for scope in ast.walk(tree):
        bound = _inner_names(scope)
        for node in ast.walk(scope) if bound else ():
            if isinstance(node, ast.Name) and node.id in bound:
                yield node


def _inner_names(scope: ast.AST) -> set[str]:
    """Return the names bound by a scope that is neither module nor function."""
    if isinstance(scope, ast.Lambda):
        return {parameter.arg for parameter in parameters(scope.args)}
    if isinstance(scope, ast.ClassDef):
        return {name for name, _ in scope_bindings(scope.body)}
    targets = [
        node
        for child in ast.iter_child_nodes(scope)
        if isinstance(child, ast.comprehension)
        for node in ast.walk(child.target)
    ]
    # ``for a[i] in b`` binds neither ``a`` nor ``i``.
    return {name for node in targets if (name := bound_name(node)) is not None}


def comprehension_names(tree: ast.Module) -> set[ast.Name]:
    """Return names that a comprehension binds to its own targets.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Returns
    -------
    set[ast.Name]
        The uses with the comprehension's meaning, not the enclosing scope's.
    """
    return {
        name
        for scope in ast.walk(tree)
        if isinstance(scope, _COMPREHENSIONS)
        for name in _own_uses(scope)
    }


def _own_uses(scope: _Comprehension) -> set[ast.Name]:
    """Return the uses of what one comprehension binds."""
    bound = _inner_names(scope)
    # The enclosing scope evaluates the first iterable.
    inside = {*ast.walk(scope)} - {*ast.walk(scope.generators[0].iter)}
    names = {node for node in inside if isinstance(node, ast.Name)}
    return {name for name in names if name.id in bound}


def declared_names(
    nodes: cabc.Iterable[ast.AST], kinds: tuple[type[ast.Global | ast.Nonlocal], ...]
) -> set[str]:
    """Return the names that ``global`` or ``nonlocal`` statements list.

    Parameters
    ----------
    nodes : cabc.Iterable[ast.AST]
        The nodes to search.
    kinds : tuple[type[ast.Global | ast.Nonlocal], ...]
        The statements to look for.

    Returns
    -------
    set[str]
        The listed names.
    """
    return {name for node in nodes if isinstance(node, kinds) for name in node.names}


def rebound_names(function: ast.AST) -> set[str]:
    """Return the names of a function that a scope nested in it binds again.

    Parameters
    ----------
    function : ast.AST
        The function's definition.

    Returns
    -------
    set[str]
        The names that a nested scope both declares ``nonlocal`` and binds.
    """
    nested = [
        node
        for node in ast.walk(function)
        if isinstance(node, _DEFINITIONS) and node is not function
    ]
    return {
        name
        for scope in nested
        for name, _ in scope_bindings(scope.body)
        if name in declared_names(own_nodes(scope.body), (ast.Nonlocal,))
    }


def imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    """Return every name that an import statement binds.

    Parameters
    ----------
    node : ast.Import | ast.ImportFrom
        The import statement.

    Returns
    -------
    list[str]
        The names, or ``*`` for a wildcard.
    """
    return [alias.asname or alias.name.partition(".")[0] for alias in node.names]


def _defined_name(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> str | None:
    """Return the name a definition binds, ignoring ``typing.overload`` stubs."""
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


def returned_values(body: list[ast.stmt]) -> list[ast.expr | None]:
    """Return what each ``return`` in a function's own body gives.

    Parameters
    ----------
    body : list[ast.stmt]
        The body to read. Nested functions and classes are skipped.

    Returns
    -------
    list[ast.expr | None]
        The expressions, with ``None`` for a bare ``return``.
    """
    return [node.value for node in own_nodes(body) if isinstance(node, ast.Return)]
