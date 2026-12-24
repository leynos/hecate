"""Find the call whose result a name holds.

Calling a coroutine function, or something like ``asyncio.wait_for``, runs
nothing until a later use. The walk follows the name back to the call, so it
can tell what that use runs.
"""

from __future__ import annotations

import ast
import typing as typ

from .call_index import is_inner
from .call_kinds import is_always_true
from .call_refs import Scope

if typ.TYPE_CHECKING:
    from .call_resolution import Resolver


class HeldCall(typ.NamedTuple):
    """A call whose result a name holds.

    Attributes
    ----------
    call : ast.Call
        The call.
    scope : Scope
        The scope that made it.
    """

    call: ast.Call
    scope: Scope


def held_call(node: ast.expr, scope: Scope, resolver: Resolver) -> HeldCall | None:
    """Return the call whose result an expression reads.

    Parameters
    ----------
    node : ast.expr
        The expression, which only a name can be for this to find anything.
    scope : Scope
        The scope that reads it.
    resolver : Resolver
        The resolver that knows what each name is bound to.

    Returns
    -------
    HeldCall | None
        The call, or ``None`` when no single one explains the value.
    """
    if not isinstance(node, ast.Name) or is_inner(resolver.index, node):
        return None
    match resolver.binding(node.id, scope.function):
        case (function, ast.Call() as call):
            return HeldCall(call, Scope(function.module, function))
        case _:
            return None


def gives_true_value(value: ast.expr, scope: Scope, resolver: Resolver) -> bool:
    """Return whether a value comes from one call that gives a true one.

    Parameters
    ----------
    value : ast.expr
        A call, a name that holds its result, or a binding of either.
    scope : Scope
        The scope that evaluates the expression.
    resolver : Resolver
        The resolver that identifies the callee.

    Returns
    -------
    bool
        ``True`` when the result certainly counts as true.
    """
    value = value.value if isinstance(value, ast.NamedExpr) else value
    call, scope = held_call(value, scope, resolver) or (value, scope)
    if not isinstance(call, ast.Call):
        return False
    return is_always_true(resolver.resolve(call.func, scope), resolver)


def later_uses[T](
    pairs: list[tuple[ast.expr, T]], earlier: list[tuple[ast.expr, T]]
) -> list[tuple[ast.expr, T]]:
    """Return the uses of a call's arguments that making the call left undone.

    Parameters
    ----------
    pairs : list[tuple[ast.expr, T]]
        Each argument with the use that the call has for it by now.
    earlier : list[tuple[ast.expr, T]]
        Each with the use it had when the call was made.

    Returns
    -------
    list[tuple[ast.expr, T]]
        The arguments of which more is used now. ``list(items())`` has none,
        because it iterates its argument before anything holds the result.
    """
    return [
        pair for pair, made in zip(pairs, earlier, strict=True) if pair[1] != made[1]
    ]
