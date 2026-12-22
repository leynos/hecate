"""Call sites under one mode, and the function bodies each of them runs.

:mod:`hecate.call_flow` lists what one function uses. This module adds what
each use leads to, which depends on the kind of function: calling a coroutine
function runs nothing until something awaits the result.
"""

from __future__ import annotations

import ast
import functools
import typing as typ

from .call_flow import FlowWalker
from .call_index import ClassInfo, FunctionInfo, own_nodes
from .call_refs import ExternalRef, Scope
from .call_returns import CallOutcomes
from .call_sites import ANY_OUTCOME, Outcome, Reach, Use

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_resolution import Resolver
    from .call_sites import CallSite
    from .obligations import Mode

#: Whether a use has an effect: settled, possible, or None for not at all.
type Certainty = bool | None

_CONTEXT_DECORATORS = frozenset({
    "contextlib.asynccontextmanager",
    "contextlib.contextmanager",
})
#: Decorators after which calling the name still runs the decorated body.
_TRANSPARENT_DECORATORS = frozenset({
    "abc.abstractmethod",
    "builtins.classmethod",
    "builtins.staticmethod",
    "functools.cache",
    "functools.lru_cache",
    "typing.final",
    "typing.override",
})
_CONTEXT_METHODS = ("__enter__", "__aenter__", "__exit__", "__aexit__")

#: The use that runs a body which a plain call only prepares.
_RUNNING_USES = {
    "coroutine": frozenset({Use.AWAIT, Use.SCHEDULE}),
    "context": frozenset({Use.ENTER}),
    "generator": frozenset({Use.ITERATE}),
}
#: What a use of an instance does to its context-manager methods.
_INSTANCE_ENTRY: dict[Use, Certainty] = {Use.ENTER: True, Use.FORWARD: False}


class CallGraph:
    """Call sites under one mode, computed only for functions a search visits.

    Parameters
    ----------
    resolver : Resolver
        The resolver that identifies each callee.
    mode : Mode | None
        The mode whose assumptions apply, or ``None`` for no assumptions.
    """

    def __init__(self, resolver: Resolver, mode: Mode | None) -> None:
        """Index the mode's assumptions by the function they concern."""
        self._resolver = resolver
        self._assumed: dict[FunctionInfo, dict[str, bool]] = {}
        self._sites: dict[FunctionInfo, tuple[CallSite, ...]] = {}
        self._outcomes = CallOutcomes(
            lambda function, ask: self._walk(function, ask)[1]
        )
        for assumption in mode.assumptions if mode else ():
            function = resolver.lookup(assumption.function)
            if isinstance(function, FunctionInfo):
                assumed = self._assumed.setdefault(function, {})
                assumed[assumption.expression] = assumption.value

    def sites(self, function: FunctionInfo) -> tuple[CallSite, ...]:
        """Return the reachable call sites of one function.

        Parameters
        ----------
        function : FunctionInfo
            The function to examine.

        Returns
        -------
        tuple[CallSite, ...]
            The sites in source order.
        """
        if function not in self._sites:
            self._sites[function], _ = self._walk(function, self._outcomes.of)
        return self._sites[function]

    def _walk(
        self,
        function: FunctionInfo,
        outcome: cabc.Callable[[FunctionInfo], Outcome],
    ) -> tuple[tuple[CallSite, ...], Outcome]:
        """Walk one function, given how its callees can end."""
        assumed = self._assumed.get(function, {})
        walker = FlowWalker(
            self._resolver,
            function,
            assumed,
            functools.partial(self._ends, outcome),
        )
        return walker.walk()

    def _ends(
        self, outcome: cabc.Callable[[FunctionInfo], Outcome], site: CallSite
    ) -> Outcome:
        """Return how control can leave a use of a callable."""
        # A method that never returns is only doubtful, because a subclass can
        # override a base method that raises ``NotImplementedError``.
        callee = site.callee
        if isinstance(callee, ClassInfo):
            callee = self._resolver.method(callee, "__init__")
        if callee is None or site.use is Use.SCHEDULE:
            return ANY_OUTCOME
        kind, _ = self._kind(callee)
        if kind in {"context", "generator"} or not self._runs(callee, site.use):
            return ANY_OUTCOME
        returns, raises = outcome(callee)
        if callee.owner is None:
            return Outcome(returns, raises)
        return Outcome(max(Reach.DOUBTFUL, returns), Reach.YES)

    def bodies(self, site: CallSite) -> cabc.Iterator[tuple[FunctionInfo, bool]]:
        """Yield each function body a site runs, and whether that is settled.

        Parameters
        ----------
        site : CallSite
            The call site to follow.

        Yields
        ------
        tuple[FunctionInfo, bool]
            A function, and whether the site certainly runs its body.
        """
        for body, effect in self._effects(site):
            if effect is not None:
                yield body, effect and site.is_certain

    def _effects(self, site: CallSite) -> cabc.Iterator[tuple[FunctionInfo, Certainty]]:
        """Yield each body a callee owns with the effect of the use on it."""
        callee = site.callee
        if isinstance(callee, FunctionInfo):
            yield callee, self._runs(callee, site.use)
        if not isinstance(callee, ClassInfo):
            return
        entered = _INSTANCE_ENTRY.get(site.use)
        effects = {"__init__": True} | dict.fromkeys(_CONTEXT_METHODS, entered)
        for name, effect in effects.items():
            method = self._resolver.method(callee, name)
            if method is not None:
                yield method, effect

    def _runs(self, function: FunctionInfo, use: Use) -> Certainty:
        """Return whether a use of a function's result runs its body."""
        kind, is_transparent = self._kind(function)
        running = _RUNNING_USES.get(kind)
        if use is Use.REFER:
            return False
        if running is None or use in running:
            return is_transparent
        return False if use is Use.FORWARD else None

    def _kind(self, function: FunctionInfo) -> tuple[str, bool]:
        """Classify how a function runs, and whether its decorators keep that."""
        names = set(self._decorators(function))
        is_transparent = names <= _CONTEXT_DECORATORS | _TRANSPARENT_DECORATORS
        if names & _CONTEXT_DECORATORS:
            return "context", is_transparent
        nodes = own_nodes(function.node.body)
        if any(isinstance(node, ast.Yield | ast.YieldFrom) for node in nodes):
            return "generator", is_transparent
        if isinstance(function.node, ast.AsyncFunctionDef):
            return "coroutine", is_transparent
        return "function", is_transparent

    def _decorators(self, function: FunctionInfo) -> cabc.Iterator[str | None]:
        """Yield each decorator's external name, or None for any other kind."""
        scope = Scope(function.module, function.parent)
        for decorator in function.node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            match self._resolver.resolve(target, scope):
                case (ExternalRef(name=name),):
                    yield name
                case _:
                    yield None
