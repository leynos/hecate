"""Evaluate assertions against a policy built in memory.

The evaluator answers a question about the policy. It must not need a
configuration file, a source tree, or a rendered report to do so.
"""

from __future__ import annotations

from hecate.assertions import (
    AssertionOutcome,
    GroupMatch,
    PolicyAssertion,
    Responsible,
    evaluate_assertions,
)
from hecate.namespaces import ModuleNamespace
from hecate.origins import OriginIndex
from hecate.policy import ArchitecturePolicy, ModuleGroup
from hecate.policy_entries import PolicyEntry, PolicyPart
from hecate.policy_keys import PolicyKeys
from hecate.policy_report import PolicySource, entry_key

_ORIGINS = OriginIndex(
    namespaces={
        name: ModuleNamespace(name, ()) for name in ("app.render", "app.store")
    },
    package_names=("app",),
)
_POLICY = ArchitecturePolicy(
    groups=(
        ModuleGroup("render", ("app.render",), ("render", "storage")),
        ModuleGroup("storage", ("app.store",), ("storage",)),
    )
)


def test_evaluation_needs_only_the_policy_and_origins() -> None:
    """A failing assertion names policy entries, not places in a file."""
    assertion = PolicyAssertion(
        "separate", "app.render", "app.store", AssertionOutcome.FORBIDDEN
    )

    (result,) = evaluate_assertions((assertion,), policy=_POLICY, origins=_ORIGINS)

    assert result.is_failure, "a permitted edge must break the prohibition"
    assert result.actual is AssertionOutcome.ALLOWED, (
        f"the policy allows this edge, but the result says {result.actual}"
    )
    assert result.location == PolicyEntry(PolicyPart.ASSERTIONS, 0), (
        "the result must identify the assertion by its declared position"
    )
    assert result.target_group == GroupMatch(
        "storage", "app.store", PolicyEntry(PolicyPart.GROUPS, 1, "prefixes", 0)
    ), "the match must identify the group and prefix by position"
    assert result.responsible == Responsible(
        PolicyEntry(PolicyPart.GROUPS, 0, "allowed", 1),
        "group 'render' allows 'storage'",
    ), "the grant that decided the edge must be identified by position"


def test_every_policy_part_has_a_configuration_key() -> None:
    """The report must be able to locate whatever the evaluator blames."""
    source = PolicySource("architecture.toml", PolicyKeys())
    keys = {entry_key(PolicyEntry(part), source) for part in PolicyPart}
    assert len(keys) == len(PolicyPart), f"parts must not share a key: {keys}"
    entry = PolicyEntry(PolicyPart.GROUPS, 2, "prefixes", 1)
    assert entry_key(entry, source) == "tool.hecate.groups[2].prefixes[1]", (
        "an entry must translate to the TOML key a reader can find"
    )
