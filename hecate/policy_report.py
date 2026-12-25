"""Translation of policy results into configuration keys, text, and JSON.

The evaluators name policy entries and know nothing about TOML or files. This
module supplies both, so a reader can find the entry a result refers to.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .assertions import ASSERTION_RULE_ID
from .policy_entries import PolicyEntry, PolicyPart

if typ.TYPE_CHECKING:
    from .assertions import AssertionResult, GroupMatch
    from .policy_keys import PolicyKeys

#: The parts with a single key. :class:`PolicyKeys` holds the other two.
_KEYS = {
    PolicyPart.ASSERTIONS: "assertions",
    PolicyPart.EXCEPTIONS: "ignore_imports",
    PolicyPart.GROUPS: "groups",
    PolicyPart.OBLIGATIONS: "obligations",
}


@dc.dataclass(frozen=True, slots=True)
class PolicySource:
    """Where a policy was written.

    Attributes
    ----------
    path : str
        The configuration file, or an empty string when there is none.
    keys : PolicyKeys
        What supplied the settings that have several possible sources.
    """

    path: str
    keys: PolicyKeys


def entry_key(entry: PolicyEntry, source: PolicySource) -> str:
    """Return the configuration key that declares a policy entry.

    Parameters
    ----------
    entry : PolicyEntry
        The entry an evaluator named.
    source : PolicySource
        Where the policy was written.

    Returns
    -------
    str
        A dotted TOML key, such as ``tool.hecate.groups[2].prefixes[0]``, or
        the command-line option that replaced it.
    """
    if entry.part is PolicyPart.PACKAGES:
        return source.keys.packages
    if entry.part is PolicyPart.EXTERNAL_SCOPE:
        return source.keys.external_scope
    index = "" if entry.index is None else f"[{entry.index}]"
    field = "" if entry.field is None else f".{entry.field}"
    position = "" if entry.position is None else f"[{entry.position}]"
    return f"tool.hecate.{_KEYS[entry.part]}{index}{field}{position}"


def render_assertion(result: AssertionResult, source: PolicySource) -> str:
    """Render a failed assertion as one deterministic line.

    Parameters
    ----------
    result : AssertionResult
        The failed result.
    source : PolicySource
        Where the policy was written.

    Returns
    -------
    str
        The diagnostic, without a trailing newline.
    """
    importer = result.source_group.name if result.source_group else "?"
    imported = result.target_group.name if result.target_group else "?"
    cause = entry_key(result.responsible.location, source)
    return (
        f"{ASSERTION_RULE_ID}: assertion {result.assertion.name!r} failed "
        f"({source.path}: {entry_key(result.location, source)}): "
        f"{result.assertion.source} -> {result.evaluated_target} "
        f"expected {result.assertion.expect.value}, "
        f"got {result.actual.value} ({importer} -> {imported}) "
        f"from {cause}: {result.responsible.detail}"
    )


def assertion_record(
    result: AssertionResult, source: PolicySource
) -> dict[str, object]:
    """Return a JSON-safe mapping for a passing or failing assertion.

    Parameters
    ----------
    result : AssertionResult
        The result to serialize.
    source : PolicySource
        Where the policy was written.

    Returns
    -------
    dict[str, object]
        The record published in the ``assertions`` section.
    """
    return {
        "rule_id": ASSERTION_RULE_ID,
        "assertion": result.assertion.name,
        "config_path": source.path,
        "location": entry_key(result.location, source),
        "source": result.assertion.source,
        "target": result.assertion.target,
        "evaluated_target": result.evaluated_target,
        "expected": result.assertion.expect.value,
        "actual": result.actual.value,
        "passed": not result.is_failure,
        "source_group": result.source_group
        and _group_record(result.source_group, source),
        "target_group": result.target_group
        and _group_record(result.target_group, source),
        "responsible": {
            "location": entry_key(result.responsible.location, source),
            "detail": result.responsible.detail,
        },
    }


def _group_record(match: GroupMatch, source: PolicySource) -> dict[str, str]:
    """Return the JSON form of a matched group."""
    return {
        "name": match.name,
        "prefix": match.prefix,
        "location": entry_key(match.location, source),
    }
