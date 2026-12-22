"""TOML configuration loading and validation."""

from __future__ import annotations

import dataclasses as dc
import tomllib
import typing as typ
from pathlib import Path

from .config_assertions import parse_assertions
from .config_helpers import (
    _UNCLASSIFIED_MODULES_CHOICE,
    ConfigError,
    _Loc,
    _read_bool,
    _read_choice,
    _read_mapping,
    _read_optional_string_tuple,
    _read_severity,
    _read_string,
    _read_string_tuple,
    _read_table_list,
)
from .config_obligations import parse_obligations
from .config_validation import (
    _check_duplicate_group_names,
    _validate_group_prefix_order,
    _validate_group_references,
    _validate_ignore_reason,
    _validate_target_overlap,
)
from .diagnostics import UNCLASSIFIED_MODULE_RULE_ID
from .policy import (
    ArchitecturePolicy,
    IgnoredImport,
    ModuleGroup,
    Severity,
    UnclassifiedModules,
)
from .policy_keys import PolicyKeys, external_scope_key

if typ.TYPE_CHECKING:
    from .assertions import PolicyAssertion
    from .obligations import Obligation


@dc.dataclass(frozen=True, slots=True)
class PackageRoot:
    """One Python package root scanned by Hecate."""

    name: str
    root: Path


@dc.dataclass(frozen=True, slots=True)
class HecateConfig:
    """Complete checker configuration.

    ``policy_keys`` names the TOML keys or command-line options that supplied
    the settings, so that a report can point at whatever the user wrote.
    """

    packages: tuple[PackageRoot, ...]
    policy: ArchitecturePolicy
    source_path: Path | None = None
    show_ignored: bool = False
    show_coverage: bool = False
    fail_on_unmatched_ignore: bool = False
    assertions: tuple[PolicyAssertion, ...] = ()
    obligations: tuple[Obligation, ...] = ()
    policy_keys: PolicyKeys = dc.field(default_factory=PolicyKeys)


@dc.dataclass(frozen=True)
class ConfigOverrides:
    """CLI-level overrides applied on top of the TOML configuration."""

    package: str | None = None
    root: Path | None = None
    include_external_packages: bool | None = None
    strict: bool | None = None
    show_ignored: bool = False
    show_coverage: bool = False
    fail_on_unmatched_ignore: bool = False
    check_literal_imports: bool | None = None


def load_policy(path: Path | None = None) -> ArchitecturePolicy:
    """Load the architecture policy from TOML configuration.

    This is a convenience wrapper around ``load_config`` for callers that only
    need the validated policy object.

    Parameters
    ----------
    path : Path | None
        Explicit TOML configuration file. When omitted, Hecate discovers the
        nearest ``pyproject.toml``.

    Returns
    -------
    ArchitecturePolicy
        Validated architecture policy from the configuration.

    Raises
    ------
    ConfigError
        The configuration file is missing, malformed, or invalid.
    tomllib.TOMLDecodeError
        Wrapped in ``ConfigError`` when TOML decoding fails.
    """
    return load_config(path).policy


def load_config(
    path: Path | None = None,
    overrides: ConfigOverrides | None = None,
) -> HecateConfig:
    """Load, validate, and apply CLI overrides to Hecate configuration."""
    ov = overrides or ConfigOverrides()
    config_path = discover_config(path)
    data = _read_tool_config(config_path)
    packages, packages_key = _parse_packages(
        data, config_path, package=ov.package, root=ov.root
    )
    groups = _parse_groups(data, config_path)
    ignores = _parse_ignores(data, config_path)

    def switch(key: str, *, override: bool | None) -> bool:
        """Validate a boolean before applying any command-line override."""
        configured = _read_bool(data, key, default=False, path=config_path)
        return configured if override is None else override

    unclassified_modules = typ.cast(
        "UnclassifiedModules",
        _read_choice(data, _UNCLASSIFIED_MODULES_CHOICE, _Loc(path=config_path)),
    )
    policy = ArchitecturePolicy(
        groups=groups,
        ignores=ignores,
        default_rule_id=_read_string(
            data, "default_rule_id", _Loc(path=config_path), default="HEC001"
        ),
        include_external_packages=switch(
            "include_external_packages", override=ov.include_external_packages
        ),
        check_literal_imports=switch(
            "check_literal_imports", override=ov.check_literal_imports
        ),
        strict=switch("strict", override=ov.strict),
        unclassified_modules=unclassified_modules,
        unresolved_internal_severity=_read_severity(
            data,
            "unresolved_internal_severity",
            default=Severity.ERROR,
            path=config_path,
        ),
    )
    _validate_policy(policy, config_path)
    _validate_package_roots(packages, config_path)
    return HecateConfig(
        packages=packages,
        policy=policy,
        source_path=config_path,
        show_ignored=ov.show_ignored,
        show_coverage=ov.show_coverage,
        fail_on_unmatched_ignore=ov.fail_on_unmatched_ignore,
        assertions=parse_assertions(
            data, config_path, default_rule_id=policy.default_rule_id
        ),
        obligations=parse_obligations(
            data, config_path, default_rule_id=policy.default_rule_id
        ),
        policy_keys=PolicyKeys(
            packages_key,
            external_scope_key(
                is_configured="include_external_packages" in data,
                override=ov.include_external_packages,
            ),
        ),
    )


def discover_config(path: Path | None = None) -> Path:
    """Find the explicit config path or nearest ``pyproject.toml``.

    Parameters
    ----------
    path : Path | None
        Explicit TOML configuration file. When provided, it is returned without
        filesystem discovery.

    Returns
    -------
    Path
        Explicit path or discovered ``pyproject.toml`` path.

    Raises
    ------
    ConfigError
        No ``pyproject.toml`` can be found from the current working directory.
    """
    if path is not None:
        return path
    current = Path.cwd()
    for candidate_root in (current, *current.parents):
        candidate = candidate_root / "pyproject.toml"
        if candidate.is_file() and _has_hecate_tool_table(candidate):
            return candidate
    msg = "No pyproject.toml with [tool.hecate] configuration found"
    raise ConfigError(msg)


def _has_hecate_tool_table(candidate: Path) -> bool:
    """Return whether the TOML file at ``candidate`` has a ``tool.hecate`` table."""
    try:
        data = tomllib.loads(candidate.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        msg = f"{candidate}: invalid TOML: {error}"
        raise ConfigError(msg) from error
    tool = data.get("tool")
    if not isinstance(tool, dict):
        return False
    return isinstance(tool.get("hecate"), dict)


def _read_tool_config(path: Path) -> dict[str, object]:
    """Return the ``tool.hecate`` table from the TOML file at ``path``."""
    if not path.is_file():
        msg = f"{path}: configuration file does not exist"
        raise ConfigError(msg)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        msg = f"{path}: invalid TOML: {error}"
        raise ConfigError(msg) from error
    tool = _read_mapping(data, "tool", path=path)
    return _read_mapping(tool, "hecate", path=path)


def _parse_package_from_cli_args(
    package: str | None, root: Path | None, path: Path
) -> tuple[PackageRoot, ...] | None:
    """Return a single-item tuple when CLI overrides are supplied, or None."""
    if package is None and root is None:
        return None
    if package is None or root is None:
        msg = f"{path}: --package and --root must be provided together"
        raise ConfigError(msg)
    return (PackageRoot(name=package, root=root),)


def _parse_root_packages(
    data: dict[str, object],
    path: Path,
) -> tuple[PackageRoot, ...]:
    """Build package roots from the ``root_packages`` string list."""
    package_names = _read_string_tuple(data, "root_packages", _Loc(path=path))
    return tuple(
        PackageRoot(name=name, root=_resolve_config_path(path, Path(name)))
        for name in package_names
    )


def _parse_package_table_item(
    item: dict[str, object], index: int, path: Path
) -> PackageRoot:
    """Parse and validate one entry from the ``package`` table list."""
    loc = _Loc(path=path, context=f"package[{index}]")
    name = _read_string(item, "name", loc)
    package_root_str = _read_string(item, "root", loc)
    return PackageRoot(
        name=name, root=_resolve_config_path(path, Path(package_root_str))
    )


def _parse_packages(
    data: dict[str, object],
    path: Path,
    *,
    package: str | None,
    root: Path | None,
) -> tuple[tuple[PackageRoot, ...], str]:
    """Return the package roots with the option or TOML key that declared them."""
    cli_package = _parse_package_from_cli_args(package, root, path)
    if cli_package is not None:
        return cli_package, "--package"
    configured = data.get("package")
    if configured is None:
        return _parse_root_packages(data, path), "tool.hecate.root_packages"
    key = "tool.hecate.package"
    tables = _read_table_list(configured, key=key, path=path)
    packages = tuple(
        _parse_package_table_item(item, index, path)
        for index, item in enumerate(tables)
    )
    return packages, key


def _parse_group_item(
    item: dict[str, object],
    index: int,
    path: Path,
) -> ModuleGroup:
    """Parse and validate one entry from the ``groups`` table list."""
    loc = _Loc(path=path, context=f"groups[{index}]")
    return ModuleGroup(
        name=_read_string(item, "name", loc),
        prefixes=_read_string_tuple(item, "prefixes", loc),
        allowed=_read_string_tuple(item, "allowed", loc),
        warn=_read_optional_string_tuple(item, "warn", loc),
    )


def _parse_groups(data: dict[str, object], path: Path) -> tuple[ModuleGroup, ...]:
    """Parse the required, non-empty ``groups`` table list.

    An empty ``groups`` is rejected here rather than by the shape reader: a
    configuration with no groups classifies no edge, so it would let every
    boundary rule pass by defining nothing to check. The requirement belongs
    to this key, not to the array shape in general, which is why it is stated
    once at its only call site.
    """
    groups = _read_table_list(data.get("groups"), key="tool.hecate.groups", path=path)
    if not groups:
        msg = f"{path}: tool.hecate.groups must be a non-empty list of tables"
        raise ConfigError(msg)
    return tuple(
        _parse_group_item(item, index, path) for index, item in enumerate(groups)
    )


def _parse_ignores(data: dict[str, object], path: Path) -> tuple[IgnoredImport, ...]:
    """Return the ``ignore_imports`` tables as validated ``IgnoredImport`` values."""
    ignores = _read_table_list(
        data.get("ignore_imports", []), key="tool.hecate.ignore_imports", path=path
    )
    parsed: list[IgnoredImport] = []
    for index, ignore_item in enumerate(ignores):
        loc = _Loc(path=path, context=f"ignore_imports[{index}]")
        parsed.append(
            IgnoredImport(
                importer=_read_string(ignore_item, "importer", loc),
                imported=_read_string(ignore_item, "imported", loc),
                reason=_read_string(ignore_item, "reason", loc),
            )
        )
    return tuple(parsed)


def _validate_policy(policy: ArchitecturePolicy, path: Path) -> None:
    """Raise ConfigError for the first rule the parsed policy breaks."""
    _validate_rule_id(policy.default_rule_id, path)
    group_names = [group.name for group in policy.groups]
    _check_duplicate_group_names(group_names, path)
    declared_names = set(group_names)
    for group in policy.groups:
        _validate_group_references(group, declared_names, path)
        _validate_target_overlap(group, path)
    _validate_group_prefix_order(policy, path)
    for ignored_import in policy.ignores:
        _validate_ignore_reason(ignored_import, path)


def _resolve_config_path(config_path: Path, configured_path: Path) -> Path:
    """Return a relative ``configured_path`` resolved against the config directory."""
    if configured_path.is_absolute():
        return configured_path
    return config_path.parent / configured_path


def _validate_rule_id(rule_id: str, path: Path) -> None:
    """Reserve HEC002 for module diagnostics.

    Edge diagnostics use the configured identifier, so reusing HEC002 would
    make the two kinds indistinguishable.
    """
    if rule_id != UNCLASSIFIED_MODULE_RULE_ID:
        return
    msg = (
        f"{path}: default_rule_id {UNCLASSIFIED_MODULE_RULE_ID!r} is reserved "
        "for unclassified-module diagnostics; choose another rule identifier"
    )
    raise ConfigError(msg)


def _validate_package_roots(packages: tuple[PackageRoot, ...], path: Path) -> None:
    """Raise ConfigError unless there is a root and every root is a directory."""
    if not packages:
        msg = f"{path}: at least one package root is required"
        raise ConfigError(msg)
    for package_root in packages:
        if not package_root.root.is_dir():
            msg = f"{path}: package root {package_root.root} is not a directory"
            raise ConfigError(msg)
