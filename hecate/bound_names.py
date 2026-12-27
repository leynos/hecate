"""The name that one syntax-tree node binds in its enclosing scope.

Imports are left to the callers, because one statement can bind several names.
:mod:`hecate.literal_imports` and :mod:`hecate.call_locals` both use this, so
they agree about which names a function rebinds.
"""

from __future__ import annotations

import ast


def bound_name(node: ast.AST) -> str | None:
    """Return the name that a node binds.

    Parameters
    ----------
    node : ast.AST
        Any node of a syntax tree.

    Returns
    -------
    str | None
        The name, or ``None`` for a node that binds nothing. Imports can bind
        several names, so they also give ``None``.
    """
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
