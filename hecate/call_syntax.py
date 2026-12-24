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
