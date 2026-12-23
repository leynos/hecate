"""Call sites under one mode, and the function bodies each of them runs.

:mod:`hecate.call_flow` lists what one function uses. This module adds what
each use leads to, which depends on the kind of function: calling a coroutine
function runs nothing until something awaits the result.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import enum
import functools
import typing as typ

from .call_flow import FlowWalker
from .call_index import ClassInfo, FunctionInfo
from .call_refs import ExternalRef, Scope
from .call_returns import CallOutcomes
from .call_sites import ANY_OUTCOME, EXIT_USES, LATER_USES, Outcome, Reach, Use
from .scope_names import own_nodes, plain_assignment

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_resolution import Resolver
    from .call_sites import CallSite
    from .obligations import Mode

#: Whether a use has an effect: settled, possible, or None for not at all.
type Certainty = bool | None

#: How a function runs when one of these decorates it.
_CONTEXT_DECORATORS = {
    "contextlib.asynccontextmanager": "async context",
    "contextlib.contextmanager": "context",
}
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
#: The method that each use of a context manager calls.
_CONTEXT_METHODS = {
    Use.ENTER: "__enter__",
    Use.EXIT: "__exit__",
    Use.ENTER_ASYNC: "__aenter__",
    Use.EXIT_ASYNC: "__aexit__",
}
#: The way to enter that a manager with the other protocol supports.
_OTHER_ENTRY = {Use.ENTER: Use.ENTER_ASYNC, Use.ENTER_ASYNC: Use.ENTER}

#: The use that runs a body which a plain call only prepares.
_RUNNING_USES = {
    "coroutine": frozenset({Use.AWAIT, Use.SCHEDULE}),
    "context": frozenset({Use.ENTER, Use.EXIT}),
    "async context": frozenset({Use.ENTER_ASYNC, Use.EXIT_ASYNC}),
    "generator": frozenset({Use.ITERATE, Use.EXHAUST}),
}
#: The kinds of function that stop at a ``yield``.
_SUSPENDING = frozenset({"context", "async context", "generator"})


class Part(enum.Enum):
    """How much of a function one use runs.

    Attributes
    ----------
    WHOLE
        The whole body.
    ENTRY
        The code before the first ``yield``.
    EXIT
        The code that runs only after a ``yield``.
    """

    WHOLE = enum.auto()
    ENTRY = enum.auto()
    EXIT = enum.auto()


@dc.dataclass(frozen=True, slots=True)
class Run:
    """The code that one use of a callable runs.

    Attributes
    ----------
    function : FunctionInfo
        The function that holds the code.
    part : Part
        How much of the function runs.
    """

    function: FunctionInfo
    part: Part = Part.WHOLE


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
        self._sites: dict[Run, tuple[CallSite, ...]] = {}
        self._outcomes = CallOutcomes(self._ending)
        for assumption in mode.assumptions if mode else ():
            function = resolver.lookup(assumption.function)
            if isinstance(function, FunctionInfo):
                assumed = self._assumed.setdefault(function, {})
                assumed[assumption.expression] = assumption.value

    def sites(self, run: Run) -> tuple[CallSite, ...]:
        """Return the reachable call sites of one run.

        Parameters
        ----------
        run : Run
            The code to examine.

        Returns
        -------
        tuple[CallSite, ...]
            The sites in source order.
        """
        if run not in self._sites:
            self._sites[run] = self._find(run)
        return self._sites[run]

    def _find(self, run: Run) -> tuple[CallSite, ...]:
        """Walk the function that holds a run, and keep what the run reaches."""
        if run.part is Part.EXIT:
            # Leaving reaches what entering does not, or does not surely reach.
            before = {*self.sites(Run(run.function, Part.ENTRY))}
            return tuple(
                site for site in self.sites(Run(run.function)) if site not in before
            )
        walker = self._walker(run.function, self._outcomes.of)
        found, _ = walker.walk(is_entry=run.part is Part.ENTRY)
        return found

    def _walker(
        self,
        function: FunctionInfo,
        outcome: cabc.Callable[[FunctionInfo], Outcome],
    ) -> FlowWalker:
        """Prepare to walk one function, given how its callees can end."""
        assumed = self._assumed.get(function, {})
        return FlowWalker(
            self._resolver,
            function,
            assumed,
            functools.partial(self._ends, outcome),
        )

    def _ending(
        self,
        function: FunctionInfo,
        outcome: cabc.Callable[[FunctionInfo], Outcome],
    ) -> Outcome:
        """Return how one body can end, given how its callees can."""
        _, found = self._walker(function, outcome).walk()
        if self._kind(function)[0] not in _SUSPENDING:
            return found
        _, begun = self._walker(function, outcome).walk(is_entry=True)
        return found._replace(passes=begun.returns)

    def _ends(
        self, outcome: cabc.Callable[[FunctionInfo], Outcome], site: CallSite
    ) -> Outcome:
        """Return how control can leave a use of a callable."""
        bodies = [body for body, effect in self._effects(site) if effect]
        returns = Reach.YES
        raises = Reach.NO if bodies else Reach.YES
        yields = passes = Reach.DOUBTFUL
        for body in bodies:
            left = self._outcome_of(body, site, outcome)
            returns, raises = min(returns, left.returns), max(raises, left.raises)
            if self._part(body, site) is Part.ENTRY:
                yields, passes = left.yields, left.passes
        is_dropping = site.use in EXIT_USES.values() and any(map(_may_drop, bodies))
        suppresses = Reach.DOUBTFUL if is_dropping else Reach.NO
        return Outcome(returns, raises, yields, passes, suppresses=suppresses)

    def _outcome_of(
        self,
        body: FunctionInfo,
        site: CallSite,
        outcome: cabc.Callable[[FunctionInfo], Outcome],
    ) -> Outcome:
        """Return how control can leave one body that a use runs."""
        if site.use is Use.SCHEDULE:
            return ANY_OUTCOME
        found = outcome(body)
        # Entering a context manager that does not yield raises, and so does
        # leaving one that yields again. A plain generator can do either.
        match self._part(body, site):
            case Part.ENTRY if site.use is Use.ITERATE:
                begins = max(found.yields, found.returns)
                found = found._replace(returns=begins)
            case Part.ENTRY:
                found = Outcome(found.yields, Reach.YES)
            case Part.EXIT if site.use is not Use.EXHAUST:
                found = Outcome(found.resumes, Reach.YES)
        if body.owner is None:
            return found
        # A method that never returns is only doubtful, because a subclass can
        # override a base method that raises ``NotImplementedError``.
        returns = max(Reach.DOUBTFUL, found.returns)
        return Outcome(returns, Reach.YES, Reach.DOUBTFUL, Reach.DOUBTFUL)

    def can_enter(self, site: CallSite) -> bool:
        """Return whether a statement suits the protocol of its context manager.

        Parameters
        ----------
        site : CallSite
            The call site that enters a scanned function or class.

        Returns
        -------
        bool
            ``False`` when the callee supports only the other statement.
        """
        match site.callee:
            case FunctionInfo() as function:
                return self._runs(function, site.use) is not None
            case ClassInfo() as cls:
                own, other = (
                    self._resolver.hierarchy.method(cls, _CONTEXT_METHODS[use])
                    for use in (site.use, _OTHER_ENTRY[site.use])
                )
                return own is not None or other is None
            case _:
                return True

    def bodies(self, site: CallSite) -> cabc.Iterator[tuple[Run, bool]]:
        """Yield the code a site runs, and whether that is settled.

        Parameters
        ----------
        site : CallSite
            The call site to follow.

        Yields
        ------
        tuple[Run, bool]
            The code, and whether the site certainly runs it.
        """
        previous: FunctionInfo | None = None
        is_certain = site.is_certain
        for body, effect in self._effects(site):
            if effect is None:
                continue
            # Each method runs only if the one before it returns.
            if previous is not None:
                ending = self._outcome_of(previous, site, self._outcomes.of)
                is_certain = is_certain and ending.returns is Reach.YES
            yield Run(body, self._part(body, site)), effect and is_certain
            previous = body

    def _part(self, body: FunctionInfo, site: CallSite) -> Part:
        """Return how much of a body a use runs."""
        if body is not site.callee or self._kind(body)[0] not in _SUSPENDING:
            return Part.WHOLE
        if site.use in LATER_USES:
            return Part.ENTRY
        return Part.EXIT if site.use in LATER_USES.values() else Part.WHOLE

    def _effects(self, site: CallSite) -> cabc.Iterator[tuple[FunctionInfo, Certainty]]:
        """Yield each body a callee owns with the effect of the use on it."""
        callee = site.callee
        if isinstance(callee, FunctionInfo):
            yield callee, self._runs(callee, site.use)
        if not isinstance(callee, ClassInfo):
            return
        hierarchy = self._resolver.hierarchy
        for name, effect in self._class_effects(callee, site.use).items():
            method = hierarchy.method(callee, name)
            if method is not None:
                yield method, effect and hierarchy.is_settled(method)

    def _class_effects(self, cls: ClassInfo, use: Use) -> dict[str, Certainty]:
        """Return the special methods that a use of a class's result runs."""
        effects: dict[str, Certainty] = {}
        if use not in LATER_USES.values():
            allocator = self._resolver.hierarchy.method(cls, "__new__")
            effects["__new__"] = True
            effects["__init__"] = allocator is None or _allocates(allocator)
        if use is Use.FORWARD:
            effects |= dict.fromkeys(_CONTEXT_METHODS.values(), False)
        elif use in _CONTEXT_METHODS:
            effects[_CONTEXT_METHODS[use]] = True
        return effects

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
        is_transparent = names <= _CONTEXT_DECORATORS.keys() | _TRANSPARENT_DECORATORS
        for name, kind in _CONTEXT_DECORATORS.items():
            if name in names:
                return kind, is_transparent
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


def _allocates(allocator: FunctionInfo) -> bool:
    """Return whether ``__new__`` visibly returns what another one makes."""
    # Python runs ``__init__`` only on an instance of the class itself.
    made = {
        alias[0].id
        for node in own_nodes(allocator.node.body)
        if (alias := plain_assignment(node)) and _is_allocation(alias[1])
    }
    return any(
        _is_allocation(node.value)
        or (isinstance(node.value, ast.Name) and node.value.id in made)
        for node in own_nodes(allocator.node.body)
        if isinstance(node, ast.Return)
    )


def _is_allocation(value: ast.expr | None) -> bool:
    """Return whether an expression calls some ``__new__`` method."""
    match value:
        case ast.Call(func=ast.Attribute(attr="__new__")):
            return True
        case _:
            return False


def _may_drop(body: FunctionInfo) -> bool:
    """Return whether leaving a context manager can drop an exception."""
    # A generator drops one by catching it, and a method by returning a true
    # value.
    for node in own_nodes(body.node.body):
        match node:
            case ast.Return(value=None | ast.Constant(value=None | False)):
                continue
            case ast.Return() | ast.ExceptHandler() | ast.With() | ast.AsyncWith():
                return True
    return False
