# hecate

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](
https://deepwiki.com/leynos/hecate)

`hecate` is a standalone Python architecture checker for df12 internal projects
that use hexagonal architecture. It scans Python package roots with the
standard library `ast` module, classifies imports into configured groups,
expands package-barrel re-exports, and reports deterministic diagnostics for
Continuous Integration (CI).

## Quick start

Hecate is published to PyPI as **`hecate-enforce`**, because the `hecate`
distribution name belongs to an unrelated third-party library. Install it into
the project environment:

```bash
pip install hecate-enforce
# or, with uv:
uv add hecate-enforce
```

The installed command is still `hecate`, and the import package is still
`hecate`. Then add a `[tool.hecate]` section to `pyproject.toml`:

```toml
[tool.hecate]
root_packages = ["beatcue"]
include_external_packages = true
default_rule_id = "HEC001"

[[tool.hecate.groups]]
name = "domain"
prefixes = ["beatcue.domain"]
allowed = ["domain"]

[[tool.hecate.groups]]
name = "application"
prefixes = ["beatcue.application"]
allowed = ["application", "domain"]
```

Run the checker from the repository root:

```bash
hecate check
python -m hecate check
```

Use an explicit TOML file when the policy is not in `pyproject.toml`:

```bash
hecate check --config architecture.toml
```

Emit machine-readable diagnostics for CI integrations:

```bash
hecate check --format json
```

## Exit codes

- `0`: no architecture violations and no error-severity diagnostics were found,
  including coverage and unclassified-module diagnostics. Warning-level edges
  reported by a group's `warn` list do not change this code.
- `1`: architecture violations, a diagnostic at error severity, a failed policy
  assertion, an unmet production obligation, or warning-level edges under
  `--fail-on-warnings` were found.
- `2`: command-line input, configuration, or package-root validation failed.

See
[warning-level dependency directions](docs/users-guide.md#migrating-with-warning-level-directions)
for the `warn` policy and its migration use.

## Core concepts

Hecate models policy as ordered architecture groups. The first matching group
wins, so specific prefixes such as `beatcue.adapters.outbound` should appear
before broader prefixes such as `beatcue.adapters`; unreachable later prefixes
are rejected during configuration validation.

Each group declares the groups it may import. This supports common hexagonal
architecture shapes:

- domain modules may import only domain modules;
- application modules may import application and domain modules;
- inbound adapters may invoke application services and, where explicitly
  configured, composition roots;
- outbound adapters may implement application or domain ports and use
  infrastructure packages;
- composition roots may wire the system together through explicit exceptions.

Hecate expands `__init__.py` re-exports, including statically resolvable star
exports. A forbidden adapter import remains visible even when it is hidden
behind a package barrel.

Set `check_literal_imports = true` in `[tool.hecate]` to check calls such as
`importlib.import_module("sample.adapters.db")`. See the
[supported bindings and limits](docs/users-guide.md#literal-dynamic-imports).

Add `[[tool.hecate.assertions]]` tables to test the policy itself. An assertion
fails when a configuration edit permits a dependency that the project relies on
being forbidden, even if no module imports it yet. See
[policy assertions](docs/users-guide.md#policy-assertions).

Add `[[tool.hecate.obligations]]` tables to require that a production entry
point calls, awaits or enters a named operation. Hecate then reports wiring
that has gone missing even though its import and tests remain. See
[production obligations](docs/users-guide.md#production-obligations).

## Validation

The local validation gates are:

```bash
make check-fmt
make lint
make typecheck
make test
make crosshair
```

`make crosshair` runs bounded assert-based contracts over pure helper logic in
`hecate/policy.py` and `hecate/diagnostics.py`. It intentionally avoids
filesystem, `ast.parse`, TOML parsing, and CLI code.

## Documentation

- [Configuration schema](docs/configuration.md)
- [Users' guide](docs/users-guide.md)
- [Developers' guide](docs/developers-guide.md)
- [Hecate migration notes](docs/migration-hecate.md)
- [BeatCue migration notes](docs/migration-beatcue.md)
- [Episodic migration notes](docs/migration-episodic.md)
- [ADR 001: use stdlib `ast` for v1 import analysis](docs/adrs/adr-0001-stdlib-ast-import-engine.md)
- [ADR 0006: classify literal `importlib` imports](docs/adrs/adr-0006-literal-importlib-imports.md)
- [ADR 0007: test policy decisions with named assertions](docs/adrs/adr-0007-policy-assertions.md)
- [ADR 0008: require production wiring from named entry
  points](docs/adrs/adr-0008-production-obligations.md)
- [ADR 0005: four-tier Python commit-gate linting and Skylos contracts](docs/adrs/adr-0005-four-tier-python-linting.md)
- [ADR 003: adopt the nose duplication gate](docs/adrs/adr-0003-adopt-the-nose-duplication-gate.md)
- [ADR 004: attested, reconciled release pipeline](docs/adrs/adr-0004-attested-reconciled-release-pipeline.md)
