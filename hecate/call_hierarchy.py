"""Look up methods on scanned classes in Python's method resolution order.

A base outside the scan has a place in the order too. It could define any
method, so a lookup that gets to one before finding a scanned method has no
certain answer. :class:`~hecate.call_resolution.Resolver` uses this for every
attribute of a class or an instance, and :mod:`hecate.call_graph` for the methods
that Python calls by itself.
"""

from __future__ import annotations

import ast
import functools
import typing as typ

from .call_allocation import makes_instance
from .call_index import CallIndex, ClassInfo, FunctionInfo
from .call_refs import UNBOUND, ExternalRef, Opaque, Ref, Scope

if typ.TYPE_CHECKING:
    import collections.abc as cabc

#: Bases outside the scan that define no method a scanned class could lack, and
#: never call the methods that a subclass defines.
_PASSIVE_BASES = frozenset({
    "abc.ABC",
    "builtins.object",
    "typing.Generic",
    "typing.Protocol",
})
_CONSTRUCTORS = frozenset({"__init__", "__new__"})


class Method(typ.NamedTuple):
    """A method that a lookup found.

    Attributes
    ----------
    function : FunctionInfo
        The method.
    is_settled : bool
        Whether its class certainly leaves it in place. It is ``False`` when a
        branch defines the method, or a later statement replaces it.
    """

    function: FunctionInfo
    is_settled: bool


class ClassHierarchy:
    """Order the bases of scanned classes and find methods in them.

    Parameters
    ----------
    index : CallIndex
        Every definition in the scanned packages.
    resolve : cabc.Callable[[ast.expr, Scope], tuple[Ref, ...]]
        Follows a base-class expression to what it names.
    """

    def __init__(
        self,
        index: CallIndex,
        resolve: cabc.Callable[[ast.expr, Scope], tuple[Ref, ...]],
    ) -> None:
        """Start with no class ordered."""
        self._index = index
        self._resolve = resolve
        self._orders: dict[ClassInfo, tuple[Ref, ...]] = {}

    def method(self, cls: ClassInfo, name: str) -> Method | None:
        """Return the method that Python would find on a class.

        Parameters
        ----------
        cls : ClassInfo
            The class to search.
        name : str
            The method's unqualified name.

        Returns
        -------
        Method | None
            The method, or ``None`` when no scanned class supplies it.
        """
        for item in self._order(cls):
            if not isinstance(item, ClassInfo):
                return None
            if name in item.methods:
                found = item.methods[name]
                return Method(found, found.name not in self._index.conditional)
        return None

    def keeps_instance(self, cls: ClassInfo) -> bool:
        """Return whether calling a class visibly makes an instance of it.

        Python runs ``__init__`` only on an instance of the class itself.

        Parameters
        ----------
        cls : ClassInfo
            The class that is called.

        Returns
        -------
        bool
            ``False`` when a scanned ``__new__`` may return something else.
        """
        return all(
            makes_instance(item.methods["__new__"], self._resolve)
            for item in self._order(cls)
            if isinstance(item, ClassInfo) and "__new__" in item.methods
        )

    @functools.cached_property
    def hooks(self) -> tuple[FunctionInfo, ...]:
        """Return the methods that a base outside the scan could call.

        Returns
        -------
        tuple[FunctionInfo, ...]
            The methods that override something the scan cannot see.
        """
        return tuple(
            method
            for cls in self._index.classes.values()
            if not all(isinstance(item, ClassInfo) for item in self._order(cls))
            for name, method in cls.methods.items()
            if name not in _CONSTRUCTORS
        )

    def _order(self, cls: ClassInfo) -> tuple[Ref, ...]:
        """Return a class and its bases in method resolution order."""
        if cls not in self._orders:
            # A class that turns up among its own bases ends in doubt.
            self._orders[cls] = (cls, Opaque())
            bases = [ref for base in cls.node.bases for ref in self._base(cls, base)]
            orders = [
                list(self._order(base)) if isinstance(base, ClassInfo) else [base]
                for base in bases
            ]
            self._orders[cls] = (cls, *_merged([*orders, bases]))
        return self._orders[cls]

    def _base(self, cls: ClassInfo, base: ast.expr) -> cabc.Iterator[Ref]:
        """Yield what one base stands for, unless it can be left out."""
        generic = base.value if isinstance(base, ast.Subscript) else base
        refs = [
            ref for ref in self._resolve(generic, Scope(cls.module)) if ref != UNBOUND
        ]
        found = refs[0] if len(refs) == 1 else Opaque()
        if not (isinstance(found, ExternalRef) and found.name in _PASSIVE_BASES):
            yield found


def _merged(orders: list[list[Ref]]) -> cabc.Iterator[Ref]:
    """Merge the orders of several bases, as Python's C3 algorithm does."""
    remaining = [order for order in orders if order]
    while remaining:
        behind = {item for order in remaining for item in order[1:]}
        heads = [order[0] for order in remaining if order[0] not in behind]
        if not heads:
            # Python refuses to create a class whose bases contradict each other.
            yield Opaque()
            return
        yield heads[0]
        remaining = _without(heads[0], remaining)


def _without(head: Ref, orders: list[list[Ref]]) -> list[list[Ref]]:
    """Return the orders that still hold something once ``head`` is placed."""
    shorter = [[item for item in order if item != head] for order in orders]
    return [order for order in shorter if order]
