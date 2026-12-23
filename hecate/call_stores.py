"""Find the attributes that a module assigns, and on what.

An assignment such as ``self.start = callback`` hides a method called ``start``,
but only on instances of the class whose method makes it. An assignment on any
other object could hide a method of any class.
"""

from __future__ import annotations

import ast
import typing as typ

from .scope_names import own_nodes, parameters

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def attribute_stores(
    tree: ast.Module,
) -> cabc.Iterator[tuple[str, ast.ClassDef | None]]:
    """Yield each attribute that a module assigns.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Yields
    ------
    tuple[str, ast.ClassDef | None]
        The attribute's name, and the class whose method assigns it on its own
        first parameter. The class is ``None`` for any other object.
    """
    owners = {
        store: cls
        for cls in ast.walk(tree)
        if isinstance(cls, ast.ClassDef)
        for store in _own_stores(cls)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            yield node.attr, owners.get(node)


def _own_stores(cls: ast.ClassDef) -> cabc.Iterator[ast.AST]:
    """Yield the assignments that a class's methods make on their instance."""
    for method in own_nodes(cls.body):
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = [parameter.arg for parameter in parameters(method.args)[:1]]
        for node in own_nodes(method.body):
            match node:
                case ast.Attribute(value=ast.Name(id=name)) if name in first:
                    yield node
