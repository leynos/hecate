# Architectural decision record (ADR) 0007: policy assertions

## Status

Accepted on 2026-12-22. Projects can declare the decisions they expect from
their policy and have Hecate test them without a matching source import.

## Date

2026-12-22.

## Context and problem statement

Hecate reports imports that break the policy. It says nothing about a policy
that has become too permissive. During the Ishiban architecture review, three
trial imports that the project considered wrong all passed because broad groups
permitted them. The mistake was in the configuration, so no scan of the
existing source could reveal it.

Module coverage shows that a module belongs to a group. Shadow detection shows
that a prefix can match. Neither establishes that a classified pair has the
intended permission.

## Decision drivers

- Detect a configuration-only change that grants or removes a permission.
- Reach the same decision as a later real import.
- Keep a stale expectation from passing.
- Leave projects without assertions unchanged.

## Decision outcome / proposed direction

Add optional `[[tool.hecate.assertions]]` tables with `name`, `source`,
`target` and `expect`. `hecate check` evaluates them on every run.

The per-edge precedence moves from `classify_origin` into `decide_edge`, a
function that returns a decision and records nothing. Real imports and
assertions both call it. The expansion of an import into origins moves out of
the checker for the same reason. A separate evaluator would have been simpler
to add but could have drifted from the check it was meant to test.

An assertion passes only when the actual outcome equals `expect`. Warnings,
exceptions and unchecked edges have their own outcomes, so none of them can
satisfy a prohibition by being something other than allowed. When an import
reaches several origins, each origin that is not allowed must have the expected
outcome.

Selectors are exact dotted names. Patterns would need rules for partial matches
and could hide a member that stopped matching. A source outside the scanned
modules, or an internal target that does not resolve, gives the outcome
`unmatched`, which no configuration can expect. External targets need no
installed package. They are `unchecked` unless the policy would also check the
real import.

A failed assertion is a check finding and exits with code `1`. An unmatched
selector is reported the same way, rather than as a configuration error, so
that JSON consumers receive the full record. Results use the fixed identifier
`HEC003`. That identifier is reserved only when a policy declares assertions,
because an existing project may already use it.

Diagnostics locate the responsible entry by its TOML key path, such as
`tool.hecate.groups[2].allowed[1]`. The standard library `tomllib` parser does
not report line numbers, and existing configuration errors already use key
paths.

## Consequences

A project can review the permissions it depends on and see which entry changed
one. Assertions cover only the pairs a project names. Listing permission
differences between revisions, expiry dates for exceptions and call-graph
analysis remain outside this decision.

## References

- [ADR 0001: stdlib `ast` import engine](adr-0001-stdlib-ast-import-engine.md)
- [Issue #222](https://github.com/leynos/hecate/issues/222)
