"""Call sites under one mode, and the function bodies each of them runs.

:mod:`hecate.call_flow` lists what one function uses. This module adds what
each use leads to, which depends on the kind of function: calling a coroutine
function runs nothing until something awaits the result.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import functools
import typing as typ

from .call_flow import FlowWalker
from .call_index import FunctionInfo
from .call_kinds import Kind, kind_of
from .call_protocols import Protocols, may_drop
from .call_results import Results
from .call_returns import CallOutcomes
from .call_sites import ANY_OUTCOME, EXIT_USES, LATER_USES, Outcome, Reach, Use

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_resolution import Resolver
    from .call_sites import CallSite
    from .obligations import Mode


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
        self._protocols = Protocols(resolver)
        self._results = Results(resolver, self._protocols)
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

    def succeeds(self, site: CallSite) -> Reach:
        """Return how surely a use gets a result that it can take.

        Parameters
        ----------
        site : CallSite
            The use to examine.

        Returns
        -------
        Reach
            ``Reach.NO`` when the callee never returns, or returns something
            that makes the use raise.
        """
        # What an awaited or entered body does later is no concern here.
        called = self._ends(self._outcomes.of, dc.replace(site, use=Use.CALL))
        suits = self._results.suits(site, lambda _: Reach.YES)
        return min(called.returns, suits)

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
        if not self._is_suspending(function):
            return found
        _, begun = self._walker(function, outcome).walk(is_entry=True)
        return found._replace(passes=begun.returns)

    def _ends(
        self, outcome: cabc.Callable[[FunctionInfo], Outcome], site: CallSite
    ) -> Outcome:
        """Return how control can leave a use of a callable."""
        returns = self._results.suits(
            site, lambda handed: self._ends(outcome, handed).returns
        )
        if returns is Reach.NO:
            return Outcome(Reach.NO, Reach.YES)
        bodies = [body for body, effect in self._protocols.effects(site) if effect]
        raises = Reach.NO if bodies else Reach.YES
        yields = passes = Reach.DOUBTFUL
        for body in bodies:
            left = self._outcome_of(body, site, outcome)
            returns, raises = min(returns, left.returns), max(raises, left.raises)
            if self._part(body, site) is Part.ENTRY:
                yields, passes = left.yields, left.passes
        is_dropping = site.use in EXIT_USES.values() and any(map(may_drop, bodies))
        suppresses = Reach.DOUBTFUL if is_dropping else Reach.NO
        return Outcome(returns, raises, yields, passes, suppresses=suppresses)

    def _outcome_of(
        self,
        body: FunctionInfo,
        site: CallSite,
        outcome: cabc.Callable[[FunctionInfo], Outcome],
    ) -> Outcome:
        """Return how control can leave one body that a use runs."""
        kind = kind_of(body, self._resolver).kind
        if site.use is Use.SCHEDULE and kind is Kind.COROUTINE:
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
        for body, effect in self._protocols.effects(site):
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
        if body is not site.callee or not self._is_suspending(body):
            return Part.WHOLE
        if site.use in LATER_USES:
            return Part.ENTRY
        return Part.EXIT if site.use in LATER_USES.values() else Part.WHOLE

    def _is_suspending(self, function: FunctionInfo) -> bool:
        """Return whether a function stops at a ``yield``."""
        return kind_of(function, self._resolver).is_suspending
