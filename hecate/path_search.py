"""Breadth-first search for a use that performs a required action.

The search visits each run of a function once, so the first path found is a
shortest one. It also keeps the first obstacle of each kind, from which
:mod:`hecate.wiring` explains why a target was not reached.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import typing as typ

from .call_graph import Run
from .call_sites import EXIT_USES, CallSite, Reach, Use
from .obligations import Action, Step

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_graph import CallGraph
    from .call_index import ClassInfo, FunctionInfo
    from .call_sites import Certainty

_ACTION_USES = {
    Action.CALL: frozenset(Use) - {Use.REFER},
    Action.AWAIT: frozenset({Use.AWAIT}),
    Action.ENTER: frozenset(EXIT_USES),
}

#: What a use that may fail means for an action that needs it to succeed.
_CERTAINTIES: dict[Reach, Certainty] = {
    Reach.NO: None,
    Reach.DOUBTFUL: False,
    Reach.YES: True,
}

type Obstacle = typ.Literal["opaque", "inert", "limit"]
"""Why a search stopped short of the goal.

``opaque`` is a call to an unidentified value, ``inert`` a use of the target
that does not perform the action, and ``limit`` a step beyond the depth limit.
"""


@dc.dataclass(frozen=True, slots=True)
class Goal:
    """What a search looks for, and how far it may go.

    Attributes
    ----------
    target : FunctionInfo | ClassInfo
        The definition to reach.
    action : Action
        How the target must be used.
    max_depth : int
        The longest path to search.
    """

    target: FunctionInfo | ClassInfo
    action: Action
    max_depth: int


@dc.dataclass(frozen=True, slots=True)
class Hop:
    """A call site together with the function that contains it.

    Attributes
    ----------
    caller : FunctionInfo
        The function that holds the site.
    site : CallSite
        The use that the hop follows.
    is_certain : bool
        Whether the source settles this hop.
    """

    caller: FunctionInfo
    site: CallSite
    is_certain: bool

    def step(self) -> Step:
        """Return the reportable form of this hop.

        Returns
        -------
        Step
            The step, with names and positions instead of syntax trees.
        """
        callee = self.site.callee
        return Step(
            caller=self.caller.name,
            callee=callee.name if callee else self.site.expression,
            use=self.site.use.value,
            source_path=str(self.caller.source_path),
            line=self.site.line,
            branches=self.site.branches,
        )


type _Pending = tuple[Run, tuple[Hop, ...]]


def search_paths(
    graph: CallGraph, root: FunctionInfo, goal: Goal, *, settled: bool
) -> PathSearch:
    """Search from ``root`` over settled uses only, or over every possible use.

    Parameters
    ----------
    graph : CallGraph
        The call graph under one mode.
    root : FunctionInfo
        The entry point.
    goal : Goal
        The target and the depth limit.
    settled : bool
        Whether to follow only the uses that the source settles.

    Returns
    -------
    PathSearch
        The completed search.
    """
    search = PathSearch(graph, goal, settled=settled)
    search.run(root)
    return search


class PathSearch:
    """One search and its findings, visiting each run at most once.

    Parameters
    ----------
    graph : CallGraph
        The call graph under one mode.
    goal : Goal
        The target and the depth limit.
    settled : bool
        Whether to follow only the uses that the source settles.

    Attributes
    ----------
    path : tuple[Hop, ...]
        The shortest path found, or an empty tuple.
    sites : set[CallSite]
        Every use considered.
    obstacles : dict[Obstacle, Hop]
        The first hop of each kind that led nowhere.
    """

    def __init__(self, graph: CallGraph, goal: Goal, *, settled: bool) -> None:
        """Prepare a search that has visited nothing."""
        self._graph = graph
        self._goal = goal
        self._settled = settled
        self._visited: set[Run] = set()
        self.path: tuple[Hop, ...] = ()
        self.sites: set[CallSite] = set()
        self.obstacles: dict[Obstacle, Hop] = {}

    def run(self, root: FunctionInfo) -> None:
        """Search outwards until the goal or the last reachable function.

        Parameters
        ----------
        root : FunctionInfo
            The entry point.
        """
        first = Run(root)
        self._visited.add(first)
        queue: collections.deque[_Pending] = collections.deque([(first, ())])
        while queue and not self.path:
            run, path = queue.popleft()
            queue.extend(self._visit(run, path))

    def _visit(self, run: Run, path: tuple[Hop, ...]) -> cabc.Iterator[_Pending]:
        """Yield the unvisited code that one run leads to, stopping at the goal."""
        for site in self._graph.sites(run):
            self.sites.add(site)
            if self._ends(Hop(run.function, site, site.is_certain), path):
                return
            yield from self._beyond(run.function, site, path)

    def _beyond(
        self, function: FunctionInfo, site: CallSite, path: tuple[Hop, ...]
    ) -> cabc.Iterator[_Pending]:
        """Claim the unvisited code that one site runs."""
        for body, is_certain in self._graph.bodies(site):
            hop = Hop(function, site, is_certain)
            if not self._accepts(hop) or body in self._visited:
                continue
            if len(path) + 1 >= self._goal.max_depth:
                self.obstacles.setdefault("limit", hop)
                continue
            self._visited.add(body)
            yield body, (*path, hop)

    def _ends(self, hop: Hop, path: tuple[Hop, ...]) -> bool:
        """Record the path if a use reaches the goal, or why it does not."""
        callee = hop.site.callee
        if callee is None:
            self.obstacles.setdefault("opaque", hop)
        if callee is not self._goal.target:
            return False
        effect = self._satisfies(hop.site)
        if effect is None:
            self.obstacles.setdefault("inert", hop)
            return False
        last = dc.replace(hop, is_certain=effect and hop.is_certain)
        if self._accepts(last):
            self.path = (*path, last)
        return bool(self.path)

    def _accepts(self, hop: Hop) -> bool:
        """Return whether this search may rely on a hop."""
        return hop.is_certain or not self._settled

    def _satisfies(self, site: CallSite) -> Certainty:
        """Return whether a use of the target performs the required action."""
        action = self._goal.action
        if site.use is Use.REFER:
            return False
        if site.use in _ACTION_USES[action]:
            if action is Action.CALL:
                return True
            return _CERTAINTIES[self._graph.results.suits(site)]
        return False if site.use is Use.FORWARD else None
