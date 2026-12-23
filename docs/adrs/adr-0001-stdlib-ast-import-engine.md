# Architectural decision record (ADR) 001: stdlib `ast` import engine

## Status

Accepted. Hecate v1 uses the Python standard library `ast` module as its import
analysis engine. Amended by
[ADR-0006 (2026-12-21)]( adr-0006-literal-importlib-imports.md).

## Date

2026-05-17.

## Context and problem statement

Hecate replaces bespoke architecture checkers from BeatCue and Episodic with a
reusable package. Both trials showed that Python parsing was not the hard reuse
problem. The hard parts were policy configuration, package-root handling,
package-barrel re-export semantics, deterministic diagnostics, documented
ignores, and reusable tests.

The checker must parse `import x` and `from x import y`, resolve relative
imports, expand statically visible `__init__.py` re-exports, and classify
imports against TOML policy. It does not execute imports or perform semantic
inference.

## Decision drivers

- Keep v1 small enough to audit and maintain internally.
- Avoid runtime import loading and dynamic execution.
- Keep policy semantics independent of the parsing engine.
- Support deterministic diagnostics suitable for CI snapshots.
- Leave room for Astroid or another engine behind an interface later.

## Options considered

| Option        | Strengths                                                                                   | Weaknesses                                                                           | Outcome                             |
| ------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ | ----------------------------------- |
| stdlib `ast`  | No parser dependency; stable syntax tree for import statements; enough for v1 requirements. | No semantic inference; cannot resolve dynamic imports.                               | Accepted for v1.                    |
| Astroid       | Offers inference and richer Python object modelling.                                        | Adds dependency and false-confidence risk before projects prove inference is needed. | Deferred.                           |
| Semgrep       | Strong local syntax-rule engine and useful for non-graph checks.                            | Not the core import graph engine; policy and re-export handling remain custom work.  | Out of scope for v1 graph checking. |
| Import Linter | Mature architecture-linting concepts such as forbidden and layered contracts.               | Hecate needs df12-specific TOML shape, re-export semantics, and migration path.      | Borrow concepts, not dependency.    |

_Table 1: Import analysis options considered for Hecate v1._

## Decision outcome / proposed direction

Use stdlib `ast` for Hecate v1. Keep parsing in `hecate/imports.py`, module
namespace and wildcard-export modelling in `hecate/namespaces.py` with the
`__all__` sequence evaluator in `hecate/all_sequence.py`, symbol-origin
provenance in `hecate/origins.py`, policy in `hecate/policy.py`, and rendering
in `hecate/output.py`. This keeps parser, namespace model, provenance, policy,
and output layers separate enough for another engine to be introduced later
without changing the TOML policy schema.

The separation is deliberate, because Python's binding rules and its wildcard
rules are different rules. A module **binds** a name if it defines or imports
that name, and `from module import name` reaches every binding regardless of
`__all__`. A module **exports to wildcards** the names `__all__` selects, or
the public bindings when `__all__` is absent. Conflating the two produces false
negatives: filtering bindings through `__all__` lets an explicitly imported
re-export lose its origin and evade a boundary rule.

A name may hold more than one binding, and which one is live depends on how it
was written. A binding executed unconditionally runs on every import, so it
supersedes every earlier candidate for its name; a binding written inside a
control-flow block, or a `for` target that may never iterate, only adds a
candidate. The namespace model therefore records bindings as a multi-map keyed
by name rather than a single winner, and provenance reports every origin a name
may hold. Keeping only the syntactically last binding would let a forbidden
origin go unreported whenever the allowed branch happened to be written second.

`__all__` may also select a name the module never binds, which raises
`AttributeError` when a wildcard import runs. Hecate keeps such a selection in
the export set so normal resolution classifies it unresolved, rather than
dropping the name and letting the import look clean.

Policy evaluation consumes a complete analysed edge model rather than treating
a missing edge as an allowed one. Every edge receives exactly one outcome from
the set {permitted, forbidden, exempted, unclassified, unresolved}, so a green
result means the relevant edges were understood and evaluated. An earlier
design returned early when either endpoint matched no configured group, which
let a new package subtree or a policy typo produce a green result unchecked.

For screen readers: The following sequence diagram shows one import statement
travelling from collection through resolution to a single policy outcome. The
checker asks the origin index to resolve the written target, which consults the
namespace model for bindings and wildcard exports. An explicit import then goes
straight to policy classification, while a wildcard import first asks for its
exported origins and classifies each one in turn. Policy returns one of
permitted, forbidden, exempted, unclassified, or unresolved for every edge.

```mermaid
sequenceDiagram
    participant Source as Import source
    participant Checker
    participant Namespaces
    participant Origins
    participant Policy

    Source->>Checker: collect_import_statements()
    Checker->>Origins: resolve(target)
    Origins->>Namespaces: lookup bindings and wildcard exports
    Namespaces-->>Origins: namespace model
    Origins-->>Checker: origins_for(target)
    alt explicit import
        Checker->>Policy: classify origin edge
    else wildcard import
        Checker->>Origins: wildcard_exports(target)
        Origins-->>Checker: exported origins
        loop each exported origin
            Checker->>Policy: classify origin edge
        end
    end
    Policy-->>Checker: permitted, forbidden, exempted, unclassified, or unresolved
```

_Figure 1: Import edge evaluation from statement collection to policy outcome._

## Goals and non-goals

- Goals:
  - Parse direct and `from` imports using stdlib `ast`.
  - Resolve relative imports against the importing module.
  - Model module bindings and wildcard export selection separately.
  - Expand explicit and statically resolvable star re-exports.
  - Classify every import edge into exactly one outcome state.
  - Emit stable text and JSON diagnostics.
  - Keep project policy in TOML rather than Python code.
- Non-goals:
  - Execute imports through `importlib`.
  - Infer dynamic imports or runtime aliasing.
  - Add Semgrep or Astroid as v1 dependencies.
  - Rewrite imports automatically.
  - Support non-Python languages.

## Known risks and limitations

- Dynamic imports are invisible to v1.
- Non-literal `__all__` falls back to the default public-name rule instead of
  evaluating code. Explicit imports are unaffected, because `__all__` does not
  govern them. The evaluator reads plain and augmented assignments of literal
  string sequences, and treats any other operation on `__all__` — a method call
  such as `__all__.extend(...)`, a subscript store such as `__all__[0] = ...`,
  a deletion, or an unpacking target — as making the selection unknowable,
  because a stale literal would hide names the mutation added.
- Star exports are expanded only when the exporting module can be resolved
  statically from source. A wildcard whose export set cannot be resolved is
  reported as unresolved rather than approximated away.
- External packages are classified by configured prefixes, not by installed
  distribution metadata. Without `include_external_packages`, external edges
  are out of scope by configuration rather than absent from the analysis.
- CrossHair validation is limited to bounded pure helpers and deliberately
  excludes filesystem, `ast.parse`, TOML parsing, and CLI code.

## Architectural rationale

Hexagonal architecture enforcement is a policy problem over import edges. The
stdlib parser provides those edges with low operational cost. Keeping the graph
engine simple makes the policy surface, diagnostics, ignores, and migration
fixtures the centre of the design, which matches the lessons from BeatCue and
Episodic.

The design borrows concepts from Import Linter forbidden contracts, layered
contracts, external-package handling, and ignore entries[^1], while keeping
Hecate's configuration focused on ordered groups and allowed dependencies.[^2]

## Amendments

### ADR 0006 (2026-12-21)

The original exclusion of dynamic imports now has one opt-in exception.
`check_literal_imports` defaults to `false` to preserve existing results.
`--check-literal-imports` and `--no-check-literal-imports` override the setting
for one run.

An absolute literal passed to `importlib.import_module` identifies a dependency
without executing project code. The scanner recognizes `import importlib`,
`import importlib as loader`, and `from importlib import import_module` with an
optional alias. The ordinary policy applies at the call site. The call creates
no export.

Computed and relative names, ambiguous or reassigned bindings and `__import__`
remain outside inference. The scanner skips function annotations, type alias
values, lambda bodies and comprehensions. See the
[users' guide](../users-guide.md#literal-dynamic-imports) for binding rules.

______________________________________________________________________

[^1]: Import Linter forbidden contracts:
    <https://import-linter.readthedocs.io/en/stable/contract_types/forbidden/>.
[^2]: Import Linter layers contracts:
    <https://import-linter.readthedocs.io/en/stable/contract_types/layers/>.
