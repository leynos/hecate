"""Tell what a decorator with arguments decorates.

``@lru_cache(maxsize=8)`` caches the function below it, but ``@lru_cache(other)``
caches ``other`` and then calls that with the function.
"""

from __future__ import annotations

import typing as typ

from .call_refs import LITERAL, SCANNED

if typ.TYPE_CHECKING:
    import ast
    import collections.abc as cabc

    from .call_refs import Ref


def only_configures(
    name: str, call: ast.Call, resolve: cabc.Callable[[ast.expr], tuple[Ref, ...]]
) -> bool:
    """Return whether a call gives a decorator for the definition below it.

    Parameters
    ----------
    name : str
        The dotted name of the callable, which is outside the scan.
    call : ast.Call
        The call that is used as a decorator.
    resolve : cabc.Callable[[ast.expr], tuple[Ref, ...]]
        Follows an argument to what it names.

    Returns
    -------
    bool
        ``False`` when the call may decorate one of its own arguments, or when
        nothing here knows the callable.
    """
    match name:
        case "functools.wraps":
            return True
        case "dataclasses.dataclass":
            return not call.args
        case "functools.lru_cache":
            # Its size can be a function to cache, however it is passed.
            return all(resolve(value) == (LITERAL,) for value in call.args) and all(
                keyword.arg is not None and not isinstance(ref, SCANNED)
                for keyword in call.keywords
                for ref in resolve(keyword.value)
            )
        case _:
            return False
