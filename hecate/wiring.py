"""Search for a production path from an entry point to a required operation.

The search runs over two graphs. The first holds only uses the source settles,
so a path there is evidence. The second adds everything an unidentified call
could reach, so a target absent from both is missing. A target found only in
the second is unknown, and the first unsettled step says why.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .call_conditions import condition_keys
from .call_graph import CallGraph
from .call_index import FunctionInfo
from .call_resolution import Resolver
from .obligations import (
    Finding,
    Mode,
    Obligation,
    ObligationOutcome,
    ObligationResult,
)
from .path_search import Goal, Hop, Obstacle, PathSearch, search_paths
from .policy_entries import PolicyEntry, PolicyPart
from .scope_names import own_nodes

if typ.TYPE_CHECKING:
    from .call_index import CallIndex
    from .origins import OriginIndex

_DETAILS: dict[Obstacle, str] = {
    "opaque": "a call to a value that the source does not identify",
    "limit": "stopped at max_depth {0.max_depth}",
    "inert": "the target is used, but no reachable step can {0.action} it",
}


def evaluate_obligations(
    obligations: tuple[Obligation, ...],
    index: CallIndex,
    origins: OriginIndex,
) -> tuple[ObligationResult, ...]:
    """Evaluate every obligation in every mode it names.

    Parameters
    ----------
    obligations : tuple[Obligation, ...]
        The obligations to evaluate, in declared order.
    index : CallIndex
        Every definition in the scanned packages. This function reads no files.
    origins : OriginIndex
        Import provenance for the scanned packages.

    Returns
    -------
    tuple[ObligationResult, ...]
        Results in declared order, one for each mode, or one with no mode.
    """
    resolver = Resolver(index, origins)
    return tuple(
        ObligationResult(
            obligation=obligation,
            mode=mode.name if mode else None,
            location=PolicyEntry(PolicyPart.OBLIGATIONS, position),
            finding=_evaluate(resolver, obligation, mode),
        )
        for position, obligation in enumerate(obligations)
        for mode in obligation.modes or (None,)
    )


def _evaluate(resolver: Resolver, obligation: Obligation, mode: Mode | None) -> Finding:
    """Match every configured name to the source, then decide the obligation."""
    root = resolver.lookup(obligation.root)
    target = resolver.lookup(obligation.target)
    if not isinstance(root, FunctionInfo):
        return _unmatched(f"root {obligation.root!r} is not a scanned function")
    if target is None:
        return _unmatched(
            f"target {obligation.target!r} is not a scanned function or class"
        )
    stale = _stale_assumption(resolver, mode)
    if stale is not None:
        return _unmatched(stale)
    goal = Goal(target, obligation.action, obligation.max_depth)
    finding = _decide(goal, root, resolver, mode)
    if resolver.is_replaceable(obligation.root):
        return _doubted(finding, obligation.root)
    return finding


def _decide(
    goal: Goal, root: FunctionInfo, resolver: Resolver, mode: Mode | None
) -> Finding:
    """Search the settled uses, then every possible use, and compare them."""
    graph = CallGraph(resolver, mode)
    evidence = search_paths(graph, root, goal, settled=True).path
    if evidence:
        path = tuple(hop.step() for hop in evidence)
        return Finding(ObligationOutcome.EVIDENCED, path=path)
    possible = search_paths(graph, root, goal, settled=False)
    if possible.path:
        return _unsettled(possible.path, goal)
    for obstacle in ("opaque", "limit", "inert"):
        if obstacle in possible.obstacles:
            return _obstructed(obstacle, possible, goal)
    without_mode = search_paths(CallGraph(resolver, None), root, goal, settled=True)
    return _excluded(without_mode, possible)


def _doubted(finding: Finding, root: str) -> Finding:
    """Return an undecided finding for a root that may be another function."""
    if finding.outcome is ObligationOutcome.UNKNOWN:
        return finding
    detail = f"{root} may not name the function that this source defines"
    return dc.replace(finding, outcome=ObligationOutcome.UNKNOWN, detail=detail)


def _unmatched(detail: str) -> Finding:
    """Return the finding for configuration that names nothing."""
    return Finding(ObligationOutcome.UNMATCHED, detail)


def _stale_assumption(resolver: Resolver, mode: Mode | None) -> str | None:
    """Return why an assumption cannot apply, if one cannot."""
    for assumption in mode.assumptions if mode else ():
        function = resolver.lookup(assumption.function)
        if not isinstance(function, FunctionInfo):
            return f"assumed function {assumption.function!r} is not scanned"
        if assumption.expression not in condition_keys(own_nodes(function.node.body)):
            return (
                f"assumed condition {assumption.expression!r} does not occur in "
                f"{assumption.function!r}"
            )
    return None


def _unsettled(path: tuple[Hop, ...], goal: Goal) -> Finding:
    """Return an unknown finding for a path with a step that may not happen."""
    cause = next(hop for hop in path if not hop.is_certain)
    return Finding(
        ObligationOutcome.UNKNOWN,
        f"cannot establish that this step reaches {goal.target.name}",
        tuple(hop.step() for hop in path),
        cause.step(),
    )


def _obstructed(obstacle: Obstacle, search: PathSearch, goal: Goal) -> Finding:
    """Return the finding for a search that something kept from the target."""
    # An unused construction is an omission. The other obstacles hide what lies
    # beyond them, so the obligation is undecided.
    is_omission = obstacle == "inert"
    outcome = ObligationOutcome.MISSING if is_omission else ObligationOutcome.UNKNOWN
    cause = search.obstacles[obstacle].step()
    return Finding(outcome, _DETAILS[obstacle].format(goal), cause=cause)


def _excluded(without_mode: PathSearch, searched: PathSearch) -> Finding:
    """Return a missing finding, naming the step that only the mode removes."""
    for hop in without_mode.path:
        if hop.site not in searched.sites:
            detail = "the mode excludes this step"
            return Finding(ObligationOutcome.MISSING, detail, cause=hop.step())
    return Finding(ObligationOutcome.MISSING, "no reachable path")
