"""Translation of obligation results into text and JSON.

The evaluator returns references to policy entries and to steps in the source.
This module gives them their published forms, and shares the configuration keys
with :mod:`hecate.policy_report`.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .obligations import OBLIGATION_RULE_ID
from .policy_report import entry_key

if typ.TYPE_CHECKING:
    from .obligations import ObligationResult, Step
    from .policy_report import PolicySource


def render_obligation(result: ObligationResult, source: PolicySource) -> str:
    """Render an obligation result as one deterministic line.

    Parameters
    ----------
    result : ObligationResult
        The result to render, whatever its outcome.
    source : PolicySource
        Where the policy was written.

    Returns
    -------
    str
        The diagnostic, without a trailing newline.
    """
    obligation, finding = result.obligation, result.finding
    severity = "" if result.is_failure or result.is_evidenced else " (warning)"
    mode = f" in mode {result.mode!r}" if result.mode is not None else ""
    head = (
        f"{OBLIGATION_RULE_ID}{severity}: obligation {obligation.name!r} "
        f"{finding.outcome.value}{mode} "
        f"({source.path}: {entry_key(result.location, source)}): "
        f"{obligation.root} must {obligation.action.value} {obligation.target}"
    )
    if result.is_evidenced:
        return f"{head}: {'; '.join(_render_step(step) for step in finding.path)}"
    cause = f": {_render_step(finding.cause)}" if finding.cause else ""
    return f"{head}: {finding.detail}{cause}"


def obligation_record(
    result: ObligationResult, source: PolicySource
) -> dict[str, object]:
    """Return a JSON-safe mapping for any outcome.

    Parameters
    ----------
    result : ObligationResult
        The result to serialize.
    source : PolicySource
        Where the policy was written.

    Returns
    -------
    dict[str, object]
        The record published in the ``obligations`` section.
    """
    obligation, finding = result.obligation, result.finding
    return {
        "rule_id": OBLIGATION_RULE_ID,
        "obligation": obligation.name,
        "mode": result.mode,
        "config_path": source.path,
        "location": entry_key(result.location, source),
        "root": obligation.root,
        "target": obligation.target,
        "action": obligation.action.value,
        "outcome": finding.outcome.value,
        "passed": not result.is_failure,
        "detail": finding.detail or None,
        "path": [dc.asdict(step) for step in finding.path],
        "cause": dc.asdict(finding.cause) if finding.cause else None,
    }


def _render_step(step: Step) -> str:
    """Render a step with its position and the conditions around it."""
    conditions = " and ".join(
        f"{branch.expression} is {str(branch.value).lower()} (line {branch.line})"
        for branch in step.branches
    )
    position = f"({step.source_path}:{step.line})"
    when = f" when {conditions}" if conditions else ""
    return f"{step.caller} {step.use} {step.callee} {position}{when}"
