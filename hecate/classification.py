"""Recording of edge decisions as diagnostics.

Traversal lives in ``checker`` and the policy precedence in ``decisions``.
This module turns each decision about a real import into the one diagnostic
that reports it, so a hypothetical edge can use the same precedence without
adding anything to a report.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .decisions import Decision, decide_edge
from .diagnostics import (
    ArchitectureViolation,
    ArchitectureWarning,
    CoverageDiagnostic,
    IgnoredImportDiagnostic,
    UnclassifiedModuleDiagnostic,
)
from .policy import (
    ArchitecturePolicy,
    EdgeState,
    IgnoredImport,
    ModuleGroup,
    coverage_severity,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from .imports import ImportStatement
    from .origins import OriginIndex


@dc.dataclass(frozen=True, slots=True)
class Edge:
    """One import edge under evaluation, independent of its statement form.

    Wildcard expansion produces edges that no single statement spells out, so
    classification works from the resolved importer, target, and source site
    rather than from the statement that led here.
    """

    importer: str
    imported: str
    source_path: Path
    line: int

    @classmethod
    def from_statement(cls, statement: ImportStatement, *, imported: str) -> Edge:
        """Return the edge one statement contributes for ``imported``."""
        return cls(
            importer=statement.importer,
            imported=imported,
            source_path=statement.source_path,
            line=statement.line,
        )


@dc.dataclass
class CheckContext:
    """Mutable accumulator passed through the checking traversal."""

    policy: ArchitecturePolicy
    origins: OriginIndex
    violations: dict[tuple[str, str, str, int], ArchitectureViolation] = dc.field(
        default_factory=dict
    )
    warnings: dict[tuple[str, str, str, int], ArchitectureWarning] = dc.field(
        default_factory=dict
    )
    ignored: dict[tuple[str, str], IgnoredImportDiagnostic] = dc.field(
        default_factory=dict
    )
    coverage: dict[tuple[str, str, str, str, int], CoverageDiagnostic] = dc.field(
        default_factory=dict
    )
    unclassified: dict[str, UnclassifiedModuleDiagnostic] = dc.field(
        default_factory=dict
    )


def classify_origin(edge: Edge, *, ctx: CheckContext) -> None:
    """Record the policy's decision about one origin of an import edge.

    :func:`hecate.decisions.decide_edge` fixes the precedence. Each decision
    reaches exactly one collection here. An out-of-scope or permitted edge
    reaches none.
    """
    decision = decide_edge(
        edge.importer, edge.imported, policy=ctx.policy, origins=ctx.origins
    )
    match decision:
        case Decision(state=None | EdgeState.PERMITTED):
            return
        case Decision(exception=IgnoredImport(reason=reason)):
            ctx.ignored[edge.importer, edge.imported] = IgnoredImportDiagnostic(
                importer=edge.importer, imported=edge.imported, reason=reason
            )
        case Decision(
            state=EdgeState.WARNED,
            importer_group=ModuleGroup() as importer_group,
            imported_group=ModuleGroup() as imported_group,
        ):
            _record_warning(
                edge,
                importer_group=importer_group,
                imported_group=imported_group,
                ctx=ctx,
            )
        case Decision(
            state=EdgeState.FORBIDDEN,
            importer_group=ModuleGroup() as importer_group,
            imported_group=ModuleGroup() as imported_group,
        ):
            _record_violation(
                edge,
                importer_group=importer_group,
                imported_group=imported_group,
                ctx=ctx,
            )
        case Decision(state=EdgeState() as state):
            _record_coverage(
                edge,
                state=state,
                groups=(decision.importer_group, decision.imported_group),
                ctx=ctx,
            )


def _record_violation(
    edge: Edge,
    *,
    importer_group: ModuleGroup,
    imported_group: ModuleGroup,
    ctx: CheckContext,
) -> None:
    """Record an edge the policy forbids."""
    violation = ArchitectureViolation(
        rule_id=ctx.policy.default_rule_id,
        importer=edge.importer,
        imported=edge.imported,
        importer_group=importer_group.name,
        imported_group=imported_group.name,
        source_path=edge.source_path,
        line=edge.line,
    )
    ctx.violations[violation.identity()] = violation


def _record_warning(
    edge: Edge,
    *,
    importer_group: ModuleGroup,
    imported_group: ModuleGroup,
    ctx: CheckContext,
) -> None:
    """Record a tolerated edge the policy wants kept visible."""
    warning = ArchitectureWarning(
        rule_id=ctx.policy.default_rule_id,
        importer=edge.importer,
        imported=edge.imported,
        importer_group=importer_group.name,
        imported_group=imported_group.name,
        source_path=edge.source_path,
        line=edge.line,
    )
    ctx.warnings[warning.identity()] = warning


def _record_coverage(
    edge: Edge,
    *,
    state: EdgeState,
    groups: tuple[ModuleGroup | None, ModuleGroup | None],
    ctx: CheckContext,
) -> None:
    """Record an unclassified or unresolved edge at policy-determined severity."""
    importer_group, imported_group = groups
    diagnostic = CoverageDiagnostic(
        state=state,
        severity=coverage_severity(state, ctx.policy),
        rule_id=ctx.policy.default_rule_id,
        importer=edge.importer,
        imported=edge.imported,
        source_path=edge.source_path,
        line=edge.line,
        importer_group=importer_group.name if importer_group else None,
        imported_group=imported_group.name if imported_group else None,
    )
    ctx.coverage[diagnostic.identity()] = diagnostic
