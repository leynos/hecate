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
from .call_decorators import replaces_class, replaces_function
from .call_hiding import StoreReach
from .call_index import CallIndex, ClassInfo, FunctionInfo
from .call_order import merged
from .call_refs import UNBOUND, ExternalRef, Opaque, Ref, Scope
from .scope_names import header_parts

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Resolve

#: Bases outside the scan that define no method a scanned class could lack, and
#: never call the methods that a subclass defines.
_PASSIVE_BASES = frozenset({
    "abc.ABC",
    "builtins.object",
    "typing.Generic",
    "typing.Protocol",
})
#: Methods that well-known bases outside the scan are certain to define.
_KNOWN_METHODS = frozenset({
    ("contextlib.AbstractContextManager", "__enter__"),
    ("contextlib.AbstractAsyncContextManager", "__aenter__"),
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
    resolve : Resolve
        Follows a base-class expression to what it names.
    """

    def __init__(
        self,
        index: CallIndex,
        resolve: Resolve,
    ) -> None:
        """Start with no class examined."""
        self._index = index
        self._resolve = resolve
        self._stores = StoreReach(index, resolve, self._scanned)
        self._orders: dict[ClassInfo, tuple[Ref, ...]] = {}
        self._replaced: dict[ClassInfo, bool] = {}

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
        item = self._supplier(cls, name)
        if not isinstance(item, ClassInfo) or name not in item.methods:
            return None
        return Method(item.methods[name], not self._is_doubtful(cls, item, name))

    def is_replaced(self, cls: ClassInfo, name: str) -> bool:
        """Return whether something other than one plain method may be found.

        Parameters
        ----------
        cls : ClassInfo
            The class to search.
        name : str
            The method's unqualified name.

        Returns
        -------
        bool
            ``True`` when the name is assigned, a branch binds it, or the
            source does not settle which base supplies it. A decorator or a
            metaclass that may replace the class counts for every name.
        """
        if self._is_altered(cls):
            return True
        item = self._supplier(cls, name)
        if isinstance(item, ClassInfo):
            return self._is_doubtful(cls, item, name)
        # A base outside the scan may leave the name to a later one.
        return isinstance(item, Opaque) or any(
            later.binds(name) for later in self._scanned(cls)
        )

    def supports(self, cls: ClassInfo, name: str) -> bool | None:
        """Return whether instances of a class have a method.

        Parameters
        ----------
        cls : ClassInfo
            The class to search.
        name : str
            The method's unqualified name.

        Returns
        -------
        bool | None
            ``None`` when the class certainly lacks it, and ``False`` when
            something that the source does not settle could define it.
        """
        found = self.method(cls, name)
        if found is not None:
            return found.is_settled
        if name in self._index.fields:
            return False
        for item in self._order(cls):
            if isinstance(item, ExternalRef) and (item.name, name) in _KNOWN_METHODS:
                return True
            if not _is_plain(item):
                return False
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
            ``False`` when a scanned ``__new__``, a decorator or a metaclass
            may give something else.
        """
        return not self._is_altered(cls) and all(
            makes_instance(item.methods["__new__"], self._resolve)
            for item in self._scanned(cls)
            if "__new__" in item.methods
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
            if len(self._scanned(cls)) < len(self._order(cls))
            for name, method in cls.methods.items()
            if name not in _CONSTRUCTORS
        )

    def _supplier(self, cls: ClassInfo, name: str) -> Ref | None:
        """Return the first class or outside base that could supply a name."""
        for item in self._order(cls):
            if not isinstance(item, ClassInfo) or item.binds(name):
                return item
        return None

    def _is_doubtful(self, cls: ClassInfo, item: ClassInfo, name: str) -> bool:
        """Return whether something may hide what one base supplies to a class."""
        if name in item.assigned or self._is_altered(cls):
            return True
        method = item.methods[name]
        scope = Scope(method.module, method.parent)
        if method.name in self._index.conditional or replaces_function(
            method.node, scope, self._resolve
        ):
            return True
        stores = self._index.stores.get(name, ())
        return bool(stores) and self._stores.may_hide(self._scanned(cls), stores)

    def _is_altered(self, cls: ClassInfo) -> bool:
        """Return whether the class, or a scanned base, may be something else."""
        if cls not in self._replaced:
            # A decorator that leads back to the class it decorates is in doubt.
            self._replaced[cls] = True
            self._replaced[cls] = any(
                replaces_class(item.node, self._scope(item), self._resolve)
                for item in self._scanned(cls)
            )
        return self._replaced[cls]

    def _scope(self, cls: ClassInfo) -> Scope:
        """Return the scope that evaluates the header of a class."""
        header = header_parts(cls.node)
        return Scope(cls.module, self._index.scopes.get(header[0]) if header else None)

    def _scanned(self, cls: ClassInfo) -> list[ClassInfo]:
        """Return a class and its scanned bases in resolution order."""
        return [item for item in self._order(cls) if isinstance(item, ClassInfo)]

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
            self._orders[cls] = (cls, *merged([*orders, bases]))
        return self._orders[cls]

    def _base(self, cls: ClassInfo, base: ast.expr) -> cabc.Iterator[Ref]:
        """Yield what one base stands for, unless it can be left out."""
        generic = base.value if isinstance(base, ast.Subscript) else base
        scope = self._scope(cls)
        refs = [ref for ref in self._resolve(generic, scope) if ref != UNBOUND]
        found = refs[0] if len(refs) == 1 else Opaque()
        if isinstance(generic, ast.Call):
            # What an outside function builds holds no scanned method.
            maker = self._resolve(generic.func, scope)
            if all(isinstance(ref, ExternalRef) for ref in maker):
                found = ExternalRef(ast.unparse(generic))
        if not (isinstance(found, ExternalRef) and found.name in _PASSIVE_BASES):
            yield found


def _is_plain(item: Ref) -> bool:
    """Return whether a class has only the methods that its body shows."""
    # A class decorator, or a metaclass, can add others.
    return isinstance(item, ClassInfo) and not (
        item.node.decorator_list or item.node.keywords
    )
