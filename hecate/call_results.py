"""Decide whether a use can take the result that a callee gives it.

``await``, ``with`` and iteration each need a certain kind of value. Without
one Python raises, so control does not get past the use. A result that comes
from outside the scanned packages is assumed to work.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import typing as typ

from .call_index import ClassInfo, FunctionInfo
from .call_kinds import Kind, kind_of
from .call_protocols import awaited_method
from .call_refs import ExternalRef, InstanceRef, Opaque, Scope
from .call_sites import Reach, Use
from .scope_names import own_nodes, returned_values

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_protocols import Protocols
    from .call_resolution import Resolver
    from .call_sites import CallSite

    #: Tells how surely control comes back from a use.
    type Returns = cabc.Callable[[CallSite], Reach]

#: The methods of which an instance needs one, for each use that calls one.
_INSTANCE_METHODS = {
    Use.AWAIT: ("__await__",),
    Use.SCHEDULE: ("__await__",),
    Use.ITERATE: ("__iter__", "__getitem__", "__aiter__"),
}
#: The uses that raise unless the result suits them.
_DEMANDING_USES = frozenset({
    *_INSTANCE_METHODS,
    Use.ENTER,
    Use.ENTER_ASYNC,
    Use.EXIT_ASYNC,
})
#: Displays that make something to iterate over.
_ITERABLES = (
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.JoinedStr,
)
#: Expressions whose result is never awaitable or a context manager.
_PLAIN_VALUES = (*_ITERABLES, ast.Constant, ast.Lambda, ast.Compare)


@dc.dataclass(frozen=True, slots=True)
class _Trail:
    """The plain functions that a result has passed through."""

    returns: Returns
    passed: frozenset[FunctionInfo] = frozenset()

    def through(self, function: FunctionInfo) -> _Trail:
        """Return the trail with one more function."""
        return dc.replace(self, passed=self.passed | {function})

    def end(self, site: CallSite) -> Reach:
        """Return how surely the use of what the trail leads to comes back."""
        # Without a function in between, the caller already knows.
        return self.returns(site) if self.passed else Reach.YES


class Results:
    """Decide how surely control gets past the use of a callee's result.

    Parameters
    ----------
    resolver : Resolver
        The resolver that identifies what a function returns.
    protocols : Protocols
        The methods that each class defines.
    """

    def __init__(self, resolver: Resolver, protocols: Protocols) -> None:
        """Keep what identifies a result and its methods."""
        self._resolver = resolver
        self._protocols = protocols

    def suits(self, site: CallSite, returns: Returns) -> Reach:
        """Return how surely the result of a callee suits its use.

        Parameters
        ----------
        site : CallSite
            The use to examine.
        returns : Returns
            Tells how surely control comes back from the same use of whatever
            the callee hands on, such as a coroutine that another function made.

        Returns
        -------
        Reach
            ``Reach.NO`` when the use certainly raises.
        """
        return self._of(site, _Trail(returns))

    def _of(self, site: CallSite, trail: _Trail) -> Reach:
        """Return how surely a call to one callee gives a suitable result."""
        match site.callee:
            case FunctionInfo() as function:
                found = self._returned(function, site, trail)
                # A subclass can override a method that this source defines.
                return found if function.owner is None else max(Reach.DOUBTFUL, found)
            case ClassInfo() as cls:
                support = min(
                    self._protocols.entry(site), self._instance(cls, site, trail)
                )
                return min(support, trail.end(site))
            case None | ExternalRef():
                return Reach.YES
            case _:
                return Reach.DOUBTFUL

    def _instance(self, cls: ClassInfo, site: CallSite, trail: _Trail) -> Reach:
        """Return how surely an instance has a method that gives what is needed."""
        hierarchy = self._resolver.hierarchy
        found = min(self._supported(cls, site.use), self._awaited(cls, site, trail))
        # What the call gives instead of an instance could suit the use, or not.
        is_known = site.use not in _DEMANDING_USES or hierarchy.keeps_instance(cls)
        return found if is_known else Reach.DOUBTFUL

    def _supported(self, cls: ClassInfo, use: Use) -> Reach:
        """Return how surely a class has one of the methods that a use calls."""
        names = _INSTANCE_METHODS.get(use, ())
        support = {self._resolver.hierarchy.supports(cls, name) for name in names}
        if use is Use.SCHEDULE and True in support:
            # ``gather`` takes any awaitable, but ``create_task`` a coroutine.
            return Reach.DOUBTFUL
        if True in support or not support:
            return Reach.YES
        return Reach.DOUBTFUL if False in support else Reach.NO

    def _awaited(self, cls: ClassInfo, site: CallSite, trail: _Trail) -> Reach:
        """Return how surely Python can await what a context method returns."""
        name = awaited_method(site.use)
        method = self._resolver.hierarchy.method(cls, name) if name else None
        if method is None:
            return Reach.YES
        result = dc.replace(site, callee=method.function, use=Use.AWAIT)
        found = self._returned(method.function, result, _Trail(trail.returns))
        return found if method.is_settled else Reach.DOUBTFUL

    def _returned(self, function: FunctionInfo, site: CallSite, trail: _Trail) -> Reach:
        """Return how surely everything that a function returns suits a use."""
        found = kind_of(function, self._resolver)
        if site.use not in _DEMANDING_USES or not found.is_transparent:
            return Reach.YES
        if found.kind is not Kind.FUNCTION:
            return Reach.NO if found.runs(site.use) is None else trail.end(site)
        if function in trail.passed:
            return Reach.DOUBTFUL
        scope = Scope(function.module, function)
        trail = trail.through(function)
        return _joined(
            self._value(value, scope, site, trail)
            for returned in _returns(function)
            for value in _choices(returned)
        )

    def _value(
        self,
        value: ast.expr | None,
        scope: Scope,
        site: CallSite,
        trail: _Trail,
    ) -> Reach:
        """Return how surely one returned expression suits a use."""
        if value is None or isinstance(value, _PLAIN_VALUES):
            is_iterable = isinstance(value, _ITERABLES) or (
                isinstance(value, ast.Constant) and isinstance(value.value, str | bytes)
            )
            return Reach.YES if is_iterable and site.use is Use.ITERATE else Reach.NO
        called = value.func if isinstance(value, ast.Call) else value
        (ref, *others) = self._resolver.resolve(called, scope)
        if called is value:
            # An instance suits a use exactly as calling its class does.
            ref = ref.cls if isinstance(ref, InstanceRef) else Opaque()
        callee = Opaque() if others else ref
        return self._of(dc.replace(site, callee=callee), trail)


def _choices(value: ast.expr | None) -> list[ast.expr | None]:
    """Return the branches of a conditional expression, or the value itself."""
    if isinstance(value, ast.IfExp):
        return [*_choices(value.body), *_choices(value.orelse)]
    return [value]


def _joined(found: cabc.Iterable[Reach]) -> Reach:
    """Return what holds for all of some results, or doubt if they differ."""
    # A function without any result to examine never returns.
    distinct = {*found} or {Reach.YES}
    return distinct.pop() if len(distinct) == 1 else Reach.DOUBTFUL


def _returns(function: FunctionInfo) -> list[ast.expr | None]:
    """Return every value a plain function may return, with None for nothing."""
    body = function.node.body
    values = returned_values(body)
    return values if _always_leaves(body) else [*values, None]


def _always_leaves(body: list[ast.stmt]) -> bool:
    """Return whether a block visibly never reaches its end.

    A ``with`` statement does not count, because its manager may drop an
    exception and let control go on.
    """
    if not body:
        return False
    match body[-1]:
        case ast.Return() | ast.Raise():
            return True
        case ast.If(body=chosen, orelse=other):
            return _always_leaves(chosen) and _always_leaves(other)
        case ast.While(test=ast.Constant(value=True), body=repeated):
            return not any(isinstance(node, ast.Break) for node in own_nodes(repeated))
        case ast.Try() as attempt:
            handled = all(_always_leaves(item.body) for item in attempt.handlers)
            tried = _always_leaves(attempt.body) or _always_leaves(attempt.orelse)
            return _always_leaves(attempt.finalbody) or (handled and tried)
    return False
