"""Decide which classes an attribute assignment could affect.

:mod:`hecate.call_stores` finds the assignments. This module decides whether one
could hide a method that :mod:`hecate.call_hierarchy` found.
"""

from __future__ import annotations

import typing as typ

from .call_index import CallIndex, ClassInfo
from .call_refs import Scope

if typ.TYPE_CHECKING:
    import ast
    import collections.abc as cabc

    from .call_refs import Resolve
    from .call_stores import Store


class StoreReach:
    """Compare attribute assignments with the classes they could affect.

    Parameters
    ----------
    index : CallIndex
        Every definition in the scanned packages.
    resolve : Resolve
        Follows an expression to what it names.
    scanned : cabc.Callable[[ClassInfo], list[ClassInfo]]
        Returns a class and its scanned bases.
    """

    def __init__(
        self,
        index: CallIndex,
        resolve: Resolve,
        scanned: cabc.Callable[[ClassInfo], list[ClassInfo]],
    ) -> None:
        """Start with no method examined."""
        self._index = index
        self._resolve = resolve
        self._scanned = scanned
        self._unbound: dict[str, bool] = {}

    def may_hide(self, order: list[ClassInfo], stores: cabc.Iterable[Store]) -> bool:
        """Return whether an assignment could hide a method of a class.

        Parameters
        ----------
        order : list[ClassInfo]
            The class and its scanned bases.
        stores : cabc.Iterable[Store]
            The assignments to the method's name.

        Returns
        -------
        bool
            Whether one could be on the class or an instance of it.
        """
        nodes = {cls.node for cls in order}
        # A metaclass's own instances are classes, which can be any of these.
        has_metaclass = any(node.keywords for node in nodes)
        return has_metaclass or any(
            store.owner is None or store.owner in nodes or self._is_unbound(store)
            for store in stores
        )

    def _is_unbound(self, store: Store) -> bool:
        """Return whether a method that assigns is taken from a class."""
        # ``Worker.patch(other)`` passes any object as the first parameter.
        if store.method not in self._unbound:
            self._unbound[store.method] = any(
                isinstance(ref, ClassInfo) and not self._is_base(ref, source.receiver)
                for source in self._index.sources.get(store.method, ())
                for ref in self._resolve(source.node.value, Scope(source.module))
            )
        return self._unbound[store.method]

    def _is_base(self, cls: ClassInfo, receiver: ast.ClassDef | None) -> bool:
        """Return whether a method's receiver is certainly one of its instances."""
        return receiver is not None and any(
            cls in self._scanned(item)
            for item in self._index.classes.values()
            if item.node is receiver
        )
