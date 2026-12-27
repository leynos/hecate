"""Join a call with the arguments that ``functools.partial`` bound before it.

A partial splits one call in two: some arguments are given when it is made, and
the rest when it is called. This module rebuilds the whole call, so that the
rest of the analysis reads one call shape and needs no rules for partials.

:mod:`hecate.call_expressions` calls :func:`whole_call` with the partial that it
resolved, which is a ``Made`` from :mod:`hecate.call_refs`. The bound arguments
belong to the ``Scope`` that made the partial, not to the one that calls it, so
``Bound`` records the scope of each. It records ``None`` instead for a keyword
argument that a later ``**`` mapping may replace.
"""

from __future__ import annotations

import ast
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Made, Scope

#: The scope of each expression in a bound argument, or ``None`` for an
#: argument that a later mapping may replace.
type Bound = dict[ast.expr, Scope | None]


def whole_call(node: ast.Call, partial: Made | None) -> tuple[ast.Call, Bound]:
    """Return a call with the arguments that were bound before it.

    Parameters
    ----------
    node : ast.Call
        The call that invokes the partial.
    partial : Made | None
        The call that made it, if there is one.

    Returns
    -------
    tuple[ast.Call, Bound]
        The whole call, and what is known of each bound argument.
    """
    arguments, keywords = [*node.args], _named(node.keywords)
    bound: Bound = {}
    while partial is not None:
        first = partial.call.args[1:]
        kept = _kept(_named(partial.call.keywords), keywords)
        bound |= dict.fromkeys(_parts(first), partial.scope)
        # A mapping that is not spelled out may hold any of these names.
        is_doubtful = any(keyword.arg is None for keyword in keywords)
        scope = None if is_doubtful else partial.scope
        bound |= dict.fromkeys(_parts(item.value for item in kept), scope)
        arguments, keywords = [*first, *arguments], [*kept, *keywords]
        partial = partial.inner
    return ast.Call(node.func, arguments, keywords), bound


def _kept(bound: list[ast.keyword], given: list[ast.keyword]) -> list[ast.keyword]:
    """Return the bound keywords that no later one certainly replaces."""
    names = {keyword.arg for keyword in given} - {None}
    return [keyword for keyword in bound if keyword.arg not in names]


def _named(keywords: cabc.Iterable[ast.keyword]) -> list[ast.keyword]:
    """Return keywords with each ``**`` of a literal dictionary spelled out."""
    return [named for keyword in keywords for named in _spelled_out(keyword)]


def _spelled_out(keyword: ast.keyword) -> list[ast.keyword]:
    """Return the keywords that one stands for, or itself if that is unknown."""
    match keyword:
        case ast.keyword(arg=None, value=ast.Dict(keys=keys, values=values)):
            items = {
                key.value: ast.keyword(key.value, value)
                for key, value in zip(keys, values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            # The last of several equal keys wins, so those stay together.
            return [*items.values()] if len(items) == len(keys) else [keyword]
    return [keyword]


def _parts(values: cabc.Iterable[ast.expr]) -> cabc.Iterator[ast.expr]:
    """Yield some expressions and every expression inside them."""
    for value in values:
        yield from (part for part in ast.walk(value) if isinstance(part, ast.expr))
