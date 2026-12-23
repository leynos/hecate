# Architectural decision record (ADR) 0006: literal `importlib` imports

## Status

Accepted on 2026-12-21. Hecate can classify supported literal calls to
`importlib.import_module` when the check is enabled.

## Date

2026-12-21.

## Context and problem statement

ADR 0001 chose Python's standard-library `ast` module and left dynamic imports
outside the graph. During the Ishiban architecture audit, a function-local
`importlib.import_module("sample.adapter")` call produced no edge even though
the literal target was available in source. A directly written import of the
same target was classified as forbidden.

The check must expose that dependency to the existing policy engine while
remaining static. It must not execute project code, guess computed targets, or
claim that the call binds names in the caller's namespace.

## Decision drivers

- Keep import analysis based on parsed source.
- Recognize only calls with a statically known loader and literal target.
- Preserve existing configuration behaviour unless a project opts in.
- Classify recognized targets through the existing edge policy and diagnostics.

## Decision outcome / proposed direction

Add `check_literal_imports` to `[tool.hecate]`, disabled by default. A project
can enable it in TOML or override it for one invocation with
`--check-literal-imports` or `--no-check-literal-imports`.

When enabled, Hecate recognizes `importlib.import_module` reached through an
unambiguous unconditional import binding:

- `import importlib`, including an alias such as `import importlib as loader`;
- `from importlib import import_module`, including a local alias such as
  `from importlib import import_module as load`.

The module-name argument must be a non-empty absolute dotted string literal.
Recognized calls become ordinary direct-import edges at the call's source
position and pass through the existing classification and diagnostic paths.
They do not create namespace bindings or exports in the importing module.

The scope is indexed before calls are resolved. A reassignment, conditional
loader import, or other uncertain binding prevents the name from establishing a
loader. A local `from importlib import import_module as load` remains
independent of a module-level `from plugins import *`, since that wildcard
cannot rebind the function-local name. An annotation on an imported name alone
does not replace its value. An annotation with a value assignment does replace
it and prevents a later call from being treated as the importlib loader.

The scanner excludes computed and relative names, `__import__`, function
annotations, type alias values, lambda bodies and comprehensions. It does not
attempt to infer runtime aliases or execute code. A write through a known
imported `importlib` module alias invalidates module and function aliases
throughout the scanned file, because the aliases refer to the same mutable
module object.

## Consequences

Projects that enable the option gain an edge for the supported calls, with the
same policy outcome as a direct import. The default remains compatible with
existing configurations. Calls whose target or loader binding is ambiguous stay
outside inference, so this check does not claim complete coverage of dynamic
imports.

## References

- [ADR 0001: stdlib `ast` import engine](adr-0001-stdlib-ast-import-engine.md)
- [Issue #217](https://github.com/leynos/hecate/issues/217)
