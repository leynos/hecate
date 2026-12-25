"""Architecture checking orchestration."""

from __future__ import annotations

import dataclasses as dc

from .assertions import AssertionResult, evaluate_assertions
from .call_index import build_call_index
from .classification import CheckContext, Edge, classify_origin
from .config import HecateConfig
from .diagnostics import (
    ArchitectureViolation,
    ArchitectureWarning,
    CoverageDiagnostic,
    IgnoredImportDiagnostic,
    UnclassifiedModuleDiagnostic,
)
from .expansion import expand_statement
from .imports import (
    DiscoveredModule,
    Discovery,
    collect_import_statements,
    discover_modules,
)
from .module_coverage import collect_unclassified_modules
from .namespaces import analyse_namespaces
from .obligations import ObligationResult
from .origins import OriginIndex, build_origin_index
from .policy import ArchitecturePolicy
from .policy_keys import PolicyKeys
from .wiring import evaluate_obligations


@dc.dataclass(frozen=True, slots=True)
class ArchitectureCheckResult:
    """Result from checking configured package roots.

    ``config_path`` is the file that declares the assertions and obligations,
    or an empty string when the configuration did not come from one.
    ``policy_keys`` names the TOML keys or command-line options that supplied
    the settings.
    """

    violations: tuple[ArchitectureViolation, ...]
    ignored: tuple[IgnoredImportDiagnostic, ...] = ()
    coverage: tuple[CoverageDiagnostic, ...] = ()
    unmatched_ignores: tuple[str, ...] = ()
    unclassified_modules: tuple[UnclassifiedModuleDiagnostic, ...] = ()
    warnings: tuple[ArchitectureWarning, ...] = ()
    assertions: tuple[AssertionResult, ...] = ()
    config_path: str = ""
    policy_keys: PolicyKeys = dc.field(default_factory=PolicyKeys)
    obligations: tuple[ObligationResult, ...] = ()

    @property
    def ok(self) -> bool:
        """``True`` when no architecture violation was found.

        Coverage diagnostics only fail the check when they carry error
        severity, which happens for unclassified and unresolved internal edges
        under strict mode. Unclassified-module diagnostics fail it the same
        way, so a warning-only run stays green, and warning-level edges never
        fail here: they are tolerated by policy, and only
        ``--fail-on-warnings`` acts on them. A policy assertion whose decision
        differs from its expectation always fails, and so does a production
        obligation without the evidence it requires.
        """
        failures = (
            self.coverage,
            self.unclassified_modules,
            self.assertions,
            self.obligations,
        )
        return not self.violations and not any(
            diagnostic.is_failure
            for diagnostics in failures
            for diagnostic in diagnostics
        )

    @property
    def coverage_failures(self) -> tuple[CoverageDiagnostic, ...]:
        """The coverage diagnostics that fail the check."""
        return tuple(
            diagnostic for diagnostic in self.coverage if diagnostic.is_failure
        )


def check_architecture(config: HecateConfig) -> ArchitectureCheckResult:
    """Check every package root declared in ``config``.

    Parameters
    ----------
    config : HecateConfig
        The policy, and the packages to scan.

    Returns
    -------
    ArchitectureCheckResult
        Every diagnostic, and the result of each assertion and obligation.

    Raises
    ------
    SourceError
        If a module cannot be read or parsed.
    """
    discoveries = tuple(
        discover_modules(package_root.root, package_root.name)
        for package_root in config.packages
    )
    namespaces = analyse_namespaces(discoveries)
    ctx = CheckContext(
        policy=config.policy,
        origins=build_origin_index(config.packages, namespaces),
    )
    for discovery in discoveries:
        _collect_package_edges(discovery.modules, ctx)
        collect_unclassified_modules(
            discovery.modules, policy=config.policy, report=ctx.unclassified
        )
    unmatched_ignores = _find_unmatched_ignores(config.policy, ctx.ignored)
    return ArchitectureCheckResult(
        violations=tuple(
            sorted(ctx.violations.values(), key=lambda item: item.identity())
        ),
        ignored=tuple(sorted(ctx.ignored.values(), key=lambda item: item.render())),
        coverage=tuple(sorted(ctx.coverage.values(), key=lambda item: item.identity())),
        unmatched_ignores=unmatched_ignores,
        unclassified_modules=tuple(
            sorted(ctx.unclassified.values(), key=lambda item: item.identity())
        ),
        warnings=tuple(sorted(ctx.warnings.values(), key=lambda item: item.identity())),
        assertions=evaluate_assertions(
            config.assertions, policy=config.policy, origins=ctx.origins
        ),
        obligations=_check_obligations(config, discoveries, ctx.origins),
        config_path=str(config.source_path or ""),
        policy_keys=config.policy_keys,
    )


def _check_obligations(
    config: HecateConfig, discoveries: tuple[Discovery, ...], origins: OriginIndex
) -> tuple[ObligationResult, ...]:
    """Index every definition and evaluate the obligations, if there are any.

    The index parses each module again, because the import stages keep no
    syntax trees. A project without obligations does not pay for that.

    Raises
    ------
    SourceError
        If a module can no longer be read or parsed.
    """
    if not config.obligations:
        return ()
    index = build_call_index(discoveries)
    return evaluate_obligations(config.obligations, index, origins)


def _collect_package_edges(
    discovered: tuple[DiscoveredModule, ...], ctx: CheckContext
) -> None:
    """Evaluate every import edge in one package root against policy."""
    for source in discovered:
        statements = collect_import_statements(
            source.source_path,
            module=source.module,
            check_literal_imports=ctx.policy.check_literal_imports,
        )
        for statement in statements:
            for origin in expand_statement(statement, origins=ctx.origins):
                classify_origin(
                    Edge.from_statement(statement, imported=origin), ctx=ctx
                )


def _find_unmatched_ignores(
    policy: ArchitecturePolicy,
    ignored: dict[tuple[str, str], IgnoredImportDiagnostic],
) -> tuple[str, ...]:
    """Return sorted ``importer -> imported`` labels for unselected ignores."""
    matched = set(ignored)
    unmatched = [
        f"{ignored_import.importer} -> {ignored_import.imported}"
        for ignored_import in policy.ignores
        if not any(
            policy.ignored_import_for(importer, imported) == ignored_import
            for importer, imported in matched
        )
    ]
    return tuple(sorted(unmatched))
