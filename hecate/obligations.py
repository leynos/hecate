"""Obligations on production entry points, and the evidence for them.

An import permission says that a module may use an operation. An obligation
says that a named entry point must have a path to it. This module holds what a
project declares and what a check reports. :mod:`hecate.wiring` decides.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

if typ.TYPE_CHECKING:
    from .policy_entries import PolicyEntry

#: Rule identifier for an obligation without the evidence it requires.
OBLIGATION_RULE_ID = "HEC004"

UnknownSeverity = typ.Literal["error", "warn"]
"""Whether an obligation that cannot be decided fails the check."""


class Action(enum.StrEnum):
    """How production must use the target.

    Attributes
    ----------
    CALL
        Call the target.
    AWAIT
        Await the call to the target.
    ENTER
        Enter the target as a context manager.
    """

    CALL = "call"
    AWAIT = "await"
    ENTER = "enter"


class ObligationOutcome(enum.StrEnum):
    """What the source shows about one obligation in one mode.

    Attributes
    ----------
    EVIDENCED
        The source settles a path to the target.
    MISSING
        No reachable use of the target exists.
    UNKNOWN
        A path may exist, but the source does not settle it.
    UNMATCHED
        The root, target, or an assumption names nothing in the source.
    """

    EVIDENCED = "evidenced"
    MISSING = "missing"
    UNKNOWN = "unknown"
    UNMATCHED = "unmatched"


@dc.dataclass(frozen=True, slots=True)
class Assumption:
    """The truth of one condition in one function.

    ``expression`` is stored without an outer negation, so ``x is not None``
    assumed true and ``x is None`` assumed false are the same assumption.

    Attributes
    ----------
    function : str
        The dotted name of the function that tests the condition.
    expression : str
        The condition, as Python source.
    value : bool
        The truth to assume.
    """

    function: str
    expression: str
    value: bool


@dc.dataclass(frozen=True, slots=True)
class Mode:
    """A named production configuration, stated as branch assumptions.

    Attributes
    ----------
    name : str
        The unique name that obligations and reports use.
    assumptions : tuple[Assumption, ...]
        The conditions the mode settles.
    """

    name: str
    assumptions: tuple[Assumption, ...]


@dc.dataclass(frozen=True, slots=True)
class Obligation:
    """One operation a production entry point must be able to reach.

    Attributes
    ----------
    name : str
        The unique name that reports use.
    root : str
        The dotted name of the entry-point function.
    target : str
        The dotted name of the required function or class.
    action : Action
        How the target must be used.
    modes : tuple[Mode, ...]
        The modes to check, or none to check without assumptions.
    unknown : UnknownSeverity
        Whether an undecided result fails the check.
    max_depth : int
        The longest path to search.
    """

    name: str
    root: str
    target: str
    action: Action
    modes: tuple[Mode, ...] = ()
    unknown: UnknownSeverity = "error"
    max_depth: int = 50


@dc.dataclass(frozen=True, slots=True)
class Branch:
    """A condition enclosing a step, and the value the step needs.

    Attributes
    ----------
    expression : str
        The condition, as Python source.
    value : bool
        The truth that lets the step run.
    line : int
        The line of the condition.
    """

    expression: str
    value: bool
    line: int


@dc.dataclass(frozen=True, slots=True)
class Step:
    """One use of a callable on the way from a root to a target.

    Attributes
    ----------
    caller : str
        The dotted name of the function that holds the step.
    callee : str
        The callable that the step uses.
    use : str
        The verb that describes the use.
    source_path : str
        The file that holds the step.
    line : int
        The line of the step.
    branches : tuple[Branch, ...]
        The conditions that enclose the step.
    """

    caller: str
    callee: str
    use: str
    source_path: str
    line: int
    branches: tuple[Branch, ...] = ()


@dc.dataclass(frozen=True, slots=True)
class Finding:
    """The outcome of a search, with the evidence that explains it.

    Attributes
    ----------
    outcome : ObligationOutcome
        What the source shows.
    detail : str
        Why the outcome is not evidence, when it is not.
    path : tuple[Step, ...]
        The steps found on the way to the target.
    cause : Step | None
        The unresolved call, excluded branch, or unentered construction.
    """

    outcome: ObligationOutcome
    detail: str = ""
    path: tuple[Step, ...] = ()
    cause: Step | None = None


@dc.dataclass(frozen=True, slots=True)
class ObligationResult:
    """The finding for one obligation in one mode.

    Attributes
    ----------
    obligation : Obligation
        The obligation under test.
    mode : str | None
        The mode's name, or ``None`` when the obligation names no mode.
    location : PolicyEntry
        Where the policy declares the obligation.
    finding : Finding
        What the search found.
    """

    obligation: Obligation
    mode: str | None
    location: PolicyEntry
    finding: Finding

    @property
    def is_failure(self) -> bool:
        """Whether this result fails the check.

        Returns
        -------
        bool
            ``True`` for every outcome but evidence and a tolerated unknown.
        """
        if self.finding.outcome is ObligationOutcome.UNKNOWN:
            return self.obligation.unknown == "error"
        return self.finding.outcome is not ObligationOutcome.EVIDENCED

    @property
    def is_evidenced(self) -> bool:
        """Whether the source shows a path.

        Returns
        -------
        bool
            ``True`` when the obligation is met.
        """
        return self.finding.outcome is ObligationOutcome.EVIDENCED
