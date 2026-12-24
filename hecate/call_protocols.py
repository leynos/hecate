"""Name the special methods that each use of a class calls.

Python constructs an instance with ``__new__`` and ``__init__``, and a ``with``
or ``async with`` statement calls its own pair of methods. A statement raises
before it calls either method if the class lacks one.
"""

from __future__ import annotations

import ast
import typing as typ

from .call_index import ClassInfo, FunctionInfo
from .call_kinds import kind_of
from .call_sites import EXIT_USES, LATER_USES, Reach, Use
from .scope_names import own_nodes

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_resolution import Resolver
    from .call_sites import CallSite, Certainty

#: The method that each use of a context manager calls.
_CONTEXT_METHODS = {
    Use.ENTER: "__enter__",
    Use.EXIT: "__exit__",
    Use.ENTER_ASYNC: "__aenter__",
    Use.EXIT_ASYNC: "__aexit__",
}
#: The methods whose result Python awaits. It uses what the others return.
_AWAITED_METHODS = frozenset({"__aenter__", "__aexit__"})


class Protocols:
    """Decide what the use of a callable runs, from the methods a class defines.

    Parameters
    ----------
    resolver : Resolver
        The resolver that identifies decorators and inherited methods.
    """

    def __init__(self, resolver: Resolver) -> None:
        """Keep the resolver."""
        self._resolver = resolver

    def can_enter(self, site: CallSite) -> Certainty:
        """Return whether a statement suits the protocol of its context manager.

        Parameters
        ----------
        site : CallSite
            The call site that enters a scanned function or class.

        Returns
        -------
        Certainty
            ``None`` when the statement certainly raises, and ``False`` when
            the source does not settle whether it does.
        """
        match site.callee:
            case FunctionInfo() as function:
                runs = kind_of(function, self._resolver).runs(site.use)
                return None if runs is None else True
            case ClassInfo() as cls:
                # Python looks for both methods before it calls either.
                uses = (site.use, EXIT_USES[site.use])
                supports = [
                    self._resolver.hierarchy.supports(cls, _CONTEXT_METHODS[use])
                    for use in uses
                ]
                return None if None in supports else all(supports)
            case _:
                return True

    def entry(self, site: CallSite) -> Reach:
        """Return how surely a statement can use its context manager.

        Parameters
        ----------
        site : CallSite
            Any call site. One that enters nothing raises no doubt.

        Returns
        -------
        Reach
            How surely the statement gets past the protocol check.
        """
        if site.use not in EXIT_USES:
            return Reach.YES
        support = self.can_enter(site)
        if support is None:
            return Reach.NO
        return Reach.YES if support else Reach.DOUBTFUL

    def effects(self, site: CallSite) -> cabc.Iterator[tuple[FunctionInfo, Certainty]]:
        """Yield each body a callee owns with the effect of the use on it.

        Parameters
        ----------
        site : CallSite
            The use to follow.

        Yields
        ------
        tuple[FunctionInfo, Certainty]
            The function or special method, and whether the use runs it.
        """
        callee = site.callee
        if isinstance(callee, FunctionInfo):
            yield callee, kind_of(callee, self._resolver).runs(site.use)
        if not isinstance(callee, ClassInfo):
            return
        hierarchy = self._resolver.hierarchy
        for name, effect in self._class_effects(callee, site).items():
            method = hierarchy.method(callee, name)
            if method is None:
                continue
            use = Use.AWAIT if name in _AWAITED_METHODS else Use.CALL
            runs = kind_of(method.function, self._resolver).runs(use)
            is_certain = effect and method.is_settled
            yield method.function, None if runs is None else runs and is_certain

    def _class_effects(self, cls: ClassInfo, site: CallSite) -> dict[str, bool]:
        """Return the special methods that a use of a class's result calls."""
        use = site.use
        effects: dict[str, bool] = {}
        if use not in LATER_USES.values():
            effects["__new__"] = True
            effects["__init__"] = self._resolver.hierarchy.keeps_instance(cls)
        if use is Use.FORWARD:
            effects |= dict.fromkeys(_CONTEXT_METHODS.values(), False)
        elif use in _CONTEXT_METHODS and self.entry(site) is not Reach.NO:
            effects[_CONTEXT_METHODS[use]] = self.entry(site) is Reach.YES
        return effects


def special_methods(use: Use) -> tuple[str, ...]:
    """Return the methods that Python may call when a class is used.

    Parameters
    ----------
    use : Use
        What the code does with the result of calling the class.

    Returns
    -------
    tuple[str, ...]
        The constructors, and the methods of each protocol that applies.
    """
    constructors = ("__new__", "__init__")
    if use in EXIT_USES:
        return *constructors, _CONTEXT_METHODS[use], _CONTEXT_METHODS[EXIT_USES[use]]
    if use is Use.FORWARD:
        return *constructors, *_CONTEXT_METHODS.values()
    return constructors


def awaited_method(use: Use) -> str | None:
    """Return the method whose result Python awaits for a use.

    Parameters
    ----------
    use : Use
        What the code does with an instance.

    Returns
    -------
    str | None
        The method's name, or ``None`` when the use awaits no method.
    """
    name = _CONTEXT_METHODS.get(use)
    return name if name in _AWAITED_METHODS else None


def may_drop(body: FunctionInfo) -> bool:
    """Return whether leaving a context manager can drop an exception.

    Parameters
    ----------
    body : FunctionInfo
        The generator or the method that Python runs on leaving.

    Returns
    -------
    bool
        ``True`` when the body could drop one.
    """
    # A generator drops one by catching it, and a method by returning a true
    # value.
    for node in own_nodes(body.node.body):
        match node:
            case ast.Return(value=None | ast.Constant(value=None | False)):
                continue
            case ast.Return() | ast.ExceptHandler() | ast.With() | ast.AsyncWith():
                return True
    return False
