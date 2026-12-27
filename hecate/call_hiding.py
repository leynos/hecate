"""Decide which classes an attribute assignment could affect.

:mod:`hecate.call_stores` finds the assignments. This module decides whether one
could hide a method that :mod:`hecate.call_hierarchy` found.
"""

from __future__ import annotations

import typing as typ

from .call_index import CallIndex, ClassInfo
from .call_refs import ExternalRef, InstanceRef, ModuleRef, Scope

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref, Resolve
    from .call_stores import Source, Store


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
            store.owner is None
            or store.owner in nodes
            or self._is_unbound(store.method)
            for store in stores
        )

    def _is_unbound(self, method: str) -> bool:
        """Return whether a method may receive an object of another class."""
        if method not in self._unbound:
            self._unbound[method] = any(map(self._is_foreign, self._suppliers(method)))
        return self._unbound[method]

    def _suppliers(self, method: str) -> cabc.Iterator[Source]:
        """Yield each place that could take a method from a class."""
        # ``Base.patch(self)`` passes on whatever its own caller received.
        pending, seen = [method], {method}
        while pending:
            for source in self._index.sources.get(pending.pop(), ()):
                yield source
                if source.receiver is not None and source.caller not in seen:
                    seen.add(source.caller)
                    pending.append(source.caller)

    def _is_foreign(self, source: Source) -> bool:
        """Return whether a method taken here may receive any object."""
        if source.is_shadowed:
            return True
        # An object that nothing identifies could be the class itself.
        scope = Scope(source.module, self._index.scopes.get(source.value))
        refs = self._resolve(source.value, scope)
        return not all(self._binds(ref, source) for ref in refs)

    def _binds(self, ref: Ref, source: Source) -> bool:
        """Return whether taking a method from a value settles its receiver."""
        if isinstance(ref, ClassInfo):
            return self._is_base(ref, source)
        # Nothing outside the scan supplies a method that it defines.
        return isinstance(ref, InstanceRef | ExternalRef | ModuleRef)

    def _is_base(self, cls: ClassInfo, source: Source) -> bool:
        """Return whether a method's receiver is certainly one of its instances."""
        return any(
            cls in self._scanned(item)
            for item in self._index.classes.values()
            if item.node is source.receiver
        )
