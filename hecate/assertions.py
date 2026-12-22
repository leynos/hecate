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

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config import HecateConfig
    from .policy import ArchitecturePolicy

#: Rule identifier for a policy assertion that did not hold.
ASSERTION_RULE_ID = "HEC003"


class AssertionOutcome(enum.StrEnum):
    """The decision an assertion expects or receives."""

    ALLOWED = "allowed"
    WARNED = "warned"
    FORBIDDEN = "forbidden"
    IGNORED = "ignored"
    UNCHECKED = "unchecked"
    """An endpoint is unclassified, unresolved, or an unclaimed external name."""

    UNMATCHED = "unmatched"
    """A selector names nothing in the scanned tree. This never passes."""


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
    """One named expectation about a source module and a target."""

    name: str
    source: str
    target: str
    expect: AssertionOutcome


@dc.dataclass(frozen=True, slots=True)
class GroupMatch:
    """The group and prefix that classified an endpoint."""

    name: str
    prefix: str
    location: str


@dc.dataclass(frozen=True, slots=True)
class Responsible:
    """The configuration entry that produced a decision."""

    location: str
    detail: str


@dc.dataclass(frozen=True, slots=True)
class AssertionResult:
    """The policy's answer to one assertion."""

    assertion: PolicyAssertion
    location: str
    config_path: str
    actual: AssertionOutcome
    evaluated_target: str
    responsible: Responsible
    source_group: GroupMatch | None = None
    target_group: GroupMatch | None = None

    @property
    def is_failure(self) -> bool:
        """Whether the decision differs from the expectation."""
        return self.actual is not self.assertion.expect

    def render(self) -> str:
        """Render a deterministic single-line failure."""
        source = self.source_group.name if self.source_group else "?"
        target = self.target_group.name if self.target_group else "?"
        return (
            f"{ASSERTION_RULE_ID}: assertion {self.assertion.name!r} failed "
            f"({self.config_path}: {self.location}): {self.assertion.source} -> "
            f"{self.evaluated_target} expected {self.assertion.expect.value}, "
            f"got {self.actual.value} ({source} -> {target}) "
            f"from {self.responsible.location}: {self.responsible.detail}"
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-safe mapping for a passing or failing assertion."""
        return {
            "rule_id": ASSERTION_RULE_ID,
            "assertion": self.assertion.name,
            "config_path": self.config_path,
            "location": self.location,
            "source": self.assertion.source,
            "target": self.assertion.target,
            "evaluated_target": self.evaluated_target,
            "expected": self.assertion.expect.value,
            "actual": self.actual.value,
            "passed": not self.is_failure,
            "source_group": dc.asdict(self.source_group) if self.source_group else None,
            "target_group": dc.asdict(self.target_group) if self.target_group else None,
            "responsible": dc.asdict(self.responsible),
        }


def evaluate_assertions(
    config: HecateConfig, origins: OriginIndex
) -> tuple[AssertionResult, ...]:
    """Evaluate every configured assertion in declared order.

    Parameters
    ----------
    config : HecateConfig
        Loaded configuration holding the assertions and the effective policy,
        including any command-line override.
    origins : OriginIndex
        Provenance for the scanned packages.

    Returns
    -------
    tuple[AssertionResult, ...]
        One result per assertion, whether or not it passed.
    """
    config_path = str(config.source_path or "")
    return tuple(
        _evaluate(
            assertion,
            _Site(f"tool.hecate.assertions[{index}]", config_path),
            policy=config.policy,
            origins=origins,
        )
        for index, assertion in enumerate(config.assertions)
    )


@dc.dataclass(frozen=True, slots=True)
class _Site:
    """Where an assertion is declared."""

    location: str
    config_path: str


def _evaluate(
    assertion: PolicyAssertion,
    site: _Site,
    *,
    policy: ArchitecturePolicy,
    origins: OriginIndex,
) -> AssertionResult:
    """Decide one assertion from the origins its import would reach."""
    stale = _stale_selector(assertion, site, origins)
    if stale is not None:
        return AssertionResult(
            assertion=assertion,
            location=site.location,
            config_path=site.config_path,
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
        location=site.location,
        config_path=site.config_path,
        actual=_OUTCOMES[decision.state],
        evaluated_target=target,
        responsible=_responsible(decision, (assertion.source, target), policy),
        source_group=_group_match(decision.importer_group, assertion.source, policy),
        target_group=_group_match(decision.imported_group, target, policy),
    )


def _rank(outcome: AssertionOutcome, expect: AssertionOutcome) -> tuple[int, int]:
    """Order the origins of one import so that the reported one decides it.

    An origin the assertion did not expect comes first, so neither a gap nor a
    violation can hide behind an origin that satisfies the expectation. A
    permitted origin comes last, because it adds nothing to a finding about
    another one.
    """
    if outcome is expect:
        return 1, 0
    is_permitted = outcome is AssertionOutcome.ALLOWED
    return (2 if is_permitted else 0), _PRECEDENCE.index(outcome)


def _stale_selector(
    assertion: PolicyAssertion, site: _Site, origins: OriginIndex
) -> Responsible | None:
    """Return the selector that names nothing, if either one does."""
    if assertion.source not in origins.namespaces:
        return Responsible(
            f"{site.location}.source",
            f"source {assertion.source!r} is not a scanned module",
        )
    if origins.resolve(assertion.target) is Resolution.UNRESOLVED_INTERNAL:
        return Responsible(
            f"{site.location}.target",
            f"target {assertion.target!r} matches no scanned module or symbol",
        )
    return None


def _hypothetical_origins(target: str, origins: OriginIndex) -> cabc.Iterable[str]:
    """Return the origins an import of ``target`` would reach.

    Python can only reach an internal symbol through a ``from`` import, which
    also depends on the module that holds it.
    """
    if target in origins.namespaces or not origins.is_internal(target):
        return origins.origins_for(target)
    module, _, symbol = target.rpartition(".")
    return expand_from(module, (symbol,), origins=origins)


def _group_location(group: ModuleGroup, policy: ArchitecturePolicy) -> str:
    """Return the configuration key of a declared group."""
    return f"tool.hecate.groups[{policy.groups.index(group)}]"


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
    location = f"{_group_location(group, policy)}.prefixes[{index}]"
    return GroupMatch(group.name, prefix, location)


def _responsible(
    decision: Decision, edge: tuple[str, str], policy: ArchitecturePolicy
) -> Responsible:
    """Return the configuration entry that decided an edge."""
    match decision:
        case Decision(exception=IgnoredImport() as exception):
            index = policy.ignores.index(exception)
            return Responsible(
                f"tool.hecate.ignore_imports[{index}]", f"exception: {exception.reason}"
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
    location = _group_location(importer, policy)
    if imported in importer.allowed:
        return Responsible(
            f"{location}.allowed[{importer.allowed.index(imported)}]",
            f"group {importer.name!r} allows {imported!r}",
        )
    if imported in importer.warn:
        return Responsible(
            f"{location}.warn[{importer.warn.index(imported)}]",
            f"group {importer.name!r} tolerates {imported!r} as a warning",
        )
    return Responsible(
        f"{location}.allowed",
        f"group {importer.name!r} does not list {imported!r} in allowed or warn",
    )


def _responsible_for_gap(
    decision: Decision, edge: tuple[str, str], policy: ArchitecturePolicy
) -> Responsible:
    """Explain an edge that policy never reached."""
    if decision.state is EdgeState.UNRESOLVED:
        return Responsible(
            "tool.hecate.package", f"{edge[1]!r} resolves to no scanned module"
        )
    if decision.state is None and not policy.include_external_packages:
        return Responsible(
            "tool.hecate.include_external_packages",
            "checks on external packages are disabled",
        )
    groups = (decision.importer_group, decision.imported_group)
    unclaimed = " or ".join(
        repr(module)
        for module, group in zip(edge, groups, strict=True)
        if group is None
    )
    return Responsible("tool.hecate.groups", f"no group matches {unclaimed}")
