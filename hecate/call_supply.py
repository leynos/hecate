"""Decide whether a value from outside the scan could be something scanned.

The source of an outside callable is not read, but it can only return a scanned
function that something gave it. This module looks for one among its arguments.
"""

from __future__ import annotations

import ast
import typing as typ

from .call_refs import DISPLAY, ExternalRef, Made, Opaque

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref, Resolve, Scope

#: Expressions with code of their own, which could call or return anything.
_NESTED_CODE = (
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def is_outside(refs: cabc.Iterable[Ref], resolve: Resolve) -> bool:
    """Return whether a value is certain to hold nothing scanned.

    Parameters
    ----------
    refs : cabc.Iterable[Ref]
        Everything that the value may be.
    resolve : Resolve
        Follows an expression to what it names.

    Returns
    -------
    bool
        ``False`` when it may be something scanned, or something that a call
        outside the scan received.
    """
    return _Supply(resolve).is_outside(refs)


class _Supply:
    """Follow the arguments of outside calls, each call once."""

    def __init__(self, resolve: Resolve) -> None:
        """Start with no call examined."""
        self._resolve = resolve
        self._seen: set[ast.Call] = set()

    def is_outside(self, refs: cabc.Iterable[Ref]) -> bool:
        """Return whether none of some references may be scanned."""
        return all(map(self._is_free, refs))

    def _is_free(self, ref: Ref) -> bool:
        """Return whether one reference leads to nothing scanned."""
        match ref:
            case ExternalRef(made=None):
                return ref != DISPLAY
            case Opaque(attribute=str(), made=Made()):
                # Frameworks take callbacks when they are made, as in
                # ``App(lifespan=start)``. Their methods do not return these.
                return True
            case (
                ExternalRef(made=Made(call=call, scope=scope))
                | Opaque(made=Made(call=call, scope=scope))
            ):
                return self._received_nothing(call, scope)
            case _:
                return False

    def _received_nothing(self, call: ast.Call, scope: Scope) -> bool:
        """Return whether a call to an outside callable gave it nothing scanned."""
        if call in self._seen:
            return True
        self._seen.add(call)
        values = [*call.args, *(keyword.value for keyword in call.keywords)]
        return self.is_outside(self._resolve(call.func, scope)) and all(
            self._is_plain(value, scope) for value in values
        )

    def _is_plain(self, value: ast.expr, scope: Scope) -> bool:
        """Return whether an argument mentions nothing scanned."""
        if isinstance(value, ast.Name | ast.Attribute | ast.Call):
            return self.is_outside(self._resolve(value, scope))
        parts = [
            part for part in ast.iter_child_nodes(value) if isinstance(part, ast.expr)
        ]
        return not isinstance(value, _NESTED_CODE) and all(
            self._is_plain(part, scope) for part in parts
        )
