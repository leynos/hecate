"""Translation of policy results into configuration keys, text, and JSON.

The evaluators name policy entries and know nothing about TOML or files. This
module supplies both, so a reader can find the entry a result refers to.
"""

from __future__ import annotations

import typing as typ

from .assertions import ASSERTION_RULE_ID
from .policy_entries import PolicyEntry, PolicyPart

if typ.TYPE_CHECKING:
    from .assertions import AssertionResult, GroupMatch

_KEYS = {
    PolicyPart.ASSERTIONS: "assertions",
    PolicyPart.EXCEPTIONS: "ignore_imports",
    PolicyPart.EXTERNAL_SCOPE: "include_external_packages",
    PolicyPart.GROUPS: "groups",
    PolicyPart.PACKAGES: "package",
}


def entry_key(entry: PolicyEntry) -> str:
    """Return the configuration key that declares a policy entry.

    Parameters
    ----------
    entry : PolicyEntry
        The entry an evaluator named.

    Returns
    -------
    str
        A dotted TOML key, such as ``tool.hecate.groups[2].prefixes[0]``.
    """
    index = "" if entry.index is None else f"[{entry.index}]"
    field = "" if entry.field is None else f".{entry.field}"
    position = "" if entry.position is None else f"[{entry.position}]"
    return f"tool.hecate.{_KEYS[entry.part]}{index}{field}{position}"


def render_assertion(result: AssertionResult, config_path: str) -> str:
    """Render a failed assertion as one deterministic line.

    Parameters
    ----------
    result : AssertionResult
        The failed result.
    config_path : str
        The configuration file that declares the assertion.

    Returns
    -------
    str
        The diagnostic, without a trailing newline.
    """
    source = result.source_group.name if result.source_group else "?"
    target = result.target_group.name if result.target_group else "?"
    return (
        f"{ASSERTION_RULE_ID}: assertion {result.assertion.name!r} failed "
        f"({config_path}: {entry_key(result.location)}): "
        f"{result.assertion.source} -> {result.evaluated_target} "
        f"expected {result.assertion.expect.value}, "
        f"got {result.actual.value} ({source} -> {target}) "
        f"from {entry_key(result.responsible.location)}: {result.responsible.detail}"
    )


def assertion_record(result: AssertionResult, config_path: str) -> dict[str, object]:
    """Return a JSON-safe mapping for a passing or failing assertion.

    Parameters
    ----------
    result : AssertionResult
        The result to serialize.
    config_path : str
        The configuration file that declares the assertion.

    Returns
    -------
    dict[str, object]
        The record published in the ``assertions`` section.
    """
    return {
        "rule_id": ASSERTION_RULE_ID,
        "assertion": result.assertion.name,
        "config_path": config_path,
        "location": entry_key(result.location),
        "source": result.assertion.source,
        "target": result.assertion.target,
        "evaluated_target": result.evaluated_target,
        "expected": result.assertion.expect.value,
        "actual": result.actual.value,
        "passed": not result.is_failure,
        "source_group": result.source_group and _group_record(result.source_group),
        "target_group": result.target_group and _group_record(result.target_group),
        "responsible": {
            "location": entry_key(result.responsible.location),
            "detail": result.responsible.detail,
        },
    }


def _group_record(match: GroupMatch) -> dict[str, str]:
    """Return the JSON form of a matched group."""
    return {
        "name": match.name,
        "prefix": match.prefix,
        "location": entry_key(match.location),
    }
