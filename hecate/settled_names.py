"""Which local names are certain to hold the value the source gives them.

A name bound in one branch may be unbound in another, and a mode can exclude
the branch that binds it. Its single assignment then identifies what the name
would hold, but not that it holds it at a given use.
"""

from __future__ import annotations

import ast
import contextlib
import itertools
import typing as typ

from .call_refs import PARTIAL, Opaque, Scope
from .erased_names import erased_names
from .scope_names import imported_names, parameters, plain_assignment

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import FunctionInfo
    from .call_resolution import Resolver


class SettledNames:
    """Track the bindings that one walk has passed, and where it passed them.

    A region is code that may run without the code after it having run it, such
    as a branch or a loop body. A binding covers its own region and any region
    nested inside that one.

    Parameters
    ----------
    resolver : Resolver
        The resolver that identifies each value.
    function : FunctionInfo
        The function that the walk covers.
    """

    def __init__(self, resolver: Resolver, function: FunctionInfo) -> None:
        """Start at the top of ``function`` with only its parameters bound."""
        self._resolver = resolver
        self._function = function
        self._scope = Scope(function.module, function)
        self._numbers = itertools.count()
        self._region: tuple[int, ...] = ()
        self._bound: dict[str, tuple[int, ...]] = {
            node.arg: () for node in parameters(function.node.args)
        }
        # These have some value, though not always the one the index gives.
        self._assigned = dict(self._bound)
        self._erased = erased_names(function.node)

    @contextlib.contextmanager
    def region(self) -> cabc.Iterator[None]:
        """Enter code that might not run.

        Yields
        ------
        None
            Nothing. The region ends with the block.
        """
        outer = self._region
        self._region = (*outer, next(self._numbers))
        try:
            yield
        finally:
            self._region = outer

    def bind(self, name: str, value: ast.expr | None = None) -> None:
        """Record a binding, unless its own value is not certain.

        Parameters
        ----------
        name : str
            The local name.
        value : ast.expr | None
            The bound expression, when there is one to check.
        """
        self.assign(name)
        if value is None or self.covers(value):
            self._bound[name] = self._region

    def assign(self, name: str) -> None:
        """Record that a name has a value from here on, whatever it is.

        Parameters
        ----------
        name : str
            The local name.
        """
        if not self.is_bound(name):
            self._assigned[name] = self._region

    def is_bound(self, name: str) -> bool:
        """Return whether reading a local name certainly finds a value.

        Parameters
        ----------
        name : str
            The name to look up.

        Returns
        -------
        bool
            ``False`` for a name of another scope, for one that a branch may
            leave unbound and for one that a statement erases.
        """
        return name not in self._erased and self._is_inside(self._assigned.get(name))

    def can_read(self, node: ast.Name) -> bool:
        """Return whether one use of a name certainly finds some value.

        Parameters
        ----------
        node : ast.Name
            The use.

        Returns
        -------
        bool
            ``True`` for a bound name, and for one that a comprehension or a
            lambda binds.
        """
        return node in self._resolver.index.shadowed or self.is_bound(node.id)

    def _is_inside(self, region: tuple[int, ...] | None) -> bool:
        """Return whether the walk is still in the region of a binding."""
        return region is not None and self._region[: len(region)] == region

    def covers(self, expression: ast.expr) -> bool:
        """Return whether the names that identify a callee are all settled.

        Parameters
        ----------
        expression : ast.expr
            The callee.

        Returns
        -------
        bool
            ``True`` when every binding certainly ran.
        """
        match expression:
            case ast.Name(id=name):
                return self._is_settled(name)
            case ast.Call(func=func, args=[wrapped, *_]) if (
                self._resolver.resolve(func, self._scope) == PARTIAL
            ):
                return self.covers(func) and self.covers(wrapped)
            case (
                ast.Attribute(value=inner)
                | ast.Call(func=inner)
                | ast.NamedExpr(value=inner)
            ):
                return self.covers(inner)
            case _:
                return True

    def _is_settled(self, name: str) -> bool:
        """Return whether a name certainly has its indexed value here."""
        found = self._resolver.binding(name, self._function)
        if found is None or isinstance(found[1], Opaque):
            return True
        function, _ = found
        if function is not self._function:
            nested = self._function
            while nested.parent not in {function, None}:
                nested = nested.parent
            return name in _bound_before(
                function, nested, self._resolver.locals(function)
            )
        return self._is_inside(self._bound.get(name))


def _bound_before(
    function: FunctionInfo, nested: FunctionInfo, names: cabc.Container[str]
) -> set[str]:
    """Return the ``names`` of a function that must be bound before ``nested``."""
    # Only the outermost suite counts, up to and including the nested
    # definition. Nothing here tells when the nested function runs, so a name
    # bound in a branch or further down is never settled inside it.
    settled = {node.arg for node in parameters(function.node.args)}
    for node in function.node.body:
        if node.lineno > nested.node.lineno:
            break
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                settled.add(name)
            case ast.ClassDef(name=name):
                settled.add(name)
            case ast.Import() | ast.ImportFrom():
                settled.update(imported_names(node))
            case _:
                found = plain_assignment(node)
                if found and _uses(found[1], names) <= settled:
                    settled.add(found[0].id)
    return settled


def _uses(value: ast.expr, names: cabc.Container[str]) -> set[str]:
    """Return which of ``names`` an expression mentions."""
    return {
        node.id
        for node in ast.walk(value)
        if isinstance(node, ast.Name) and node.id in names
    }
