"""References to the parts of a policy, independent of how it is written.

An evaluator needs to say which entry decided an outcome. It names the entry
here, and :mod:`hecate.policy_report` turns that into a configuration key.
"""

from __future__ import annotations

import dataclasses as dc
import enum


class PolicyPart(enum.Enum):
    """A part of the policy that can decide an outcome.

    Attributes
    ----------
    ASSERTIONS
        The named expectations about the policy.
    EXCEPTIONS
        The documented exemptions from the policy.
    EXTERNAL_SCOPE
        The choice to check external packages.
    GROUPS
        The module groups and their grants.
    OBLIGATIONS
        The paths that production entry points must have.
    PACKAGES
        The scanned packages.
    """

    ASSERTIONS = enum.auto()
    EXCEPTIONS = enum.auto()
    EXTERNAL_SCOPE = enum.auto()
    GROUPS = enum.auto()
    OBLIGATIONS = enum.auto()
    PACKAGES = enum.auto()


@dc.dataclass(frozen=True, slots=True)
class PolicyEntry:
    """One entry of the policy, or a value inside it.

    Attributes
    ----------
    part : PolicyPart
        The part of the policy that holds the entry.
    index : int | None
        The entry's declared position, or ``None`` for the part as a whole.
    field : str | None
        The attribute within the entry, or ``None`` for the entry as a whole.
    position : int | None
        The value's position within ``field``, when the field holds several.
    """

    part: PolicyPart
    index: int | None = None
    field: str | None = None
    position: int | None = None
