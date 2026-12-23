"""The policy's decision about one resolved dependency.

Real imports and policy assertions both ask :func:`decide_edge`. Keeping the
precedence in one function that records nothing means an assertion can test a
dependency before any source file contains it, and cannot disagree with the
check that later sees the real import.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .origins import OriginIndex, Resolution
from .policy import EdgeState

if typ.TYPE_CHECKING:
    from .policy import ArchitecturePolicy, IgnoredImport, ModuleGroup


@dc.dataclass(frozen=True, slots=True)
class Decision:
    """What the policy says about one importer and one resolved target.

    ``state`` is ``None`` when the edge is out of scope because it reaches an
    external package on which the policy takes no position.
    """

    state: EdgeState | None
    importer_group: ModuleGroup | None
    imported_group: ModuleGroup | None
    exception: IgnoredImport | None = None


def decide_edge(
    importer: str, imported: str, *, policy: ArchitecturePolicy, origins: OriginIndex
) -> Decision:
    """Decide one edge without recording it.

    Precedence is fixed so an outcome never depends on evaluation order
    elsewhere. An unclaimed external target is out of scope. An allowed target
    is permitted before any ignore is consulted, which is what leaves a stale
    ignore detectable. A documented ignore then covers every other outcome.

    Parameters
    ----------
    importer : str
        The dotted name of the importing module.
    imported : str
        One resolved origin of the import.
    policy : ArchitecturePolicy
        The effective policy.
    origins : OriginIndex
        Provenance for the scanned packages.

    Returns
    -------
    Decision
        The outcome, the matched groups, and any exception that applied.
    """
    resolution = origins.resolve(imported)
    groups = (policy.group_for(importer), policy.group_for(imported))
    if resolution is Resolution.EXTERNAL and not _claims_external(groups[1], policy):
        return Decision(None, *groups)
    state = _state_before_ignores(groups, resolution=resolution, policy=policy)
    if state is EdgeState.PERMITTED:
        return Decision(state, *groups)
    exception = policy.ignored_import_for(importer, imported)
    if exception is not None:
        return Decision(EdgeState.EXEMPTED, *groups, exception)
    return Decision(state, *groups)


def _state_before_ignores(
    groups: tuple[ModuleGroup | None, ModuleGroup | None],
    *,
    resolution: Resolution,
    policy: ArchitecturePolicy,
) -> EdgeState:
    """Return the outcome of an in-scope edge no ignore covers."""
    if resolution is Resolution.UNRESOLVED_INTERNAL:
        return EdgeState.UNRESOLVED
    importer_group, imported_group = groups
    if importer_group is None or imported_group is None:
        return EdgeState.UNCLASSIFIED
    if policy.is_allowed(importer_group.name, imported_group.name):
        return EdgeState.PERMITTED
    if policy.is_warned(importer_group.name, imported_group.name):
        return EdgeState.WARNED
    return EdgeState.FORBIDDEN


def _claims_external(
    imported_group: ModuleGroup | None, policy: ArchitecturePolicy
) -> bool:
    """Return whether the policy takes a position on an external dependency.

    ``include_external_packages`` widens what *can* be classified; it does not
    assert that every third-party import was classified. So an external edge is
    in scope only when the option is enabled *and* a configured group claims
    its prefix. Anything else is a dependency the policy never expressed an
    opinion about, and is skipped rather than reported: otherwise every stdlib
    import would become an unclassified failure once strict mode meets
    external packages.
    """
    return policy.include_external_packages and imported_group is not None
