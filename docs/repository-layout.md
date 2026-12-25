# Repository layout

This document describes the main paths in the repository and what each one is
responsible for. The [developers' guide](developers-guide.md) explains how the
parts work together.

## Top-level paths

| Path              | Purpose                                                               |
| ----------------- | --------------------------------------------------------------------- |
| `hecate/`         | The published package. Nothing outside it ships in the wheel.         |
| `tests/`          | Unit, property, behavioural, and workflow-contract tests.             |
| `docs/`           | Guides and configuration reference.                                   |
| `docs/adrs/`      | Accepted architectural decisions.                                     |
| `docs/execplans/` | Execution plans for larger changes.                                   |
| `scripts/`        | Maintenance and release helpers that the Makefile and workflows call. |
| `.github/`        | Workflows and local composite actions.                                |
| `.rules/`         | Python coding rules that `AGENTS.md` refers to.                       |

_Table 1: Main paths. The list omits root-level configuration files._

## Modules in the hecate package

The `hecate` package is flat: every module sits directly under `hecate/`, and
each owns one concern. The layering runs from modules with no internal
dependencies, through the analysis stages, to the orchestration and rendering
modules at the top.

| Module                  | Responsibility                                                                    | Imports internally                                                                                                                                                             |
| ----------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `module_scope.py`       | Yield the statements that run at module scope, with nesting flags.                | none                                                                                                                                                                           |
| `source.py`             | Read and parse one scanned file, reporting `SourceError`.                         | none                                                                                                                                                                           |
| `all_sequence.py`       | Evaluate a module's `__all__` sequence, or report it unknowable.                  | `module_scope`                                                                                                                                                                 |
| `config_helpers.py`     | Internal TOML readers and validators, reporting `ConfigError`.                    | `policy`                                                                                                                                                                       |
| `config_validation.py`  | Apply policy validation rules and format their diagnostics.                       | `config_helpers`, `policy`                                                                                                                                                     |
| `diagnostics.py`        | Hold the stable, ordered diagnostic dataclasses and their JSON forms.             | `policy`                                                                                                                                                                       |
| `imports.py`            | Discover modules and collect dependencies.                                        | `source`, `literal_imports`                                                                                                                                                    |
| `literal_imports.py`    | Identify literal calls through unambiguous bindings.                              | `bound_names`                                                                                                                                                                  |
| `policy.py`             | Hold the validated group, allow-list, warn-list, and ignore model.                | `imports`                                                                                                                                                                      |
| `namespaces.py`         | Model bindings and wildcard exports per module.                                   | `all_sequence`, `imports`, `module_scope`, `source`                                                                                                                            |
| `origins.py`            | Resolve an import target to the modules that supply it.                           | `namespaces`                                                                                                                                                                   |
| `expansion.py`          | List the origins one written import reaches.                                      | `imports`, `origins`                                                                                                                                                           |
| `decisions.py`          | Decide one resolved edge against the policy without recording it.                 | `origins`, `policy`                                                                                                                                                            |
| `classification.py`     | Record each decision about a real import as a diagnostic.                         | `decisions`, `diagnostics`, `origins`, `policy`                                                                                                                                |
| `policy_entries.py`     | Refer to parts of the policy without naming their TOML keys.                      | none                                                                                                                                                                           |
| `assertions.py`         | Evaluate named expectations about the policy.                                     | `decisions`, `expansion`, `origins`, `policy`, `policy_entries`                                                                                                                |
| `policy_keys.py`        | Name the keys and options that supplied the overridable settings.                 | none                                                                                                                                                                           |
| `policy_report.py`      | Give policy results their configuration keys, text, and JSON.                     | `assertions`, `policy_entries`                                                                                                                                                 |
| `config_assertions.py`  | Parse and validate the assertion tables.                                          | `assertions`, `config_helpers`                                                                                                                                                 |
| `bound_names.py`        | Name what one syntax-tree node binds.                                             | none                                                                                                                                                                           |
| `obligations.py`        | Hold declared obligations and their results.                                      | none                                                                                                                                                                           |
| `config_obligations.py` | Parse and validate the mode and obligation tables.                                | `call_conditions`, `config_helpers`, `obligations`                                                                                                                             |
| `call_conditions.py`    | Evaluate a branch condition under declared assumptions.                           | `call_refs`                                                                                                                                                                    |
| `scope_names.py`        | List the names one scope binds, and which depend on a branch.                     | `bound_names`                                                                                                                                                                  |
| `inner_names.py`        | Find the uses that read a name of an inner scope.                                 | `bound_names`, `scope_names`                                                                                                                                                   |
| `erased_names.py`       | Find the names that a function may lose again.                                    | `scope_names`                                                                                                                                                                  |
| `call_stores.py`        | Find the attributes that a module assigns, and on what.                           | `inner_names`, `scope_names`                                                                                                                                                   |
| `call_index.py`         | Record every function and class definition.                                       | `call_stores`, `inner_names`, `scope_names`, `source`                                                                                                                          |
| `call_refs.py`          | Hold what a called expression can turn out to name.                               | `call_index`                                                                                                                                                                   |
| `call_supply.py`        | Tell whether an outside callable received something scanned.                      | `call_refs`                                                                                                                                                                    |
| `decorator_forms.py`    | Tell what a decorator with arguments decorates.                                   | `call_refs`                                                                                                                                                                    |
| `call_decorators.py`    | Name decorators, and tell whether one may replace a definition.                   | `call_refs`, `call_supply`, `decorator_forms`                                                                                                                                  |
| `call_locals.py`        | Work out what each local name of a function holds.                                | `bound_names`, `call_decorators`, `call_refs`, `imports`, `scope_names`                                                                                                        |
| `call_allocation.py`    | Decide whether a scanned `__new__` returns an instance of its class.              | `call_refs`, `scope_names`                                                                                                                                                     |
| `call_order.py`         | Merge the method resolution orders of several base classes.                       | `call_refs`                                                                                                                                                                    |
| `call_hiding.py`        | Decide which classes an attribute assignment could affect.                        | `call_index`, `call_refs`                                                                                                                                                      |
| `call_hierarchy.py`     | Find methods in Python's method resolution order.                                 | `call_allocation`, `call_decorators`, `call_hiding`, `call_index`, `call_order`, `call_refs`, `scope_names`                                                                    |
| `call_resolution.py`    | Follow a called expression to the definition it names.                            | `call_decorators`, `call_hierarchy`, `call_index`, `call_locals`, `call_refs`, `namespaces`                                                                                    |
| `call_sites.py`         | Hold the uses, outcomes and call sites that the walk records.                     | none                                                                                                                                                                           |
| `known_callables.py`    | State what standard functions do with an argument.                                | `call_sites`                                                                                                                                                                   |
| `call_syntax.py`        | Pick out the parts of a call or definition that Python evaluates.                 | `call_sites`, `known_callables`                                                                                                                                                |
| `call_partials.py`      | Join a call with the arguments that a partial bound before it.                    | none                                                                                                                                                                           |
| `call_kinds.py`         | Classify a function by the use that runs its body.                                | `call_decorators`, `call_index`, `call_refs`, `call_sites`, `scope_names`                                                                                                      |
| `held_calls.py`         | Find the call whose result a name holds.                                          | `call_index`, `call_kinds`, `call_refs`                                                                                                                                        |
| `call_protocols.py`     | Name the special methods that each use of a class calls.                          | `call_index`, `call_kinds`, `call_sites`, `scope_names`                                                                                                                        |
| `call_results.py`       | Decide whether a use can take the result that a callee gives it.                  | `call_index`, `call_kinds`, `call_protocols`, `call_refs`, `call_sites`, `scope_names`                                                                                         |
| `call_recording.py`     | Turn a resolved callee into call sites.                                           | `call_index`, `call_protocols`, `call_refs`, `call_sites`                                                                                                                      |
| `settled_names.py`      | Track which local names certainly hold their value.                               | `call_refs`, `erased_names`, `scope_names`                                                                                                                                     |
| `call_returns.py`       | Decide whether a function can return or raise.                                    | `call_sites`                                                                                                                                                                   |
| `call_expressions.py`   | List the reachable uses in expressions.                                           | `call_conditions`, `call_partials`, `call_recording`, `call_refs`, `call_sites`, `call_syntax`, `held_calls`, `known_callables`, `obligations`, `scope_names`, `settled_names` |
| `call_iteration.py`     | Walk comprehensions and `yield` expressions, which suspend or resume a generator. | `call_conditions`, `call_expressions`, `call_sites`, `obligations`                                                                                                             |
| `call_contexts.py`      | Walk `with` statements and code that every way out passes.                        | `call_index`, `call_iteration`, `call_refs`, `call_sites`                                                                                                                      |
| `call_flow.py`          | List the reachable call sites of one function.                                    | `call_conditions`, `call_contexts`, `call_index`, `call_sites`, `call_syntax`, `obligations`, `scope_names`                                                                    |
| `call_graph.py`         | List the function bodies each call site runs under one mode.                      | `call_flow`, `call_index`, `call_kinds`, `call_protocols`, `call_results`, `call_returns`, `call_sites`                                                                        |
| `path_search.py`        | Find the shortest path to a required action.                                      | `call_graph`, `call_sites`, `obligations`                                                                                                                                      |
| `wiring.py`             | Decide each obligation from what the searches found.                              | `call_conditions`, `call_graph`, `call_index`, `call_resolution`, `obligations`, `path_search`, `policy_entries`, `scope_names`                                                |
| `obligation_report.py`  | Give obligation results their text and JSON forms.                                | `obligations`, `policy_report`                                                                                                                                                 |
| `module_coverage.py`    | Report discovered modules that no configured group claims.                        | `diagnostics`, `policy`                                                                                                                                                        |
| `config.py`             | Discover, parse, validate, and override the TOML configuration.                   | `config_assertions`, `config_helpers`, `config_obligations`, `config_validation`, `diagnostics`, `policy`, `policy_keys`                                                       |
| `output.py`             | Render text and JSON output.                                                      | `checker`, `obligation_report`, `policy_report`                                                                                                                                |
| `checker.py`            | Orchestrate the traversal and assemble the result.                                | `classification` (see below)                                                                                                                                                   |
| `cli.py`                | Define the Cyclopts application and translate failures to exit codes.             | `checker`, `config`, `imports`, `output`, `source`                                                                                                                             |
| `__init__.py`           | Publish the supported public API.                                                 | `checker`, `cli`, `config`, `diagnostics`                                                                                                                                      |
| `__main__.py`           | Run the CLI under `python -m hecate`.                                             | `cli`                                                                                                                                                                          |

_Table 2: Module responsibilities and internal dependencies._

`checker.py` imports `assertions`, `call_index`, `classification`, `config`,
`diagnostics`, `expansion`, `imports`, `module_coverage`, `namespaces`,
`obligations`, `origins`, `policy`, and `wiring`. The table names only
`classification`, because that is the edge-classification entry point; the rest
are the stages the orchestration sequences.

Several modules are leaves at runtime. Two are so by design: `module_scope.py`
answers a question about the syntax tree, and `source.py` owns the only
filesystem and parser boundary in the package. `config_validation.py` is not a
leaf: it holds every policy validation rule, so it imports `config_helpers` for
`ConfigError`, `_Loc`, and `_validate_dotted_strings`, and `policy` for
`ShadowedPrefix` and `find_shadowed_prefixes`, all at runtime. Nothing in
`hecate/` imports an adapter, a framework, or an optional dependency beyond
`cyclopts`, which is the sole runtime dependency.

The arrow from `config.py` to `diagnostics.py` exists for one constant:
`UNCLASSIFIED_MODULE_RULE_ID`, which `_validate_rule_id` reserves so a policy
cannot reuse the module pass's rule identifier for edge diagnostics.
