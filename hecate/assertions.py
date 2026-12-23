"""Named expectations about the policy, evaluated without a source import.

A configuration edit can permit a dependency long before anyone writes it. An
assertion states the decision a project relies on, independently of the groups
that produce it, and fails as soon as those groups decide otherwise.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

from .decisions import Decision, decide_edge
from .expansion import expand_from
from .origins import OriginIndex, Resolution
from .policy import EdgeState, IgnoredImport, ModuleGroup, module_prefix_contains
from .policy_entries import PolicyEntry, PolicyPart

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .policy import ArchitecturePolicy

#: Rule identifier for a policy assertion that did not hold.
ASSERTION_RULE_ID = "HEC003"


class AssertionOutcome(enum.StrEnum):
    """The decision an assertion expects or receives.

    Attributes
    ----------
    ALLOWED
        The policy permits the dependency.
    WARNED
        The policy tolerates the dependency as a warning.
    FORBIDDEN
        The policy prohibits the dependency.
    IGNORED
        A documented exception exempts the dependency.
    UNCHECKED
        An endpoint is unclassified, unresolved, or an unclaimed external name.
    UNMATCHED
        A selector names nothing in the scanned tree. This never passes.
    """

    ALLOWED = "allowed"
    WARNED = "warned"
    FORBIDDEN = "forbidden"
    IGNORED = "ignored"
    UNCHECKED = "unchecked"
    UNMATCHED = "unmatched"


#: The outcomes a configuration may expect, in documented order.
EXPECTABLE_OUTCOMES: tuple[str, ...] = tuple(
    outcome.value
    for outcome in AssertionOutcome
    if outcome is not AssertionOutcome.UNMATCHED
)

_OUTCOMES: dict[EdgeState | None, AssertionOutcome] = {
    None: AssertionOutcome.UNCHECKED,
    EdgeState.PERMITTED: AssertionOutcome.ALLOWED,
    EdgeState.WARNED: AssertionOutcome.WARNED,
    EdgeState.FORBIDDEN: AssertionOutcome.FORBIDDEN,
    EdgeState.EXEMPTED: AssertionOutcome.IGNORED,
    EdgeState.UNCLASSIFIED: AssertionOutcome.UNCHECKED,
    EdgeState.UNRESOLVED: AssertionOutcome.UNCHECKED,
}

#: Which unexpected decision to report when an import reaches several origins.
_PRECEDENCE = (
    AssertionOutcome.FORBIDDEN,
    AssertionOutcome.UNCHECKED,
    AssertionOutcome.WARNED,
    AssertionOutcome.IGNORED,
    AssertionOutcome.ALLOWED,
)


@dc.dataclass(frozen=True, slots=True)
class PolicyAssertion:
    """One named expectation about a source module and a target.

    Attributes
    ----------
    name : str
        The unique name that reports use for the assertion.
    source : str
        The dotted name of the importing module.
    target : str
        The dotted name of the module, symbol, or external package it reaches.
    expect : AssertionOutcome
        The only decision that satisfies the assertion.
    """

    name: str
    source: str
    target: str
    expect: AssertionOutcome


@dc.dataclass(frozen=True, slots=True)
class GroupMatch:
    """The group and prefix that classified an endpoint.

    Attributes
    ----------
    name : str
        The group's name.
    prefix : str
        The first of the group's prefixes that contains the endpoint.
    location : PolicyEntry
        Where the policy declares that prefix.
    """

    name: str
    prefix: str
    location: PolicyEntry


@dc.dataclass(frozen=True, slots=True)
class Responsible:
    """The policy entry that produced a decision.

    Attributes
    ----------
    location : PolicyEntry
        The entry itself.
    detail : str
        What the entry says, or fails to say, about the edge.
    """

    location: PolicyEntry
    detail: str


@dc.dataclass(frozen=True, slots=True)
class AssertionResult:
    """The policy's answer to one assertion.

    Attributes
    ----------
    assertion : PolicyAssertion
        The expectation under test.
    location : PolicyEntry
        Where the policy declares the assertion.
    actual : AssertionOutcome
        The decision the policy reached.
    evaluated_target : str
        The origin that decided the outcome, which differs from the asserted
        target when that target re-exports something.
    responsible : Responsible
        The policy entry that produced the decision.
    source_group : GroupMatch | None
        The group that claims the source, if any does.
    target_group : GroupMatch | None
        The group that claims the evaluated target, if any does.
    """

    assertion: PolicyAssertion
    location: PolicyEntry
    actual: AssertionOutcome
    evaluated_target: str
    responsible: Responsible
    source_group: GroupMatch | None = None
    target_group: GroupMatch | None = None

    @property
    def is_failure(self) -> bool:
        """Whether the decision differs from the expectation.

        Returns
        -------
        bool
            ``True`` when the assertion does not hold.
        """
        return self.actual is not self.assertion.expect


def evaluate_assertions(
    assertions: tuple[PolicyAssertion, ...],
    *,
    policy: ArchitecturePolicy,
    origins: OriginIndex,
) -> tuple[AssertionResult, ...]:
    """Evaluate every assertion in declared order.

    Parameters
    ----------
    assertions : tuple[PolicyAssertion, ...]
        The expectations to test, in declared order.
    policy : ArchitecturePolicy
        The effective policy, including any command-line override.
    origins : OriginIndex
        Provenance for the scanned packages.

    Returns
    -------
    tuple[AssertionResult, ...]
        One result per assertion, whether or not it passed.
    """
    return tuple(
        _evaluate(
            assertion,
            PolicyEntry(PolicyPart.ASSERTIONS, index),
            policy=policy,
            origins=origins,
        )
        for index, assertion in enumerate(assertions)
    )


def _evaluate(
    assertion: PolicyAssertion,
    location: PolicyEntry,
    *,
    policy: ArchitecturePolicy,
    origins: OriginIndex,
) -> AssertionResult:
    """Decide one assertion from the origins its import would reach."""
    stale = _stale_selector(assertion, location, origins)
    if stale is not None:
        return AssertionResult(
            assertion=assertion,
            location=location,
            actual=AssertionOutcome.UNMATCHED,
            evaluated_target=assertion.target,
            responsible=stale,
            source_group=_group_match(
                policy.group_for(assertion.source), assertion.source, policy
            ),
            target_group=_group_match(
                policy.group_for(assertion.target), assertion.target, policy
            ),
        )
    decisions = (
        (origin, decide_edge(assertion.source, origin, policy=policy, origins=origins))
        for origin in _hypothetical_origins(assertion.target, origins)
    )
    target, decision = min(
        decisions,
        key=lambda item: _rank(_OUTCOMES[item[1].state], assertion.expect),
    )
    return AssertionResult(
        assertion=assertion,
        location=location,
        actual=_OUTCOMES[decision.state],
        evaluated_target=target,
        responsible=_responsible(decision, (assertion.source, target), policy),
        source_group=_group_match(decision.importer_group, assertion.source, policy),
        target_group=_group_match(decision.imported_group, target, policy),
    )


def _rank(outcome: AssertionOutcome, expect: AssertionOutcome) -> tuple[int, int]:
    """Order the origins of one import so that the reported one decides it."""
    # An origin the assertion did not expect comes first, so neither a gap nor
    # a violation can hide behind an origin that satisfies the expectation. A
    # permitted origin comes last, because it adds nothing to a finding about
    # another one.
    if outcome is expect:
        return 1, 0
    is_permitted = outcome is AssertionOutcome.ALLOWED
    return (2 if is_permitted else 0), _PRECEDENCE.index(outcome)


def _stale_selector(
    assertion: PolicyAssertion, location: PolicyEntry, origins: OriginIndex
) -> Responsible | None:
    """Return the selector that names nothing, if either one does."""
    if assertion.source not in origins.namespaces:
        return Responsible(
            dc.replace(location, field="source"),
            f"source {assertion.source!r} is not a scanned module",
        )
    if origins.resolve(assertion.target) is Resolution.UNRESOLVED_INTERNAL:
        return Responsible(
            dc.replace(location, field="target"),
            f"target {assertion.target!r} matches no scanned module or symbol",
        )
    return None


def _hypothetical_origins(target: str, origins: OriginIndex) -> cabc.Iterable[str]:
    """Return the origins an import of ``target`` would reach."""
    # Python can only reach an internal symbol through a ``from`` import, which
    # also depends on the module that holds it.
    if target in origins.namespaces or not origins.is_internal(target):
        return origins.origins_for(target)
    module, _, symbol = target.rpartition(".")
    return expand_from(module, (symbol,), origins=origins)


def _group_entry(
    group: ModuleGroup, field: str, position: int | None, policy: ArchitecturePolicy
) -> PolicyEntry:
    """Return a reference to one field of a declared group."""
    return PolicyEntry(PolicyPart.GROUPS, policy.groups.index(group), field, position)


def _group_match(
    group: ModuleGroup | None, module: str, policy: ArchitecturePolicy
) -> GroupMatch | None:
    """Return the first prefix in ``group`` that contains ``module``."""
    if group is None:
        return None
    index, prefix = next(
        (index, prefix)
        for index, prefix in enumerate(group.prefixes)
        if module_prefix_contains(prefix, module)
    )
    location = _group_entry(group, "prefixes", index, policy)
    return GroupMatch(group.name, prefix, location)


def _responsible(
    decision: Decision, edge: tuple[str, str], policy: ArchitecturePolicy
) -> Responsible:
    """Return the policy entry that decided an edge."""
    match decision:
        case Decision(exception=IgnoredImport() as exception):
            index = policy.ignores.index(exception)
            return Responsible(
                PolicyEntry(PolicyPart.EXCEPTIONS, index),
                f"exception: {exception.reason}",
            )
        case Decision(
            state=EdgeState.PERMITTED | EdgeState.WARNED | EdgeState.FORBIDDEN,
            importer_group=ModuleGroup() as importer,
            imported_group=ModuleGroup() as imported,
        ):
            return _responsible_group(importer, imported.name, policy)
        case _:
            return _responsible_for_gap(decision, edge, policy)


def _responsible_group(
    importer: ModuleGroup, imported: str, policy: ArchitecturePolicy
) -> Responsible:
    """Return the grant in ``importer`` that names ``imported``, or its absence."""
    if imported in importer.allowed:
        return Responsible(
            _group_entry(importer, "allowed", importer.allowed.index(imported), policy),
            f"group {importer.name!r} allows {imported!r}",
        )
    if imported in importer.warn:
        return Responsible(
            _group_entry(importer, "warn", importer.warn.index(imported), policy),
            f"group {importer.name!r} tolerates {imported!r} as a warning",
        )
    return Responsible(
        _group_entry(importer, "allowed", None, policy),
        f"group {importer.name!r} does not list {imported!r} in allowed or warn",
    )


def _responsible_for_gap(
    decision: Decision, edge: tuple[str, str], policy: ArchitecturePolicy
) -> Responsible:
    """Explain an edge that policy never reached."""
    if decision.state is EdgeState.UNRESOLVED:
        return Responsible(
            PolicyEntry(PolicyPart.PACKAGES),
            f"{edge[1]!r} resolves to no scanned module",
        )
    if decision.state is None and not policy.include_external_packages:
        return Responsible(
            PolicyEntry(PolicyPart.EXTERNAL_SCOPE),
            "checks on external packages are disabled",
        )
    groups = (decision.importer_group, decision.imported_group)
    unclaimed = " or ".join(
        repr(module)
        for module, group in zip(edge, groups, strict=True)
        if group is None
    )
    return Responsible(PolicyEntry(PolicyPart.GROUPS), f"no group matches {unclaimed}")
