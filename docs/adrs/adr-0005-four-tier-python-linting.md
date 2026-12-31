# Architectural decision record (ADR) 0005: four-tier Python commit-gate linting

Renumbered from 0002 on 2026-11-23 (duplicate number).

## Status

Accepted. The Python commit gate combines format verification, Ruff,
PyPy-backed Pylint and Skylos dead-code detection.

Amended by ADR-0009 (2026-12-31): see [Amendments](#amendments).

## Date

2026-08-24, last updated 2026-12-31.

## Context and problem statement

Hecate needs fast, broad lint feedback, a complementary static-analysis pass
and production dead-code detection. The latter must block commits and pull
requests without allowing test-only references to make production symbols look
live. It must also handle the project's supported Python syntax consistently.

## Decision outcome / proposed direction

Treat the complete Python commit gate as four ordered tiers:

1. `make check-fmt` verifies the Python formatting contract.
2. Ruff provides fast, broad Python lint rules through `make lint`.
3. PyPy-backed Pylint provides the established complementary analysis through
   `make lint`.
4. Skylos performs strict production dead-code detection through `make lint`.

Skylos scans `hecate`, excludes `tests`, enables strict gate mode and disables
uploads and provenance collection. It runs under Python 3.14 because Skylos
parses source using its own runtime AST; keeping that runtime current prevents
phantom dead-code findings from newer syntax.

Investigate every finding and remove genuine dead code. When a verified runtime
caller is not statically visible, record a precise typed entry point with its
fully qualified symbol, kind and caller-specific reason. Use the documented
allow list only when an entry-point rule cannot model the boundary. The
`skylos-allow` helper requires non-whitespace `SYMBOL` and `REASON` values and
dispatches the `whitelist` subcommand before its arguments.

## Consequences

The local and continuous-integration lint gates share the same blocking Skylos
command. Makeutil parses the Makefile contract in the full test suite, so local
contributors and each coverage workflow install the pinned Makeutil revision
with its pinned nightly toolchain and Polonius flag. This adds a small
bootstrap requirement, but it makes command ordering, tool versions and CI
provisioning regressions observable before review.

## Addendum: 2026-08-27 allow-list boundary hardening

The original decision remains in force.

## Addendum: 2026-11-06 preview-rule selection and suppression policy

The original decision stands. Issue #140 adds two policy boundaries that were
previously implicit, and this addendum records them because a future reader of
the ADR would otherwise see only four tiers and no statement of what may be
selected or suppressed.

**Preview rules are adopted one code at a time.** `preview = true` stays on, but
`[tool.ruff.lint].explicit-preview-rules = true` makes Ruff ignore a preview
rule whose exact code is not named. A prefix selector such as `D` or `RUF`
would otherwise acquire whatever preview rules a later Ruff release adds to
that prefix, so a dependency bump could change what the gate enforces without a
line of this repository moving. That is what Dependabot #129 exposed[^1]:
0.15.13 resolved 673 rules, 0.16.9 resolved 682 from the same `pyproject.toml`,
and 0.17.3 resolved 683. The resolved set is now recorded in
`tests/ruff_policy_contract/enabled_rules.txt` and compared in both directions
by the contract suite, so an unreviewed addition fails as loudly as a check
that quietly stopped running.

**Suppressions are `ruff: ignore[CODE]  # reason`.** A suppression names the
codes it covers and states why it is safe. A bare `noqa` suppresses every
diagnostic on the line, and a suppression with no reason is indistinguishable
from one nobody thought about. Both are refused by
`tests/ruff_policy_contract/`, which reads the same files the gate lints rather
than trusting the convention. A comment naming a security code (`S404`, `S603`,
`S607`) in a form that outlives its line — `disable` or `file-ignore` — is
refused as well, because the review that justified it covered one call site and
the comment covers a region.

The contract modules sit in the test tree rather than in `hecate/` because they
describe the lint configuration, not the import checker. They are ordinary
tests, so `make test` runs them and a policy change that breaks a boundary is a
failing test rather than a review comment.

## Addendum: 2026-11-13 central df12-skylos command

The Makefile's `SKYLOS` macro now runs the installed `df12-skylos` command from
df12-python-lints under Python 3.14; its `skylos` extra carries the one Skylos
pin, and the production roots and exclusions live in `[tool.df12_skylos]` and
`[tool.skylos]`. The command rejects missing and whitespace-only `SYMBOL` or
`REASON` with exit code 2 and serializes its read-modify-write update with the
ignored repository-local `.pyproject.toml.df12.lock` file. Its behaviour is
tested in df12-python-lints and CI runs the shared-actions `df12-skylos`
action, so this repository keeps only its configuration and exceptions.

______________________________________________________________________

[^1]: Dependabot pull request #129, closed:
    <https://github.com/leynos/hecate/pull/129>.

## Amendments

### 2026-12-31: CI route

Amended by [ADR-0009](adr-0009-run-the-gates-in-ci-through-make-lint.md).

CI no longer calls the shared-actions `df12-skylos` action. The job already runs
`make lint`, which runs the gate, so the separate step only repeated it. This
replaces the CI route named earlier in this record; the rest stands.
