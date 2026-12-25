"""Find the names that a function may lose again after binding them.

A ``del`` statement unbinds a name, and so does the end of an ``except``
clause that names its exception. A nested scope does this to its own names,
unless it declares one ``nonlocal``.
"""

from __future__ import annotations

import ast
import typing as typ

from .scope_names import (
    DEFINITIONS,
    annotated_names,
    declared_names,
    own_nodes,
    parameters,
    scope_bindings,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import FunctionNode


def erased_names(function: FunctionNode) -> set[str]:
    """Return the names of a function that some statement leaves unbound.

    Parameters
    ----------
    function : FunctionNode
        The function's definition.

    Returns
    -------
    set[str]
        The names that the function erases, and those that a scope nested in
        it erases on its behalf.
    """
    nodes = [*own_nodes(function.body)]
    return {*_erasures(nodes), *_nested(nodes)}


def _erasures(nodes: cabc.Iterable[ast.AST]) -> cabc.Iterator[str]:
    """Yield each name that one of some nodes erases."""
    for node in nodes:
        match node:
            case (
                ast.Name(id=name, ctx=ast.Del()) | ast.ExceptHandler(name=str() as name)
            ):
                yield name


def _nested(nodes: cabc.Iterable[ast.AST]) -> cabc.Iterator[str]:
    """Yield what the definitions among some nodes erase around them."""
    for node in nodes:
        if isinstance(node, DEFINITIONS):
            yield from _escaping(node)


def _escaping(scope: FunctionNode | ast.ClassDef) -> set[str]:
    """Return the outer names that a nested scope erases."""
    nodes = [*own_nodes(scope.body)]
    declared = declared_names(nodes, (ast.Nonlocal,))
    own = {*_erasures(nodes)}
    # A function inside a class does not see the names of the class.
    hidden = set() if isinstance(scope, ast.ClassDef) else own | _locals(scope)
    return (own & declared) | ({*_nested(nodes)} - (hidden - declared))


def _locals(function: FunctionNode) -> set[str]:
    """Return the names that belong to a function, with a value or without."""
    bound = {name for name, _ in scope_bindings(function.body)}
    bound |= annotated_names(own_nodes(function.body))
    return bound | {node.arg for node in parameters(function.args)}
