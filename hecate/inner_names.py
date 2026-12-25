"""Which uses of a name read what an inner scope binds.

A comprehension, a lambda and a class body each bind names of their own.
:mod:`hecate.call_index` and :mod:`hecate.call_stores` keep these apart from
the names of the function or module around them.
"""

from __future__ import annotations

import ast
import typing as typ

from .bound_names import bound_name
from .scope_names import DEFINITIONS, defaults, own_nodes, parameters, scope_bindings

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_EXPRESSIONS = (
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Lambda,
)

type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp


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
        return _lambda_names(scope)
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


def _lambda_names(function: ast.Lambda) -> set[str]:
    """Return the parameters of a lambda, and what ``:=`` binds in its body."""
    assigned = {name for name, _ in scope_bindings([ast.Expr(function.body)])}
    return assigned | {parameter.arg for parameter in parameters(function.args)}


def expression_names(tree: ast.Module) -> set[ast.Name]:
    """Return names that a comprehension or a lambda binds for itself.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Returns
    -------
    set[ast.Name]
        The uses with the inner meaning, not the enclosing scope's.
    """
    return {
        name
        for scope in ast.walk(tree)
        if isinstance(scope, _EXPRESSIONS)
        for name in _own_uses(scope)
    }


def _own_uses(scope: _Comprehension | ast.Lambda) -> set[ast.Name]:
    """Return the uses of what one comprehension or lambda binds."""
    bound = _inner_names(scope)
    # The enclosing scope evaluates the first iterable, and every default.
    is_lambda = isinstance(scope, ast.Lambda)
    outside = defaults(scope.args) if is_lambda else [scope.generators[0].iter]
    inside = {*ast.walk(scope)} - {
        node for value in outside for node in ast.walk(value)
    }
    names = {node for node in inside if isinstance(node, ast.Name)}
    return {name for name in names if name.id in bound}


def class_body_uses(body: list[ast.stmt]) -> cabc.Iterator[ast.Name]:
    """Yield the names in a class body that the class itself may have bound.

    Parameters
    ----------
    body : list[ast.stmt]
        The statements of the class.

    Yields
    ------
    ast.Name
        A name in a decorator, a default, a base or any other expression that
        the class body evaluates, after a statement that binds the name.
    """
    bound: set[str] = set()
    for statement in body:
        names = {name for name, _ in scope_bindings([statement])}
        # Python evaluates a definition's header before it binds the name.
        seen = bound if isinstance(statement, DEFINITIONS) else bound | names
        for node in own_nodes([statement]):
            match node:
                case ast.Name(id=name, ctx=ast.Load()) if name in seen:
                    yield node
        bound |= names
