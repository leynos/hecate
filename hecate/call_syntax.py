"""Pick out the parts of a call or a definition that Python evaluates.

These functions read syntax alone. The walk decides what each part leads to.
"""

from __future__ import annotations

import ast
import typing as typ

from .call_sites import Use
from .known_callables import (
    FIRST_KEYWORDS,
    TYPE_TESTS,
    VARIADIC,
    first_argument_use,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Made, Scope


def argument_uses(
    node: ast.Call, names: set[str], use: Use
) -> cabc.Iterator[tuple[ast.expr, Use]]:
    """Yield each argument of a call to one of ``names`` with its use.

    Only the first argument is run or iterated, so a coroutine or generator in
    any other position is merely passed on.

    Parameters
    ----------
    node : ast.Call
        The call to examine.
    names : set[str]
        The external names that the callee may have.
    use : Use
        The use of the call itself.

    Yields
    ------
    tuple[ast.expr, Use]
        An argument and its use.
    """
    first = first_argument_use(names, use)
    arguments = node.args
    if names & TYPE_TESTS:
        arguments = [*arguments[:1], *computed_parts(arguments[1:])]
    for position, argument in enumerate(arguments):
        is_run = position == 0 or bool(names & VARIADIC)
        yield argument, first if is_run else Use.FORWARD
    for keyword in node.keywords:
        yield keyword.value, first if keyword.arg in FIRST_KEYWORDS else Use.FORWARD


def whole_call(
    node: ast.Call, partial: Made | None
) -> tuple[ast.Call, dict[ast.expr, Scope | None]]:
    """Return a call with the arguments that ``functools.partial`` bound before.

    Parameters
    ----------
    node : ast.Call
        The call that invokes the partial.
    partial : Made | None
        The call that made it, if there is one.

    Returns
    -------
    tuple[ast.Call, dict[ast.expr, Scope | None]]
        The whole call, and the scope of each expression in a bound argument, or
        ``None`` if a later mapping may replace that argument.
    """
    arguments, keywords = [*node.args], _named(node.keywords)
    bound: dict[ast.expr, Scope | None] = {}
    while partial is not None:
        # A later value for a keyword replaces the one that is bound.
        given = {keyword.arg for keyword in keywords}
        named = [
            item
            for item in _named(partial.call.keywords)
            if item.arg is None or item.arg not in given
        ]
        first = partial.call.args[1:]
        bound |= dict.fromkeys(_parts(first), partial.scope)
        # A mapping that is not spelled out may hold any of these names.
        scope = None if None in given else partial.scope
        bound |= dict.fromkeys(_parts(item.value for item in named), scope)
        arguments, keywords = [*first, *arguments], [*named, *keywords]
        partial = partial.inner
    return ast.Call(node.func, arguments, keywords), bound


def _named(keywords: cabc.Iterable[ast.keyword]) -> list[ast.keyword]:
    """Return keywords with each ``**`` of a literal dictionary spelled out."""
    named: list[ast.keyword] = []
    for keyword in keywords:
        match keyword:
            case ast.keyword(arg=None, value=ast.Dict(keys=keys, values=values)):
                items = {
                    key.value: ast.keyword(key.value, value)
                    for key, value in zip(keys, values, strict=True)
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                }
                # The last of several equal keys wins, so those stay together.
                named += items.values() if len(items) == len(keys) else [keyword]
            case _:
                named.append(keyword)
    return named


def _parts(values: cabc.Iterable[ast.expr]) -> cabc.Iterator[ast.expr]:
    """Yield some expressions and every expression inside them."""
    for value in values:
        yield from (part for part in ast.walk(value) if isinstance(part, ast.expr))


def computed_parts(types: cabc.Iterable[ast.expr | None]) -> list[ast.expr]:
    """Return what Python computes to obtain some types.

    A class that is only named there is not called, so it is left out.

    Parameters
    ----------
    types : cabc.Iterable[ast.expr | None]
        The type expressions, with ``None`` for each absent one.

    Returns
    -------
    list[ast.expr]
        The expressions that run.
    """
    parts: list[ast.expr] = []
    pending = [*types][::-1]
    while pending:
        match pending.pop():
            case None | ast.Name():
                continue
            case ast.Attribute(value=value):
                pending.append(value)
            case ast.Tuple(elts=elements):
                pending.extend(reversed(elements))
            case ast.BinOp(left=left, right=right):
                pending += [right, left]
            case expression:
                parts.append(expression)
    return parts


def annotation_parts(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr]:
    """Return what a signature's annotations compute, if anything reads them.

    Parameters
    ----------
    node : ast.FunctionDef | ast.AsyncFunctionDef
        The definition to examine.

    Returns
    -------
    list[ast.expr]
        The expressions that run.
    """
    arguments = [item for item in ast.walk(node.args) if isinstance(item, ast.arg)]
    return computed_parts([*(item.annotation for item in arguments), node.returns])
