# Hecate developers' guide

This guide records the internal design, test strategy, and tooling conventions
for maintaining Hecate. It is written for contributors changing the checker
itself, rather than for projects adopting it: behaviour visible to users is
documented in the [users' guide](users-guide.md), and the configuration surface
is documented in the [configuration reference](configuration.md).

The guide describes verified behaviour of the code on the branch that carries
it. Where a mechanism has a deliberate limit, the limit is stated rather than
implied, because most of Hecate's design follows from deciding what static
analysis can and cannot know.

## Related documents

- [AGENTS.md](../AGENTS.md) holds the coding, testing, and commit conventions
  that apply to every change. This guide does not restate them.
- [ADR 001](adrs/adr-0001-stdlib-ast-import-engine.md) records why the standard
  library `ast` module is the v1 engine, and preserves the original v1
  limitations.
- [ADR 0006](adrs/adr-0006-literal-importlib-imports.md) records the opt-in
  check for unambiguous literal `importlib.import_module` calls.
- [ADR 0007](adrs/adr-0007-policy-assertions.md) records how named assertions
  test policy decisions without a source import.
- [ADR 0008](adrs/adr-0008-production-obligations.md) records how Hecate looks
  for required production calls and what it reports as unknown.
- [ADR 0005: four-tier Python commit-gate linting](
  adrs/adr-0005-four-tier-python-linting.md) records the lint tiers and the
  Skylos dead-code gate.
- [ADR 002: adopt the shared CV-005 contract library](
  adrs/adr-0002-adopt-the-shared-cv005-contract-library.md) records the
  coverage-workflow contract decision.
- [ADR 004: attested, reconciled release pipeline](
  adrs/adr-0004-attested-reconciled-release-pipeline.md) records how a tag
  publishes `hecate-enforce` to PyPI and the GitHub Release without overwriting
  either.
- [Local validation of GitHub Actions](
  local-validation-of-github-actions-with-act-and-pytest.md) covers black-box
  workflow testing with `act`.
- [Repository layout](repository-layout.md) describes the tree and each module's
  responsibility.
- [Documentation style guide](documentation-style-guide.md) governs prose,
  Markdown, and diagram conventions.
- [Scripting standards](scripting-standards.md) covers `uv`-scripted tooling.

ADR 0002 and ADR 0005 record unrelated decisions. The latter was renumbered
from 0002 to remove a duplicate number.

## Architecture

Hecate is a batch command-line tool rather than a service. One invocation loads
a TOML policy, scans every configured package root, classifies each import edge
it can explain, renders a deterministic report, and exits with a code that a
Continuous Integration (CI) job can act on. There is no daemon, no network
access, and no import execution: the analysis engine parses source text and
never runs it.

The design separates four concerns so that another engine could replace the
parser without changing the TOML policy schema:

- **parsing**, which turns source text into syntax trees (`source.py`,
  `imports.py`);
- **namespace modelling**, which records what each module binds and exports
  (`module_scope.py`, `all_sequence.py`, `namespaces.py`);
- **provenance**, which resolves a written import target to the modules that
  supply it (`origins.py`);
- **policy**, which decides whether each resolved edge is allowed
  (`policy.py`, `decisions.py`, `checker.py`).

The engine choice, and the reasoning behind it, belongs to
[ADR 001](adrs/adr-0001-stdlib-ast-import-engine.md).

### Execution flow

For screen readers: the following flowchart follows one `hecate check`
invocation from the command line to its exit code. The Cyclopts application
parses arguments and calls `load_config`, which discovers or reads the TOML
policy, applies command-line overrides, and validates the ordered group
prefixes. `check_architecture` then walks every package root once through
`discover_modules`, analyses namespaces from those records, builds the origin
index over them, collects import statements, classifies each edge against
policy, and records every discovered module that no group claims. The resulting
`ArchitectureCheckResult` is rendered as text or JSON and turned into an exit
code. `check` computes the command outcome from `result.ok` and
`--fail-on-warnings`, passes it to the renderer, and returns the same value as
the exit code, so output and status cannot disagree. A usage error leaves this
flow before `load_config` and exits 1.

```mermaid
flowchart TD
    A["hecate check"] --> B["cyclopts app()"]
    B -->|"usage error"| ZU["Cyclopts panel + exit 1"]
    B --> C["load_config()"]
    C --> D{"config valid?"}
    D -->|"ConfigError"| Z2["stderr + exit 2"]
    D -->|"yes"| E["check_architecture()"]
    E -->|"DiscoveryError, SourceError"| Z2
    E --> W["discover_modules() per root"]
    W --> F["analyse_namespaces()"]
    F --> G["parse_source()"]
    E --> H["build_origin_index()"]
    W --> I["collect_import_statements() per module"]
    I --> J["resolve each target"]
    H --> J
    J --> K["classify each edge against policy"]
    K --> U["collect_unclassified_modules() per root"]
    U --> L["ArchitectureCheckResult"]
    L --> P{"unmatched ignores under\n--fail-on-unmatched-ignore?"}
    P -->|"yes"| Z2
    P -->|"no"| O["passed = result.ok and\nnot enforced warnings"]
    O --> M["render_text() or render_json()"]
    M --> N{"passed?"}
    N -->|"true"| Z0["exit 0"]
    N -->|"false"| Z1["exit 1"]
```

_Figure 1: One `hecate check` invocation from argument parsing to exit code.
`passed` is `result.ok` unless `--fail-on-warnings` turns a warning-only run
into a failure. A run whose only findings were warnings therefore leaves by the
`false` branch when `--fail-on-warnings` is enabled, and by the `true` branch
otherwise. All three routes to exit code 2 converge on a single stderr node; a
usage error exits 1 through Cyclopts instead, as described under
[Check outcome and exit codes](#check-outcome-and-exit-codes)._

### Discovery and the two passes

`discover_modules` in `imports.py` is the one recursive walk of a package root.
It returns a `Discovery` holding the root's name and a tuple of
`DiscoveredModule` records, each pairing one `*.py` path with its dotted name
and a flag saying whether it is a package `__init__.py`, sorted by path.
`check_architecture` walks every root once, up front, and hands the same
`Discovery` records to the namespace pass, the edge pass, and the module pass,
so a root is walked once per run rather than once per pass and the three cannot
disagree about which files exist. `Discovery` carries the root's identity
rather than a `PackageRoot` so discovery stays a property of the tree and
`imports.py` keeps no dependency on the configuration model.

Discovery has its own failure mode. `Path.rglob` swallows `OSError` and returns
whatever it managed to list, so an unreadable subtree would look like an empty
one and the module pass would report clean coverage of files the walk never saw.
`discover_modules` therefore walks with `Path.walk(on_error=...)` and turns a
failed listing into `DiscoveryError` naming the directory; the CLI treats that
like `SourceError` and exits 2 rather than trusting a partial tree.

Two passes run per package root, and they answer different questions. The edge
pass covers the import graph: which edges exist, and whether policy permits
them. The module pass covers the policy itself: whether every discovered `*.py`
file is claimed by some group. A module no group claims is enforced over
nothing, so its edges fall outside group-based checking until the other
endpoint happens to expose them, which is why the module pass reports the
module directly, including `__init__.py` files and files with no imports. It is
invoked in every mode, but under `ignore` it returns before classifying
anything and records nothing, so the default traversal does no extra work.

Two details of the module pass are easy to get wrong. First, claiming is a
different predicate from edge classification: `group_for` answers "which group
classifies this module?", while `claims_module` answers "is this module inside
some group's scope?". They differ for one record: a package initializer is
claimed when any configured prefix lies beneath it, because the initializer
imports and re-exports what its submodules bind. A conventional package
declared with specific groups such as `pkg.domain` therefore needs no group for
`pkg` itself, and adding a recursive `pkg` group would classify every future
subpackage the module pass exists to detect. Plain modules get no containment,
so `pkg.newfeature` remains reported. Second, rendering is deliberately
asymmetric. `render_text` always prints module findings, because the configured
mode already asked for them. `render_json(…, include_unclassified=…)` defaults
to omitting the `unclassified_modules` array, and `check` passes `True`
whenever the mode is not `ignore`; when included, the array is present even if
empty, which a consumer reads as "evaluated and clean". Under `ignore` the key
is absent.

The module pass records `UnclassifiedModuleDiagnostic`, whose rule identifier
is the fixed `HEC002` and never the configured `default_rule_id`. Because that
identifier is reserved, `_validate_rule_id` in `config.py` rejects a policy
that sets `default_rule_id = "HEC002"`; reusing it would make the two
diagnostic kinds indistinguishable to a consumer. The diagnostic's `severity`
comes from the policy's `unclassified_modules` mode through
`unclassified_module_severity`: `warn` records a warning and `error` records an
error, and either way the mode is one a configuration author opted into.
`ArchitectureCheckResult` carries `unclassified_modules` beside `violations`,
`ignored`, `coverage`, `warnings`, `unmatched_ignores`, `assertions`, and
`obligations`, and `ok` treats an error-severity module finding exactly like an
error-severity coverage entry.

### Ordered prefix validation

`policy.py` holds the validated policy. `ModuleGroup` is a named group matched
by ordered dotted prefixes, and `first_matching_group` returns the first
configured group containing a module. A group carries `allowed` targets, which
pass silently, and `warn` targets, which are reported without failing; the two
are disjoint, and configuration rejects a target listed in both.
`IgnoredImport` is one documented ignore; `ignore_matches` matches both
endpoints by dotted prefix. `ArchitecturePolicy` also carries `strict`,
`include_external_packages`, `check_literal_imports`, the severity for
unresolved internal edges, and `unclassified_modules`, which selects how a
discovered module no group classifies is reported.

`find_shadowed_prefixes` in `policy.py` defines the pure cross-group shadowing
rule; `_validate_policy` in `config.py` enforces it while loading TOML.
Policies constructed directly bypass loader validation, as they do for the
other configuration checks. Shadowing is a configuration error rather than an
opt-in flag or warning, so an unreachable group cannot silently support a green
architecture check.

For screen readers: the following flowchart shows how configured prefixes are
validated. Hecate checks each later-group prefix against earlier-group prefixes
in order and records its first equal or dotted-ancestor match. After every
later-group prefix has been checked, any recorded shadow causes configuration
rejection; no records mean the configuration remains valid.

```mermaid
flowchart LR
    Groups["Ordered module groups"] --> Later["Inspect each prefix in later groups"]
    Later --> Earlier{"Any earlier-group prefix left?"}
    Earlier -->|yes| Boundary["module_prefix_contains"]
    Earlier -->|no| NextLater["Inspect the next later-group prefix"]
    Boundary -->|equal or dotted ancestor| Shadow["Record first ShadowedPrefix"]
    Boundary -->|not contained| NextEarlier["Check the next earlier prefix"]
    NextEarlier --> Earlier
    Shadow --> NextLater
    NextLater -->|more later prefixes| Later
    NextLater -->|all later prefixes checked| Any{"Any shadows recorded?"}
    Any -->|yes| Reject["Reject configuration with repair"]
    Any -->|no| Accepted["Configuration remains valid"]
```

_Figure 2: Ordered prefix validation from group order to rejection or
acceptance._

`decisions.py` owns the per-edge decision. `decide_edge` takes an importer and
a resolved target, returns a `Decision`, and records nothing, so the precedence
order below is readable without following the walk that produced the edge.
`classification.py` holds the accumulator (`CheckContext`), the edge under
evaluation (`Edge`), and `classify_origin`, which every resolved origin passes
through exactly once to turn its decision into a diagnostic. `expansion.py`
lists the origins a written import reaches. `checker.py` keeps the walk and the
assembly of the result.

### Policy assertions

`assertions.py` evaluates each `[[tool.hecate.assertions]]` table against the
same `expand_from` and `decide_edge` functions that real imports use. It
bypasses `classify_origin`, so a hypothetical edge adds no violation, coverage
entry or matched ignore. `config_assertions.py` parses the tables.

The evaluator takes the assertions, the policy and the origins, and never sees
the configuration file. It names the entries behind a result with the
`PolicyEntry` references in `policy_entries.py`. `policy_report.py` turns those
into TOML keys and holds the text and JSON forms. A new kind of entry needs a
`PolicyPart` member and a key in `policy_report.py`; a test fails if the key is
missing. The packages and the external scope can come from more than one key or
option, so the loader records the one it used in `policy_keys.py`'s
`PolicyKeys`. `tests/test_assertion_evaluation.py` runs the evaluator without a
file.

A target can reach several origins through re-exports. `_rank` selects the
decision that speaks for all of them, putting any unexpected one first.
`UNMATCHED` stays outside `EXPECTABLE_OUTCOMES`, so a configuration can never
accept a stale selector. `tests/test_assertion_parity.py` writes every asserted
pair as a real import and compares the two verdicts. Extend it when a policy
rule adds an outcome. `tests/test_assertion_properties.py` makes the same
comparison under generated policies, and checks the precedence of exceptions
and of several origins.

### Production obligations

`wiring.py` decides each obligation from the searches in `path_search.py`. It
reads no files: `checker.py` builds the index and passes it in, and builds none
when the configuration declares no obligation. The index parses each module
again, because the import stages keep no syntax trees.

`config_obligations.py` reads the configuration before any of this.
`parse_obligations` checks each mode and obligation, resolves the mode names an
obligation lists, and applies the defaults, such as a `max_depth` of 50. It
raises `ConfigError` for anything malformed. Obligation findings always use the
identifier `HEC004`, so `parse_obligations` also rejects a policy that declares
obligations and sets `default_rule_id = "HEC004"`. The two kinds of finding
would otherwise look alike, as with `HEC002`.

`call_index.py` records every definition, and `call_stores.py` finds the
attribute assignments that could hide a method, which `call_hiding.py` compares
with each class. Then `call_resolution.py` follows a called expression to one
of them, with help from `call_locals.py` for the names a function binds and
`call_hierarchy.py` for the bases of a class, which uses `call_order.py` to put
them in order and `call_allocation.py` to tell whether `__init__` runs.
`call_decorators.py` names decorators and tells whether one, or a metaclass,
may put something else in a definition's place. `decorator_forms.py` tells
whether a decorator's arguments configure it, and `call_supply.py` looks for
scanned arguments that an outside decorator could return. `scope_names.py`
lists what one scope binds and which bindings depend on a branch, and
`inner_names.py` finds the names that a comprehension, a lambda or a class body
reads from its own scope. `call_flow.py` walks a function in statement order,
`call_iteration.py` walks comprehensions and `yield` expressions,
`call_contexts.py` walks its `with` statements and `call_expressions.py` its
expressions, and together they yield a `CallSite` for each reachable use.
`call_returns.py` finds the helpers that never return, so that nothing after a
call to one counts. `call_kinds.py` says which use runs a function's body, and
`call_protocols.py` which special methods a use of a class calls.
`call_results.py` decides whether what a function returns suits an `await`, a
`with` or an iteration, because Python raises there otherwise. `call_graph.py`
combines them to list the bodies that each site runs. The walk evaluates every
argument of a call before it uses any of them, as Python does, so an argument
that raises leaves the others made but not run. `call_partials.py` first joins
the arguments that `functools.partial` bound. `call_syntax.py` picks out the
parts of a call or a definition that Python evaluates, and `known_callables.py`
holds the tables of standard functions that run or iterate an argument.
`call_recording.py` turns each resolved callee into sites, and
`settled_names.py` tracks which local bindings must have run before a use, with
help from `erased_names.py` for the names that a statement unbinds again.
`held_calls.py` follows a name back to the call whose result it holds. A later
use of that name runs whatever the call did not run when it was made.

These modules share a few types. `call_refs.py` defines `Ref`, which is what an
expression turns out to name, `Scope`, which says where the expression appears,
and `Resolve`, the type of the function that leads from one to the other.
`call_sites.py` defines `CallSite`, one use of a callee. Its `Use` says what
the code does with the callee, and `Reach` how surely control gets to a point.
`Outcome` says how surely a body returns, raises or yields. In `bound_names.py`,
`bound_name` gives the name that one syntax-tree node binds.

`call_conditions.py` applies a mode. `normalize` gives a condition one form, so
that `x is not None` matches an assumption about `x is None`. `evaluate` then
returns `True` or `False` if the assumptions or constants settle a test, and
`None` otherwise, which leaves both branches reachable. `typing_guards` adds
the assumption that `TYPE_CHECKING` is false, under whatever name a function
knows it.

Keep one rule when extending these modules: a site is certain only if the
source leaves no other possibility. Return `Opaque` for anything else.
`search_paths` runs once over certain sites, for evidence, and once over all of
them, to separate `missing` from `unknown`. A resolver that guesses would turn
a missing worker into a passing check.

Like the assertion evaluator, `wiring.py` never sees the configuration file. It
returns `PolicyEntry` references, and `obligation_report.py` holds the text and
JSON forms.

A `yield` splits a function into runs. `CallGraph.sites` takes a `Run`, which
names the function and the part of it that one use executes: the code before
the first `yield`, the rest, or the whole. A use that can suspend its callee is
followed by a later use, listed in `LATER_USES`, at the point where control
goes back into it.

`tests/test_call_flow.py` holds one small program for each rule.
`tests/test_call_contexts.py` and `tests/test_call_suspension.py` do the same
for context managers and generators. Add a case for each new construct, and a
CLI case when the outcome is visible to users.

### The stdlib `ast` import-analysis engine

`imports.py` owns both the recursive walk that discovers a root's modules and
the collection of `Import` and `ImportFrom` nodes from each discovered module,
converting them into `DirectImport` and `FromImport` records. Two helpers carry
the name arithmetic:

- `compute_module_name` derives a dotted module name from a source path under a
  package root, dropping `__init__` so that `pkg/__init__.py` becomes `pkg`;
- `relative_import_base` returns the absolute base module for a relative import
  level, accounting for whether the importing file is a package `__init__`.

`collect_import_statements` takes the dotted module name from
`DiscoveredModule` rather than re-deriving it from the path, so the importer
recorded on each statement is the same name every other pass knows the file by.

With literal checks enabled, `literal_imports.py` examines the same syntax
tree. The collector turns each supported call into a `DirectImport` for edge
classification. Namespace analysis still uses the original syntax tree. For
example, calling `importlib.import_module("sample.adapters.db")` does not bind
`sample` in the caller.

`collect_import_statements` returns statements in source order. `ast.walk`
traverses the tree in no specified order, which stops matching source order as
soon as an import is nested inside a block, so collected nodes are sorted by
`(lineno, col_offset)` before conversion. Order matters because Python applies
last-binding-wins, and later analysis depends on being able to read the source
order back.

`FromImport.names` preserves `"*"` entries verbatim rather than filtering them,
so wildcard handling is decided by the code that understands wildcard
semantics, not by the collector.

Relative imports are resolved through `resolve_import_from`, which combines
`relative_import_base` with the written module. `relative_import_base` strips
`level - 1` components from the module name, and strips the module's own leaf
first unless the file is a package `__init__`, whose module name already
denotes the package. A bare `from . import name` therefore resolves to
`pkg.sub` both in `pkg/sub/mod.py` and in `pkg/sub/__init__.py`, while in
`pkg/sub/mod.py` a second dot would drop `sub` as well.

`ImportFrom` edges, nested imports, and `TYPE_CHECKING` imports need no special
case. A `from x import y` statement contributes an edge to `x` and, when `y` is
not a wildcard, an edge to `x.y`. Collection is syntactic, not an execution
model: `collect_import_statements` walks the whole tree, so an import is
recorded wherever it is written, including inside a branch, a `try`, a loop, a
`with`, a `match` case, a function, or a class. Such an import may never run —
an `if` body can be skipped, no `match` case needs to match, and a function
body runs only when called — so Hecate treats it as a possible source-level
dependency rather than a certain one. An import inside a `TYPE_CHECKING` block
is reported on the same footing, because the dependency exists in the source
even though the guard is false at runtime.

### Bindings and wildcard exports

These are separate concepts and must stay separate. A module **binds** a name
when it defines or imports it; `from module import name` reaches every binding.
A module **exports to wildcards** the names `__all__` selects, or its public
bindings when `__all__` is absent. `__all__` governs only the wildcard
selection: it never unbinds a name, so an explicitly imported re-export keeps
its origin even when `__all__` omits it or is set to `[]`. Filtering bindings
through `__all__` produces false negatives, letting a re-export evade a
boundary rule. A name `__all__` selects but no binding supplies stays in the
export set so normal resolution reports it unresolved, matching the
`AttributeError` Python raises.

`module_scope.py` answers only which statements count at module scope: an `if`,
`try`, loop, `with`, or `match` does not open a new scope, so bindings in its
body are module-scope candidates even though a given import may skip that body.
By contrast, `def`, `async def`, and `class` bodies open a local scope and are
not traversed. That exclusion is about bindings only; import collection uses a
whole-tree walk, as described above. `module_scope.py`'s nesting flag separates
a statement that always runs from one that may not, which `all_sequence.py` and
`namespaces.py` read when deciding whether a later assignment replaces an
earlier one or only adds a possibility.

A binding executed unconditionally supersedes every earlier candidate for its
name, because no execution path can still reach them. A binding inside a
control-flow block only adds a candidate, because which branch ran decides the
name's value. A `for` target is treated as conditional even though the loop
statement itself is at module level: an empty iterable leaves the name unbound.
`ModuleNamespace.bindings` is therefore a multimap keyed by name, and
provenance reports every origin a name may hold rather than one winner.

`all_sequence.py` evaluates the `__all__` sequence statically. A literal
assignment such as `__all__ = ["A", "B"]` is read exactly; `__all__ += [...]`
extends a sequence that is still known; and anything the evaluator cannot
follow leaves the sequence unknowable, which the caller reads as "fall back to
the default public-name rule". An empty selection is a real answer, distinct
from an unknown one, so `__all__ = []` exports nothing rather than reverting to
the public-name rule. A method call such as `__all__.extend(...)`, a subscript
store such as `__all__[0] = ...`, a `del`, and an unpacking target all clear
the evaluator's knowledge, because a stale literal value could hide a name the
mutation added.

`origins.py` layers provenance over the namespace model. `build_origin_index`
builds an `OriginIndex` over already-analysed namespaces; `origins_for` maps
one written target to every module that plausibly supplies it, following
re-export chains, and `wildcard_exports` lists the concrete origins a star
import would bind. `Resolution` records how far a target was resolved:
`RESOLVED`, `UNRESOLVED_INTERNAL`, or `EXTERNAL`. An unresolved target is
classified rather than dropped, so policy can tell "no dependency exists" from
"Hecate could not tell".

Re-export handling follows from that model rather than from a separate module.
`hecate/reexports.py` no longer exists; its responsibilities are split between
`namespaces.py` (bindings and wildcard selection) and `origins.py` (provenance
over them). The observable behaviour is documented in the
[users' guide](users-guide.md#re-export-handling), and the policy schema in the
[configuration reference](configuration.md).

### Decision order for one import edge

An import statement is expanded into edges before policy sees it.
`expand_statement` in `expansion.py` fixes that expansion:

1. A `FromImport` first contributes an edge for its written target, which is
   what reports an export set Hecate could not resolve.
2. A statement with no `"*"` name contributes an edge per named target, so
   `from x import y, z` yields edges for `x.y` and `x.z`.
3. A statement with `"*"` contributes an edge per statically known exported
   origin instead. Python permits no further names beside `*`, so no per-name
   edges belong here.
4. When a `from` statement's target is internally unresolvable, a named edge
   that is unresolvable for that same reason is skipped, because both edges
   would report one broken import twice. A symbol that resolves despite its
   parent is still reported, because it is a real dependency.

Each expanded origin is then decided by `decide_edge` in `decisions.py`, which
fixes this decision order and applies the first match. `classify_origin` in
`classification.py` records the outcome:

1. Resolve the imported target, and look up the configured group for both the
   importer and the imported module.
2. An `EXTERNAL` target is out of scope unless `include_external_packages` is
   enabled _and_ a configured group claims its prefix. The option widens what
   can be classified; it does not assert that a runtime reference was migrated.
   Without this rule, every standard-library import would become an
   unclassified failure once strict mode met external packages.
3. An `UNRESOLVED_INTERNAL` target is checked against the ignore list. A
   documented ignore exempts it; otherwise a coverage diagnostic is recorded
   with state `unresolved`, at the severity `coverage_severity` returns.
4. An edge with an unclassified endpoint is checked against the ignore list,
   and otherwise recorded with state `unclassified`.
5. An edge whose importer group is allowed to import the target group is
   permitted and recorded nowhere, because an absent diagnostic means permitted
   rather than unexamined.
6. A remaining edge is checked against the ignore list; a match records it as
   exempted.
7. An edge whose importer group lists the target group under `warn` records an
   `ArchitectureWarning` and does not fail the check.
8. Anything still unmatched is a violation of `default_rule_id`.

Ignoring is therefore applied on two branches rather than one: the coverage
branch, so an edge the policy could not classify or resolve stays exemptible,
and the forbidden branch, after the allowed-check and before the warning and
violation checks. An exempted edge is reported through the ignore list rather
than discarded, which is what lets `--fail-on-unmatched-ignore` tell that an
entry applied. Every in-scope edge receives exactly one of `permitted`,
`forbidden`, `warned`, `exempted`, `unclassified`, or `unresolved`. A green
result therefore means no forbidden violation was found and no coverage
diagnostic carried error severity — not that every edge was understood or
silently permitted.

`allowed` must precede the ignore check, and `warn` must follow it. An allowed
edge was never a finding, so an ignore covering it suppressed nothing;
returning before the ignore makes that ignore read as unmatched, which is how a
stale entry stays detectable under `--fail-on-unmatched-ignore`. A warned edge
is still a finding of a tolerated kind, so a documented exception can suppress
it. Warning support did not introduce this ordering: before it, `checker.py`
already returned on `is_allowed` before consulting ignores for a classified
edge. `tests/test_config_output_cli.py` pins that contract in
`test_allowed_import_does_not_match_stale_ignore` and
`test_show_ignored_omits_allowed_import_with_stale_ignore`, and both tests
predate the warning work and are unchanged by it.

Warnings accumulate in their own collection keyed by identity, and `ok`
deliberately ignores them: a warned edge is tolerated by policy, so only
`--fail-on-warnings` turns one into a non-zero exit. Keeping warnings out of
`violations` is what leaves the existing violation identity, exit codes and
`ok` semantics untouched.

Deduplication keeps the report stable when several statements or several
re-export chains reach one edge. Violations are keyed by
`(rule_id, importer, imported, line)`, warnings by the same tuple, ignored
imports by `(importer, imported)`, and coverage diagnostics by
`(state, importer, imported, source_path, line)`. Unclassified-module
diagnostics are keyed by module name alone, so two roots that supply the same
dotted name record the first one in configuration order; that tie-break matches
namespace analysis, which also keeps the first record. The result sorts
violations, coverage, and module findings by their identity tuple and ignored
imports by their rendered line, so two runs over unchanged source produce
byte-identical output.

### Check outcome and exit codes

`ArchitectureCheckResult.ok` is true only when there are no violations _and_ no
coverage or unclassified-module diagnostic carries error severity _and_ every
policy assertion received its expected outcome _and_ every production
obligation was met or tolerated as unknown. A green result therefore means no
forbidden edge was found and no coverage failure occurred; it does not claim
every edge was understood. Outside strict mode, unclassified and unresolved
edges are warnings, so a non-strict run can pass while recording them. Under
strict mode both become failures, with unresolved internal edges using the
configured `unresolved_internal_severity`. An unclassified module fails only
when `unclassified_modules = "error"`, so the `warn` mode keeps a run green;
`ignore` records nothing at all. Warning-level edges never fail here: they are
tolerated by policy, so `--fail-on-warnings` is the only thing that acts on
them.

`ok` describes the architecture result, not the command outcome. `check`
computes the exit-code decision in a local `passed`, which differs from `ok`
only under `--fail-on-warnings`, and passes it to the renderer as a keyword.
Keeping the decision out of `ArchitectureCheckResult` means the architecture
query stays a query: a result describes what was found, while `passed`
describes what the command did about it. Both renderers accept `passed`
explicitly and fall back to `ok` when it is omitted, so a caller with no
enforcement policy still gets a truthful outcome. A renderer given
`passed=True` for a result that did not pass raises `ValueError` rather than
printing a pass notice beside its own violations.

The process exit code follows from that outcome:

| Code | Meaning                                                                                            |
| ---- | -------------------------------------------------------------------------------------------------- |
| 0    | The architecture check passed.                                                                     |
| 1    | Violations, coverage or module diagnostics at error level, or warnings under `--fail-on-warnings`. |
| 2    | Input validation failed: configuration, discovery, or source.                                      |

_Table 1: Process exit codes for `hecate check`._

Exit code 2 covers four distinct rejections, which the CLI distinguishes only
by the message on standard error:

- a `ConfigError`, from a missing or malformed configuration file or a failed
  validation rule, including a group prefix shadowed by an earlier group;
- a `DiscoveryError`, from a package root whose directory tree could not be
  walked completely;
- a `SourceError`, from a scanned file that could not be read as UTF-8 or is
  not valid Python; and
- an unmatched ignore under `--fail-on-unmatched-ignore`.

The last of these comes from `check` itself rather than from an exception: the
check runs after policy evaluation and returns before any rendering, so such a
run prints the unmatched entries to standard error and exits 2. It prints the
check result only when an assertion failed, because an assertion can depend on
an exception that no real import uses.

**A command-line usage error exits 1, not 2.** Cyclopts handles an unknown
option, an unknown command, or a value it cannot coerce by printing its own
error panel to standard error and calling `sys.exit(1)` inside `app()`, before
`main` regains control. The `except cyclopts.CycloptsError` branch in `main`
therefore never runs for a parse failure. That branch is only reachable when
`exit_on_error` is false, which this `App` does not set; with that setting the
parse error would propagate instead and the branch would return 2. The shipped
behaviour is Cyclopts's default, so a usage error is indistinguishable from an
architecture violation by exit code alone, and a caller that branches on the
code must read standard error as well. `main`'s own docstring still claims exit
2 for this case, so there the docstring and the behaviour disagree.

### Static-analysis limits

These limits are properties of parsing source without executing it. They are
recorded here so that a surprising green result is investigated as a known
limit rather than as a new bug.

- **Computed dynamic imports are invisible.** Set
  `check_literal_imports = true` in `[tool.hecate]` to check a literal absolute
  dotted name passed to `importlib.import_module`. The check recognizes
  `import importlib`, `import importlib as loader`, and
  `from importlib import import_module` with an optional alias when the binding
  is unambiguous. A recognized call is evaluated as an ordinary import at the
  call's line, without adding a namespace export. Reassigned or conditionally
  bound aliases, relative names, computed names and `__import__` calls remain
  outside the check. The scanner skips function annotations, type alias values,
  lambda bodies and comprehensions. An import in a local scope is evaluated
  independently from a wildcard import in another scope. An annotation alone
  leaves an imported value in place, while an annotation with a value
  assignment replaces it. A write to `import_module` through a known module
  alias invalidates all loader aliases in that file. The option is disabled by
  default. The CLI can override it with `--check-literal-imports` and
  `--no-check-literal-imports`.
- **Non-literal `__all__` is unknowable.** The wildcard selection falls back to
  the public-name rule. Explicit imports are unaffected, because `__all__` does
  not govern them.
- **Star exports expand only when statically resolvable.** A wildcard whose
  export set cannot be resolved is reported as unresolved rather than
  approximated away.
- **External packages are classified by configured prefixes**, not by
  installed distribution metadata. Without `include_external_packages`,
  external edges are out of scope by configuration rather than absent from the
  analysis.
- **`__init__.py` re-export following is syntactic.** A re-export assigned
  through a call or a comprehension is a definition, not an import, and cannot
  be followed to its origin.

[ADR 001](adrs/adr-0001-stdlib-ast-import-engine.md) preserves the original v1
decision. [ADR 0006](adrs/adr-0006-literal-importlib-imports.md) records the
targeted opt-in exception for literal imports.

## Module layout

The [repository layout](repository-layout.md) describes the top-level paths and
each module's responsibility and internal dependencies.

### Public API and entry points

`hecate/__init__.py` declares the supported import surface through `__all__`:

- `ArchitectureCheckResult`, `ArchitectureViolation`, `ArchitectureWarning`,
  `AssertionResult`, `ObligationResult`, `UnclassifiedModuleDiagnostic`, and
  `check_architecture` are the embedded-checker API for callers that already
  hold a configuration;
- `ConfigOverrides`, `HecateConfig`, and `load_policy` are the configuration
  API, including the convenience wrapper that returns only the validated policy;
- `main` is the command-line entry point;
- `Path` is re-exported because `load_policy` and the override dataclass take
  path arguments, so callers do not need a second import line.

Three entry points reach the same `main` function:

- the `hecate` console script, declared as `hecate = "hecate.cli:main"` under
  `[project.scripts]` in `pyproject.toml`;
- `python -m hecate`, through `hecate/__main__.py`, which calls
  `sys.exit(main())`;
- a direct call to `hecate.cli.main`, which every behavioural test uses so the
  CLI is exercised in-process.

`main` accepts an optional `argv` list. Omitting it makes Cyclopts read
`sys.argv`, which is what both installed entry points rely on.

### Packaging

The project requires Python 3.14 or later (`requires-python = ">=3.14"`) and
declares `cyclopts` as its only runtime dependency. `uv` manages the
environment: `[tool.uv] package = true` makes the project itself installable
into its own virtual environment, and the `dev` dependency group adds the test
and analysis tools (`crosshair-tool`, `hypothesis`, `pytest`, `pytest-bdd`,
`pytest-timeout`, `pytest-xdist`, `packaging`, `pyyaml`, `ruff`, `ty`, and
`pyright`) without leaking them into the runtime dependency set.

The build backend is `hatchling`, and `[tool.hatch.build.targets.wheel]`
declares `packages = ["hecate"]`, so the wheel contains the flat package
directly with no source layout. `[tool.hatch.build.targets.sdist]` excludes
virtual environments (`.venv*`, `venv*`) from the sdist. Hatchling otherwise
includes every file the VCS does not ignore, and CI creates a `.venv-coverage`
directory inside the checkout whose `bin/python` is an absolute symlink;
`uv build` refuses an sdist holding such a link while unpacking it to build the
wheel, so the archive would break the build. The exclusion is configuration,
not an ignore-file entry, so it holds even where git is unavailable. The
distribution name is `hecate-enforce`, because the `hecate` name on PyPI
belongs to an unrelated third-party library; the import package, the `hecate`
console script, `python -m hecate`, and the `[tool.hecate]` namespace all remain
`hecate`.

To build the sdist and wheel locally, run `make build-release`, which runs
`uv build --out-dir dist`. A plain `uv build` builds the sdist first and then
the wheel from that sdist, so a local build proves the sdist is complete, and
it produces exactly one of each. The project ships no compiled extensions, so
there is no `cibuildwheel` matrix: the sdist is the artefact that covers other
platforms. The build runs under Python 3.14, the version the package requires.

The release workflow uses the same `uv build` through the local
`pure-python-wheel` composite action, and `ci.yml` runs that action on every
pull request. See [Publishing a release](#publishing-a-release) for the
pipeline that consumes the result.

Hecate checks its own architecture. `[tool.hecate]` in `pyproject.toml` declares
`root_packages = ["hecate"]` and a single group, `hecate`, whose only allowed
import is itself. Because `hecate` is the only root package, this configuration
proves the tool runs against a real policy without constraining the internal
layout. It is exercised by `hecate check` and by the behavioural fixtures that
build their own packages.

### Extension points

Three kinds of change come up repeatedly. Each lists the tests to add, and the
test layout follows the strategy in [Testing strategy](#testing-strategy).

#### Adding a policy rule

A new classification rule belongs in `policy.py` as a pure function over
validated inputs, following `first_matching_group`, `is_group_allowed`,
`is_group_warned`, and `coverage_severity`. Wiring it into evaluation means
changing `decide_edge` in `decisions.py`, which is also where the decision
order in
[Decision order for one import edge](#decision-order-for-one-import-edge) is
fixed. A rule that changes which modules a policy _claims_ belongs beside
`claims_module` instead, and reaches the checker through
`collect_unclassified_modules`.

Add a named example for the rule to `tests/test_policy.py`, or use
`pytest.mark.parametrize` if the rule forms a finite table of normative cases.
Add an end-to-end case to `tests/test_checker.py` so the rule is exercised
through `check_architecture` rather than only in isolation. If the rule can
report an outcome, extend `tests/test_origin_totality.py`, whose
`test_every_in_scope_edge_gets_exactly_one_outcome` property already asserts
that every in-scope edge lands in exactly one state, so a rule that drops an
edge or double-reports one fails there.

Keep new helper logic pure and free of filesystem access. `make crosshair`
analyses `hecate/policy.py` for assert violations, and only pure functions can
be explored symbolically.

#### Adding an output format

Rendering lives in `output.py`. A new format follows the shape of `render_text`
and `render_json`: take an `ArchitectureCheckResult`, return a string, and keep
the result deterministic. Both existing renderers take their options as
keywords described by `RenderOptions`, with JSON-only options in the derived
`JsonRenderOptions`, so a caller writes
`render_json(result, show_coverage=False)` and ty reports an unknown or
misspelled name. The runtime refuses a keyword the calling renderer does not
define too, because `**options` alone would silently drop it; that covers both
a misspelling and an option another format owns, such as `include_unclassified`
on the text renderer. They default `show_coverage` differently: `render_json` to
`True`, `render_text` to `False`. `_emit_check_output` then makes the
difference user-visible by always passing `show_coverage=True` for JSON, so
machine consumers receive coverage without an extra argument while text output
keeps its previous shape unless `--show-coverage` is passed. JSON also carries
the mode-dependent `include_unclassified` flag, which `_emit_check_output` sets
from the policy rather than from a command-line option; a new format has to
decide the same question, and the asymmetry described under
[Discovery and the two passes](#discovery-and-the-two-passes) is the intended
answer.

Both renderers keep the keyword names they had before warning support, so
existing callers are unaffected; the command outcome is added as one more
keyword rather than replacing them. `check` computes the exit-code decision and
passes it as `passed`; omitting it falls back to `ok`, which is the right
answer for a caller with no enforcement policy. A warning-only run failed by
`--fail-on-warnings` therefore renders as failed, and a new format should take
`passed` the same way and derive its outcome from it with `ok` as the fallback.
A renderer must refuse `passed=True` for a result that did not pass, because
output claiming success beside a violation is worse than an exception.

A new format must also be reachable from the command line, which means
extending the `OutputFormat` `StrEnum` in `cli.py` and adding the branch to
`_emit_check_output`. Because `output.py` imports `ArchitectureCheckResult` from
`checker.py` only for typing, a new renderer needs no change to the analysis
stages.

Add a named example to `tests/test_output.py` for the rendered text, the
serialized JSON shape, and the flag-default behaviour. `tests/test_output.py`
constructs `ArchitectureCheckResult` values directly, so a new format needs no
scanned package. Whole-payload snapshots live in
`tests/test_output_snapshots.py`: they render one fixture through the real
`load_config` and `check_architecture` path, normalize the temporary path to
`<tmp>`, and compare the entire document, so a reordering or a lost section
fails rather than slipping past substring assertions.
`tests/test_output_signatures.py` pins the call contract — the keyword options,
the refusal of an unknown keyword and of a JSON-only option on the text
renderer, the explicit `passed` outcome, and the refusal of a contradicted pass
claim. A behavioural scenario in `tests/features/architecture_check.feature` is
warranted when the format changes what a user sees from the command line, as
the JSON step in the unclassified-subtree scenario does: it runs the check with
`--format json` and asserts the payload mentions the expected edge state.

#### Adding an export form

Broadening what Hecate understands about module exports means touching the
namespace model rather than the policy layer. A new statement form that binds a
name belongs in `_defined_names` or `_bindings_from_statement` in
`namespaces.py`. A new `__all__` operation belongs in `all_sequence.py`, where
`_all_assignment` recognizes assignments and `_obscures_all` recognizes the
mutations that clear the evaluator's knowledge. A new scope-bearing statement
belongs in `_nested_suites` in `module_scope.py`.

Add a named example to `tests/test_bindings.py` for a new binding form, and to
`tests/test_module_scope.py` for a new scope-bearing statement.
`test_bindings.py` distinguishes a superseding binding from a candidate-adding
one, so a new form must be tested for both cases. Extend
`tests/test_reexports.py` when the change affects wildcard selection, and
extend the `_ALL_OPERATIONS` strategy in `tests/test_properties.py` when it
affects `__all__` evaluation, so the reference fold covers the new operation.

Any change here can alter what `origins_for` returns, so run
`tests/test_origin_properties.py` and `tests/test_origin_totality.py` before
concluding. Both compare the implementation against an independent reference
fold rather than against expected values.

## Testing strategy

The suite has six layers. Each exists because a different class of mistake is
invisible to the others, and the layers are ordered here from the most local
evidence to the most end-to-end:

| Layer                 | Location                                                       | Runs in `make test` | Runs in CI        |
| --------------------- | -------------------------------------------------------------- | ------------------- | ----------------- |
| Unit examples         | `tests/test_*.py`                                              | yes                 | yes, via coverage |
| Behavioural (BDD)     | `tests/features/`, `tests/steps/`                              | yes                 | yes, via coverage |
| Property-based        | `tests/test_properties.py`, `tests/test_origin_*.py`           | yes                 | yes, via coverage |
| Workflow contracts    | `tests/test_workflow_contract.py`, `tests/workflow_contracts/` | yes                 | yes, via coverage |
| Ruff policy contracts | `tests/ruff_policy_contract/`                                  | yes                 | yes, via coverage |
| CrossHair contracts   | `hecate/policy.py`, `hecate/diagnostics.py`                    | **no**              | **no**            |

_Table 2: Test layers and where each one runs._

Mutation testing is deliberately absent from that table: it audits the suite
rather than exercising the product, and it never runs as a pull-request gate.
It is covered in [Mutation testing](#mutation-testing).

### Unit tests

Unit tests are named examples. Each name states the behaviour it protects, so a
failure identifies the broken rule without further reading. Collectively they
cover the analysis engine module by module:

- **Bindings and scope.** `tests/test_bindings.py` covers which binding wins
  when a name is bound more than once, and `tests/test_module_scope.py` covers
  which statements run at module scope.
- **Provenance and re-exports.** `tests/test_reexports.py` covers wildcard
  selection and re-export chains, and `tests/test_unresolved_edges.py` covers
  unresolved internal imports, including the rule that one broken import is not
  reported twice.
- **Policy and coverage.** `tests/test_policy.py` covers group matching,
  allow-lists, ignore matching, severity selection, and shadowed-prefix
  detection, and `tests/test_external_policy.py` covers the external-package
  boundary.
- **Module coverage.** `tests/test_unclassified_modules.py` covers the module
  pass over discovered trees, including the package-initializer containment
  rule and the asymmetry between text and JSON rendering, and
  `tests/test_unclassified_modules_config.py` covers the `unclassified_modules`
  configuration key and its interaction with `default_rule_id`.
- **Configuration and CLI.** `tests/test_config_output_cli.py` covers TOML
  validation, discovery, and the CLI exit-code contract,
  `tests/test_config_validation.py` covers the loader's validation rules
  including shadowed prefixes and the reserved `HEC002`, and
  `tests/test_cli_strict_coverage.py` covers the strict-mode and coverage flags,
  `tests/test_cli_source_root_coverage.py` covers package-table roots and the
  paired `--package`/`--root` overrides, `tests/test_output.py` covers
  rendering, and `tests/test_source_errors.py` covers `SourceError` for
  unreadable and unparsable files, plus `DiscoveryError` for an unlistable
  directory.
- **Imports, discovery, and orchestration.** `tests/test_imports.py` covers
  module discovery and import collection, `tests/test_checker.py` covers the
  orchestration result, and `tests/test_bindings.py`,
  `tests/test_reexports.py`, and `tests/test_unresolved_edges.py` cover the
  namespace and provenance layers.

These files use no pytest fixtures beyond `tmp_path`, `capsys`, and
`monkeypatch`. Helpers that more than one module needs live in ordinary
importable modules rather than in a `conftest.py`, and there is no
`conftest.py` anywhere in the repository: `tests/discovery_fixtures.py` builds
package trees and makes a directory unlistable, `tests/config_fixtures.py` holds
`assert_config_rejects`, and the behavioural fixtures live in
`tests/steps/fixture_setup.py`. Each test module therefore builds the package
tree it needs, keeping a module's preconditions visible in that module.

### Behavioural tests

Behavioural tests drive the CLI end to end through `pytest-bdd`, whose
scenarios live in `tests/features/architecture_check.feature` and whose steps
live in `tests/steps/test_architecture_check_steps.py`. The feature file holds
an outline over fourteen fixture packages plus thirteen standalone scenarios
covering unclassified subtrees, strict mode, wildcard expansion over an empty
`__all__`, configuration discovery and override, the exit code for an invalid
configuration, shadowed and correctly ordered composition-root prefixes, and
the warn and error modes of `unclassified_modules`.

`tests/steps/test_architecture_check_steps.py:21` registers the feature file
with `scenarios("../features/architecture_check.feature")`, resolved relative
to the steps module because no `bdd_features_base_dir` is configured.

The steps share one pattern. A `given` step with `target_fixture="fixture_ctx"`
builds a temporary package under pytest's `tmp_path`, writes a `pyproject.toml`
beside it, and returns a `FixtureContext` dataclass holding the root, the
config path, and the recorded `CliRun`. The fixture content moved out of the
steps module into `tests/steps/fixture_setup.py`: `write_fixture` maps each
fixture name to a `FixtureVariant` describing the file to write and the barrel
files it needs first, and `write_composition_root_config` in
`tests/steps/shadowed_prefix_fixtures.py` builds the two group orders that the
shadowing scenarios compare. Adding a scenario therefore means adding a
registry entry or a small helper rather than another step function.

Every `when` step calls `hecate.cli.main` in-process and captures output with
`capsys`. Nothing is shelled out, so the scenarios exercise the real argument
parser, the real configuration loader, and the real checker, and a failure
points at a Python frame rather than at a subprocess log.

Run the behavioural layer on its own with:

```shell
uv run pytest tests/steps -v
```

### Literal import examples

The [documentation style guide](documentation-style-guide.md) requires a unique
`<!-- tested-example: <identifier> -->` marker immediately before each fenced
example in the [users' guide](users-guide.md). Keep the identifier stable when
editing an example.

The shared loader in `tests/steps/documented_examples.py` checks the literal
dynamic imports, policy assertions and production obligations sections. For
literal imports it accepts `literal-imports-toml` and `literal-imports-python`.
The CLI tests in `tests/steps/test_literal_imports_cli.py` use the published
setting. The scenario in `tests/features/literal_imports_guide.feature` uses
both examples through `tests/steps/test_literal_imports_guide_steps.py`.
`tests/steps/test_documented_examples.py` checks malformed fences and
identifiers. [Issue 219](https://github.com/leynos/hecate/issues/219) tracks
coverage of the remaining sections.

The policy assertions section holds `policy-assertions-toml`,
`policy-assertions-output` and `policy-assertions-ci`. The scenarios in
`tests/features/policy_assertions_guide.feature` run the published policy and
compare the published failure line with the real one.
`tests/features/obligations_guide.feature` does the same for the
`obligations-python`, `obligations-toml` and `obligations-output` examples.

Keep specific binding regressions in `tests/test_literal_imports.py` and
generated ordering and mutation cases in `tests/test_literal_binding_order.py`.
Run `make test` to exercise these contracts after editing the examples.

### Property tests

Property tests cover the rules that must hold across an open-ended input space,
where a list of examples would only sample the space. Three modules use
Hypothesis:

`tests/test_properties.py` holds seven properties plus two example-based tests.
The properties are:

1. `test_compute_module_name_round_trips_package_relative_paths` — a generated
   package-relative path round-trips through `compute_module_name`.
2. `test_relative_import_base_is_consistent` — the resolved base is never
   deeper than the module and is always a prefix of it, for every generated
   level and package-init flag.
3. `test_group_classification_is_first_match_deterministic` — overlapping group
   prefixes classify to the first configured match.
4. `test_shadowed_prefix_records_match_first_group_classification` — every
   prefix the shadowing rule reports is genuinely unreachable, because an
   earlier group contains it and would classify first.
5. `test_unshadowed_prefixes_with_unique_owners_keep_their_classification` —
   refining the rule must not reject a policy whose prefixes remain reachable.
6. `test_duplicate_imports_do_not_create_duplicate_identities` — repeated
   imports collapse to one `ArchitectureViolation.identity()`.
7. `test_all_sequence_evaluation_matches_a_reference_fold` — the `__all__`
   evaluator agrees with an independent reference fold over a generated
   sequence of literal, augmented, unknown, and conditional operations.

The two example-based tests cover origin-index idempotence for an unchanged
package and agreement between the text and JSON renderings on violation
identity.

`tests/test_origin_properties.py` holds four properties over generated
re-export chains, including determinism, cycle safety, and agreement with a
reference fold for both origins and wildcard visibility.
`tests/test_origin_totality.py` holds two properties asserting that every
in-scope edge receives exactly one documented outcome, and that outcomes stay
inside the documented state and severity sets.

The reference folds in these modules are written to be independent of the
implementation under test. The `__all__` fold in `test_properties.py` restates
the replacement, extension, and unknowability rules directly rather than
calling into `all_sequence.py`; the chain folds in `test_origin_properties.py`
restate which links supply a name. An implementation bug and a reference-fold
bug that agree would still pass, which is why the example-based tests remain
alongside the properties rather than being replaced by them.

Run the property layer on its own with:

```shell
uv run pytest tests/test_properties.py tests/test_origin_properties.py \
  tests/test_origin_totality.py -v
```

### CrossHair contracts

CrossHair explores reachable paths through a function symbolically, which
answers a question Hypothesis cannot: whether **every** reachable path
satisfies a contract, rather than whether sampled inputs do. It is applied only
where that question is tractable and worth the cost.

The recipe is fixed in the `crosshair` Make target:

```shell
uv run crosshair check hecate/policy.py hecate/diagnostics.py --analysis_kind=asserts
```

Three properties of that recipe matter, and one exclusion:

- **Scope is two pure modules.** `hecate/policy.py` holds group matching,
  allow-list evaluation, ignore matching, severity selection, and the shadowed
  prefix rule; `hecate/diagnostics.py` holds the diagnostic dataclasses and
  their JSON payloads. Both are pure functions over validated in-memory values.
  The module pass's traversal in `module_coverage.py` is deliberately outside
  that pair: it reads the policy's mode and mutates a report, so it stays a
  named-example target rather than a symbolic one.
- **Analysis kind is `asserts`.** CrossHair checks the module's own `assert`
  statements rather than a separate contract syntax. Those files carry
  preconditions in that form: `module_prefix_contains` in `policy.py` asserts
  its prefix and module are non-empty, `group_allowed_by_list` asserts the
  imported group is non-empty, and `diagnostic_identity_to_dict` in
  `diagnostics.py` asserts a non-empty rule id, importer, and imported target,
  plus a non-negative line number. The same discipline applies in the other
  modules, where the assertions are outside CrossHair's scope but still guard
  the analysis.
- **There is no explicit analysis budget or timeout.** The recipe passes no
  `--per_condition_timeout`, `--per_path_timeout`, or `--report_all`, so
  CrossHair applies its own defaults.

Filesystem, `ast.parse`, TOML parsing, and CLI code are excluded, because a
symbolic search cannot reason about them usefully and would spend its budget on
unreachable paths.

CrossHair is **not** part of `make test`, **not** part of `make all`, and
**not** run by any workflow in `.github/workflows/`. It is a manual check, run
for changes to the two pure helpers it covers:

```shell
make crosshair
```

Because the target is manual, the discipline it relies on is that new helper
logic in those two modules is kept pure and carries its preconditions as
assertions. Logic that reads the filesystem, parses a tree, or parses TOML
belongs in another module, where CrossHair is not expected to reach it.

### Workflow contract tests

Hecate's CI wiring is configuration rather than code, so two contract suites
pin the shape it must uphold. Both fail a pull request when the wiring drifts,
rather than letting the breakage surface only in a scheduled or post-merge run.

#### Coverage workflow contract

`make test-workflow-contracts` runs `cv005-contracts check`, the shared
contract library in `leynos/shared-actions`, from the full commit named by
`CV005_CONTRACTS_REF` in the Makefile; `make test` and `make all` depend on it
and CI runs it in its own step. It needs `uv`, which fetches the Python 3.13
the library runs under, and `.github/cv005.toml` holds the repository's
parameters. A fix to a rule reaches this repository as a pin bump. The
local-validation guide and
[ADR 002](adrs/adr-0002-adopt-the-shared-cv005-contract-library.md) record the
rules and the decision, and `tests/workflow_contracts/test_cv005_wiring.py`
holds the local wiring.

Both coverage lanes set up Python 3.14 with `actions/setup-python`, inside the
project's `requires-python` (`>=3.14`). generate-coverage chooses its
interpreter from its `python-version` input, then `UV_PYTHON`, then
`.python-version`, then the `python3` on `PATH`, which is the most recent
`setup-python` step before the call in its job; `uv sync` refuses an
interpreter outside `requires-python`.
`tests/workflow_contracts/test_coverage_python_version.py`, with its reader in
`tests/workflow_contracts/coverage_python_sources.py`, requires every
generate-coverage call in the pull-request lane and the publisher to declare at
least one of those sources, every declared source to name the same version,
that version to be inside `requires-python`, and both lanes to measure on that
one version. A `setup-python` step guarded by `if:` or allowed to fail with
`continue-on-error` declares nothing. The ratchet baseline key already carries
the interpreter (`ratchet-baseline-<os>-py<major.minor>-`), so a lane on
another Python would miss its baseline rather than compare against the wrong
one; the contract turns that silent restart into a failure. It uses
`packaging`, a development dependency, and stays a local contract: the shared
CV-005 library holds the interpreter only through an opt-in `UV_PYTHON` pin
that these lanes do not use.

The reader layer has its own tests. `tests/workflow_contracts/loading.py` is
the package's one filesystem boundary, and its `load_workflow` refuses
duplicate keys, non-YAML text, and non-mapping documents.
`tests/workflow_contracts/test_coverage_python_reading.py` covers that
boundary: version-file parsing, an optional file that cannot be read, a wrongly
shaped `jobs` level, and a workflow the strict loader refuses. The
version-resolution rules are then applied to synthetic workflows across 252
source combinations in `test_coverage_python_version.py`, so the rules are
tested far beyond the two workflows this repository happens to contain.

#### Mutation-testing workflow contract

`tests/test_workflow_contract.py` pins the shape of
`.github/workflows/mutation-testing.yml`, the thin caller described under
[Mutation testing](#mutation-testing). Run it directly with:

```shell
uv run pytest tests/test_workflow_contract.py -v
```

It asserts:

- the `uses:` reference targets
  `leynos/shared-actions/.github/workflows/mutation-mutmut.yml` and pins it
  with a full 40-character lowercase commit SHA. The pattern checks the _shape_
  of the ref and never its value, so Dependabot can bump the pin without a
  matching test edit, as [CONTRIBUTING.md](../CONTRIBUTING.md) requires;
- the `with:` block is exactly
  `{"paths": "hecate/", "module-prefix-strip": "", "python-version": "3.14"}`,
  by dictionary equality, so a dropped input or an added one fails;
- the job's permissions are exactly `{"contents": "read", "id-token": "write"}`
  and the workflow-level default is `permissions: {}`, so a widened token scope
  fails;
- `concurrency` is a mapping whose `group` is
  `mutation-testing-${{ github.ref }}` and whose `cancel-in-progress` is the
  boolean `False`, so a run in progress is never cancelled; and
- the triggers keep `schedule` as exactly `[{"cron": "50 6 * * *"}]` and keep a
  plain `workflow_dispatch` with no `inputs`.

The module skips itself at import time when the workflow file is absent:

```python
pytestmark = pytest.mark.skipif(
    not WORKFLOW_PATH.exists(),
    reason=("workflow file not present in this working copy (for example "
            "inside mutmut's mutants/ sandbox, which does not copy .github/)"),
)
```

That guard exists because mutmut runs the suite inside a `mutants/` working
copy that does not include `.github/`, so the contract test would otherwise
fail the baseline before any mutant ran.
`tests/workflow_contracts/test_coverage_python_version.py` carries an
equivalent guard for the tests that read this repository's own workflows.

The contract deliberately does not check everything. Two gaps are worth knowing
when extending the workflow:

- **No trigger is asserted absent.** Adding `pull_request`, `push`, or
  `workflow_call` to the caller would pass, because only `schedule` and
  `workflow_dispatch` are checked.
- **No concurrency field beyond the two named ones is checked**, and a
  job-level `concurrency:` block on the mutation job would pass. Job-level
  concurrency would be a real behavioural change, so it is a review
  responsibility rather than a tested one.

Neither gap affects mutant generation or mutant killing, so a passing contract
test is evidence of configuration compatibility only. It says nothing about
whether any mutants were produced or killed.

#### Bumping a shared-actions pin

A pin bump is Dependabot's job, and it needs no test edit:

1. update the SHA in the caller workflow's `uses:` line, which Dependabot does
   automatically;
2. rerun `uv run pytest tests/test_workflow_contract.py -v`.

No hard-coded SHA constant exists to change, because the contract matches the
ref's shape rather than its value. The same applies to the other shared-actions
pins: `generate-coverage`, `install-mdtablefix`, and
`upload-codescene-coverage` are referenced by commit SHA and grouped into a
single Dependabot pull request by `.github/dependabot.yml`.

### Mutation testing

Mutation testing asks a question the other layers cannot: given a plausible
defect in the production code, would the suite notice? It sits beside the test
layers rather than above them, because it audits the suite rather than
generating inputs for the product.

Hecate runs scheduled, informational mutation testing through a thin caller
workflow,
[`.github/workflows/mutation-testing.yml`](../.github/workflows/mutation-testing.yml),
which delegates to the shared reusable workflow
`leynos/shared-actions/.github/workflows/mutation-mutmut.yml`. The heavy
lifting — running `mutmut` and summarizing survivors — lives in
`shared-actions`; this repository carries only declarative configuration.

**The run is informational only and never gates a pull request.** Survivors are
reported through the job summary and downloadable artefacts so they can be
triaged into tests, not enforced as a blocking check. The workflow runs in two
modes:

- a **daily schedule** at 06:50 UTC fires a change-scoped run that mutates only
  the source files touched within the detection window, so quiet days are cheap
  no-ops that finish in seconds; and
- a **manual dispatch** bypasses the change-detection guard and mutates the
  whole package. Selecting a branch in the Actions "Run workflow" control
  exercises a feature branch.

The caller passes three configuration inputs, each carrying intent:

- `paths` — the change-detection root (`hecate/`) that decides whether a
  scheduled run has anything to mutate, bounding the scheduled run to real
  source changes;
- `module-prefix-strip` — left empty, because Hecate uses a flat package layout
  with no import prefix to strip when mapping changed files to modules; the
  shared workflow's default of `src/` would mistranslate every path; and
- `python-version` — the interpreter (`3.14`) the mutation run uses, matching
  the project's `requires-python` and the CI test baseline so results are
  comparable.

Mutation targets and test selection are configured in `[tool.mutmut]` in
`pyproject.toml`:

```toml
[tool.mutmut]
source_paths = ["hecate/"]
pytest_add_cli_args_test_selection = ["tests/"]
```

_Code block 1: The `[tool.mutmut]` settings in `pyproject.toml`._

`mutmut` is injected at run time by the shared workflow through
`uv run --with`, so it is deliberately **not** a dependency in the `dev` group
and **not** a local `Makefile` target. There is no `make mutation` and no local
mutmut procedure: adding one would duplicate the shared workflow's pinning and
result parsing, and would invite local runs against a different mutmut version
than the one the results parser was validated against.

For execution details, input semantics, and how to read the survivor table, see
the caller guide in
[`shared-actions` `docs/mutation-mutmut-workflow.md`](https://github.com/leynos/shared-actions/blob/main/docs/mutation-mutmut-workflow.md)[^1].

Two consequences of the sandbox are worth knowing before investigating a
failure. First, mutmut runs the suite inside a `mutants/` working copy that
does not copy `.github/`, which is why `tests/test_workflow_contract.py` and
the repository-reading tests in
`tests/workflow_contracts/test_coverage_python_version.py` skip themselves when
that directory is absent. The synthetic reader tests in that module build their
own workflow documents and stay active, so the version-resolution rules are
still exercised inside the sandbox. Second, a "no tests" survivor means mutmut
found no covering test at all, which is a coverage gap rather than an assertion
gap; those are the most actionable entries in the report.

## Local development workflow

### Prerequisites

- **Python 3.14 or later.** The project declares `requires-python = ">=3.14"`,
  and `uv` will fetch a suitable interpreter if none is installed.
- **`uv`**, which owns the virtual environment, the test suite, and every
  Python tool invocation.
- **GNU Make**, which drives every gate.
- **`makeutil`**, the pinned Makefile parser used by the Makefile contract
  tests. `make test` verifies that it is on `PATH` before running the suite,
  and the bootstrap instructions are in [Linting](#linting) below.

Several gates also need external tools that `make build` does **not** install.
For the local ones the `Makefile` checks `PATH` and fails with a clear message
when a tool is missing:

| Tool                   | Used by                                  | Checked by the Makefile      |
| ---------------------- | ---------------------------------------- | ---------------------------- |
| `mdtablefix`           | `make fmt`, `make check-fmt`             | yes                          |
| `markdownlint-cli2`    | `make fmt`, `make markdownlint`          | yes                          |
| `nixie`                | `make nixie`                             | yes                          |
| `typos-config-builder` | `make spelling`                          | no, pinned via `uv tool run` |
| `mbake`                | CI's `mbake validate Makefile` step only | not used locally             |

_Table 3: External tools not installed by `make build`._

`mdtablefix` must be version 0.6.1 or later, because both formatting modes use
`--git` and `--include-untracked`. `make spelling` does not require a `typos` or
`typos-config-builder` installation at all: the target runs
`uv tool run typos-config-builder` at the release in
`TYPOS_CONFIG_BUILDER_VERSION` under **Python 3.14**, so the version in the
`Makefile` is the version that runs.

The Python-version split across the tooling is deliberate. The project and both
coverage lanes use **Python 3.14**, matching `requires-python`. The shared
CV-005 contract library runs under **Python 3.13**, pinned in the `Makefile`,
because it is a separately versioned package with its own floor. The spelling
gate runs under **Python 3.14**. Pylint runs on managed **PyPy 3.12**, and
Skylos runs under **Python 3.14** so that its own runtime AST can parse the
project's newer syntax. A version change in one of these lanes therefore does
not imply a change in the others.

### Building

```shell
make build
```

`build` runs `scripts/uv_gate.py prepare --group dev`, which syncs the locked
dev environment offline from uv's global cache and goes online once only when
uv proves a file is missing. No separate install step is needed before any
other target: every gate that needs the environment depends on `build` itself.

`--locked` is deliberate. Without it `uv` re-resolves when `pyproject.toml` and
`uv.lock` disagree and installs whatever it resolves, which is how a committed
change can install a Ruff nobody reviewed. With it, that case exits non-zero
and names `uv lock`; regenerating the lock is then an explicit commit whose
diff can be read. `tests/ruff_policy_contract/test_provenance.py` holds both
halves of that contract: the build goal must route through the gate that passes
the flag, and the version the lock pins must be the version the virtualenv
imports. The `--locked` check in
`tests/ruff_policy_contract/test_locked_build.py` runs its throwaway project
under an isolated `UV_PROJECT_ENVIRONMENT`, so the demonstration never touches
the repository's own environment.

### Iterating

The recommended loop is:

1. `make build`, once, after changing dependencies.
2. Run the focused tests for the area being changed (see below).
3. `make fmt` to apply Python formatting, import sorting, and Markdown
   rewriting.
4. Run the gates from [Commit gates and CI](#commit-gates-and-ci) before
   committing.

`make fmt` does more than the name suggests. It runs `ruff format`, then
`ruff check --select I --fix` to sort imports, then `mdtablefix --in-place`
over the Git-tracked Markdown files plus untracked files Git does not ignore,
then `markdownlint-cli2 --fix`. A Markdown-only change therefore still needs
both `make fmt` and `make check-fmt`, and `make check-fmt` is what CI enforces.

Focused selections keep the loop fast. The full suite runs under
`pytest -n auto`, so a focused run is usually a matter of naming the files
already being changed:

```shell
uv run pytest tests/test_policy.py -v
uv run pytest tests/test_checker.py tests/test_output.py -v
uv run pytest tests/steps -v
uv run pytest tests/test_properties.py -v
```

### Test configuration

Pytest configuration is deliberately small. `[tool.pytest.ini_options]` in
`pyproject.toml` sets exactly one option:

```toml
[tool.pytest.ini_options]
# Tests automatically killed after seconds elapsed
timeout = 30
```

_Code block 2: The complete pytest configuration._

The 30-second timeout comes from `pytest-timeout` and applies per test. One
test raises it: `test_configured_pylint_fails_on_an_unparsable_module` in
`tests/test_pylint_tier_contract.py` carries `@pytest.mark.timeout(620)` and a
`skipif` guard for a missing `uv` or `make`, because it drives a real Pylint
run.

There is no `addopts`, no `testpaths`, no `markers` list, and no
`bdd_features_base_dir`. Parallelism comes from the Makefile instead:
`PYTEST_XDIST_WORKERS ?= auto` feeds `-n $(PYTEST_XDIST_WORKERS)` in the `test`
target, so `make test` parallelizes across all cores while a bare
`uv run pytest` stays serial and predictable. The pull-request coverage lane
overrides this to serial by passing `pytest-workers: ''`.

New functionality, bug fixes, and modifications to existing functionality each
have their own required order of work in [AGENTS.md](../AGENTS.md).

## Commit gates and CI

Every gate below except the distribution check has a local command. CI runs the
same commands for the same effect, with the exceptions noted, so a local pass
is strong evidence of a green Continuous Integration (CI) run.

| Gate                         | Local command                     | CI                                                 |
| ---------------------------- | --------------------------------- | -------------------------------------------------- |
| Python formatting            | `make check-fmt`                  | yes, `make check-fmt`                              |
| Ruff, Pylint, Skylos         | `make lint`                       | yes, `make lint`                                   |
| Type checking                | `make typecheck`                  | yes, `make typecheck`                              |
| Tests                        | `make test`                       | PR: `generate-coverage`; main: `coverage-main.yml` |
| Distribution build & install | `make build-release` (build only) | yes, the `wheel-build` job in `ci.yml`             |
| Markdown formatting          | `make check-fmt`                  | yes, after `install-mdtablefix`                    |
| Markdown lint                | `make markdownlint`               | yes, `markdownlint-cli2-action`                    |
| Spelling                     | `make spelling`                   | yes, `make spelling`                               |
| Coverage contracts (CV-005)  | `make test-workflow-contracts`    | yes, its own step                                  |
| Mermaid validation           | `make nixie`                      | **no**                                             |
| CrossHair contracts          | `make crosshair`                  | **no**                                             |
| Makefile validation          | _(none)_                          | yes, `mbake validate Makefile`                     |
| Mutation testing             | _(none)_                          | scheduled/manual, informational                    |

_Table 4: Commit gates, local commands, and whether CI runs them._

### Python gates

- **`make check-fmt`** verifies Python formatting with `ruff format --check`
  and Markdown formatting with `mdtablefix --check`.
- **`make lint`** runs `make lint-python`, `make skylos`, the duplication gate,
  `interrogate`, `yamllint` and `actionlint`. `lint-python` runs `ruff check`
  and then Pylint 4.0.9 on managed PyPy 3.12. `skylos` runs the installed
  `df12-skylos` command under Python 3.14 against the roots in
  `[tool.df12_skylos]` (`hecate`), excluding `tests`, in strict dead-code gate
  mode with uploads and provenance disabled. CI runs the same `make lint`
  target, so an unexplained Skylos finding blocks both local commits and pull
  requests.
- **`make typecheck`** runs `ty check hecate tests`, and that is the
  typechecking gate. `pyright` is installed in the `dev` group but is **not**
  the gate and is not run by any target or workflow.
- **`make test`** depends on `build`, `pytest`, `makeutil`, and
  `test-workflow-contracts`, then runs `pytest -v -n auto`.

`make all` is the aggregate target:
`all: build check-fmt lint typecheck test spelling test-workflow-contracts`. It
deliberately **excludes** CrossHair, Markdown lint, and Mermaid validation.
CrossHair is a manual, budget-free symbolic search; Markdown lint runs in CI
through the upstream action; and Mermaid validation needs `nixie`, an external
tool CI does not install.

Coverage is the one gate that does not run `make test` in CI. The pull-request
lane calls the shared `generate-coverage` composite action, which sets up
Python, installs the dependencies, runs the whole suite under Slipcover with
branch coverage, applies the ratchet against the baseline written by `main`,
and uploads no artefact. Pushes to `main` run `coverage-main.yml` instead,
which regenerates the measurement, advances the ratchet, and uploads to
CodeScene in explicit `mode: upload`. The pull-request step is guarded to
`github.event_name == 'pull_request'`, so a push to `main` does not duplicate
the suite or race the baseline save.

### Linting

Run the complete local lint gate with:

```shell
make lint
```

Skylos runs through the installed `df12-skylos` command from df12-python-lints,
provisioned at the commit in `DF12_PYTHON_LINTS_SHA`; its `skylos` extra
carries the one Skylos pin. The tool environment runs Python 3.14 because
Skylos parses source using its own runtime AST; the pinned runtime prevents
phantom findings when the project uses newer Python syntax. The command reads
the production roots from `[tool.df12_skylos]` and the exclusions from
`[tool.skylos]`. The scan is limited to dead-code analysis and neither uploads
code nor collects provenance. CI also runs the shared-actions `df12-skylos`
action.

Treat each finding as dead code until a runtime caller has been verified.
Remove genuine dead code. When static analysis cannot see an intentional
runtime reference, prefer a narrow, typed entry point in `pyproject.toml`:

```toml
[[tool.skylos.dead_code.entrypoints]]
type = "method"
full_name = ["hecate.module.Class.method"]
reason = "Verified runtime caller."
```

_Code block 3: A typed Skylos dead-code entry point._

The entry point's fully qualified name and type must identify only the verified
runtime boundary. Use `[tool.skylos.whitelist.documented]` only when no entry
point can describe that boundary. Add a named exception with:

```shell
make skylos-allow SYMBOL=handler REASON="Loaded by plugin registry"
```

_Code block 4: Adding a named Skylos exception._

The target requires both values to contain at least one non-whitespace
character. Use `SYMBOL`, not `NAME`: Windows Subsystem for Linux injects `NAME`
with the hostname. `df12-skylos allow` records the reason in Skylos's
documented allow list. Do not add broad exceptions or baselines; retain the
verified runtime caller's evidence in the reviewing change and remove an
exception when its runtime boundary no longer exists. The command holds an
ignored repository-local `.pyproject.toml.df12.lock` while it updates the allow
list, so concurrent contributors cannot interleave its read-modify-write
operation.

The Makefile contracts are parsed by the pinned `makeutil` executable in
`tests/test_makeutil_ci_contract.py`. `make test` verifies that the parser is
available before running the test suite. CI installs the same released Makeutil
version, 0.1.2, with the shared `install-makeutil` action and never compiles
it. To bootstrap that parser locally: Release 0.1.2 publishes raw Linux
binaries only, `makeutil-x86_64-unknown-linux-musl` and
`makeutil-aarch64-unknown-linux-musl`, each with a `.sha256` file, and no macOS
or Windows builds. On Linux, download the binary for your architecture from
<https://github.com/leynos/makeutil/releases/tag/v0.1.2>, check it against its
`.sha256` file, save it as `makeutil` on `PATH` and make it executable. On
macOS or Windows, run the full suite in a Linux environment such as WSL or a
container. Then run `make test`.

### Ruff preview policy

`preview = true` stays on in `[tool.ruff]`, but preview rules are adopted one
code at a time instead of through the prefix selectors.
`[tool.ruff.lint].explicit-preview-rules = true` makes Ruff ignore every
preview rule whose exact code is not named in `select` or `extend-select`.
Without it a selector such as `D` or `RUF` acquires whatever preview rules a
future Ruff release adds to that prefix, so a dependency bump could change what
the gate enforces without a line of this repository moving. Issue #140 records
the failure that motivated the switch.

Each reviewed preview code is named in `extend-select` beside the linter it
belongs to. Adopting a rule means adding one line with its rationale; dropping
one is a deliberate policy edit. Do not put a prefix in that list and do not
widen a selector to pick up a new preview rule.

The set Ruff actually resolves is recorded in
`tests/ruff_policy_contract/enabled_rules.txt`, and
`tests/ruff_policy_contract/test_inventory.py` compares the two in both
directions, so an unlisted addition fails as loudly as a check that quietly
stopped running. When a configuration edit or a Ruff upgrade is meant to move
the set, print the new resolution and review every line that moved:

```shell
uv run python -m ruff check --show-settings hecate/checker.py
```

_Code block 6: Recording the resolved Ruff rule set._

The inventory is generated data, but a reviewed artefact: copy the codes in the
order that command prints them and keep its `# ruff-version:` header in step
with the binary that produced it. One row describes the whole tree because one
configuration governs it; a `pyproject.toml` with `[tool.ruff]`, a `ruff.toml`,
or a `.ruff.toml` in any subdirectory would re-root Ruff for the files beneath
it and make the row a lie for those files, so the contract fails if one appears.
`tests/ruff_policy_contract/test_preview_adoption.py` rounds this out by
running a throwaway project under this repository's configuration: a preview
rule outside the list stays silent, and an adopted one flags.

### Suppressing a Ruff diagnostic

Write the suppression on the line Ruff reports, name the codes it covers, and
say why it is safe:

```python
import subprocess  # ruff: ignore[S404]  # Runs the pinned Ruff, never user input.
```

_Code block 7: A suppression naming its code and stating why it is safe._

The comment is checked, not merely permitted. Three rules apply.

**Name the codes.** `# ruff: ignore[]`, a bare `# noqa`, and
`# ruff: file-ignore[]` hide everything the line or file grows, including
diagnostics nobody has reviewed, so a comment naming no code is refused.
Several codes go between the brackets, separated by commas:
`# ruff: ignore[S603, S607]`.

**Write a rationale after a second `#`.** A suppression with no reason is
indistinguishable from one nobody thought about. A run of punctuation is not a
reason; the contract wants a letter or a digit in the text.

**Use the canonical spelling.** Ruff matches the prefix, the directive name and
the codes case-sensitively, so `# RUFF: ignore[S404]` and
`# ruff: ignore[s404]` both suppress nothing while looking like policy. Write
`ruff` and `ignore` in lower case and codes in upper case.

`ignore` covers its own line. `file-ignore` and `disable` cover more than one,
so a security code (`S404`, `S603`, `S607`) in either is refused: the review
that justified the comment covered one call site, and the form extends it to a
region. Put `ruff: ignore[...]` on each reviewed call site instead. `enable`
closes a region and carries no rationale of its own — the reason on its
`disable` is the reason for both.

A suppression may share its line with another tool's directive. A coverage
pragma goes after the policy comment and its reason, and both survive:

```python
slow_call()  # ruff: ignore[S603]  # Vector is a literal.  # pragma: no cover
```

_Code block 8: A policy comment sharing its line with a coverage pragma._

The convention lives in `tests/ruff_policy_contract/`, which reads every
project-owned module the lint gate checks, so `make test` fails on a
suppression that breaks it. `scripts/uv_gate.py` is excluded because it is
copied byte for byte from shared-actions, so its comments belong upstream.
`test_reading_suppressions.py` holds the named cases and
`test_suppression_properties.py` states the same rules over generated comments.

### Ruff policy contract layer

`tests/ruff_policy_contract/` is a package rather than one module because its
contract does three jobs that must not share an implementation: read, judge,
and scan. `reading.py` is the filesystem and process boundary. It reads the
configuration, runs the pinned binary for its version and resolved settings,
and hands text to everything else. `inventory.py` reads the committed
`enabled_rules.txt` and the resolution Ruff reports now, so the two directions
of the inventory contract use different readers. `provenance.py` reads
`uv.lock` and the recipe `make build` runs, pinning the binary the inventory
describes. `discovery.py` lists every tracked Python file for the
nested-configuration check and reports the directories that hold a nearer Ruff
configuration. The suppression scan takes its file list from Ruff's own
`--show-files` output for the lint targets instead, so a module excluded from
the lint targets can appear in one set and not the other. `suppressions.py`
tokenizes Python source and returns the suppression records it finds, so a `#`
inside a string literal is never read as policy. `convention.py` judges those
records and performs no file I/O. `reporting.py` applies that judgement to
literal text, and `ruff_run.py` runs the pinned binary over a literal fixture
module and reads its report.

The suppression judgement is pure for a reason. The repository scan in
`test_suppressions.py` reads the tree, while the named cases and property tests
feed literal text through the same `suppressions.py` reader and the same
`convention.violations` judgement. A fixture that agreed with a copy of the
policy would prove only that the copy works, so there is no copy for it to
agree with. The scan covers every project-owned module the gate checks; the
vendored `scripts/uv_gate.py` is the one exclusion, because it is copied byte
for byte from shared-actions and a local edit would be reverted by the next
copy.

### Markdown formatting and lint

`make fmt` rewrites the Markdown files Git tracks, plus untracked files it does
not ignore, with `mdtablefix --in-place`, then runs `markdownlint-cli2 --fix`.
`make check-fmt` runs `mdtablefix --check` over the same selection with the
same rewrite flags (`MDTABLEFIX_SELECT` and `MDTABLEFIX_RULES` in the
`Makefile`). `make markdownlint` lints the Markdown files selected by the glob
and the ignore rules in `.markdownlint-cli2.jsonc`. Both `mdtablefix` (0.6.1 or
later) and `markdownlint-cli2` must be on `PATH`. CI installs `mdtablefix`
0.6.1 through the shared `install-mdtablefix` action and lints through the
pinned `markdownlint-cli2-action`. `.markdownlint-cli2.jsonc` holds the rules,
the ignores and `"gitignore": true`.

### Spelling and new documents

`make spelling` runs the pinned `typos-config-builder gate`, which regenerates
`typos.toml` from the shared en-GB-oxendict dictionary and `typos.local.toml`,
then checks the Git-tracked Markdown files and the shared phrase corrections.

The gate enumerates the Git index, so **only Git-tracked Markdown is checked**.
A new document is invisible to `make spelling` until it is staged, which means
a spelling failure can appear for the first time during a commit gate on a file
that passed every earlier run. Stage new documents before running the gate:

```shell
git add docs/new-document.md
make spelling
```

Project-specific terminology belongs in `typos.local.toml`, which supplies the
narrow repository-specific policy merged over the estate-wide base. That file
already records `Astroid`, `Flavored`, and `artifact` as accepted words, and it
must not weaken the shared dictionary. `typos.toml` is generated and carries a
"do not edit by hand" header; regenerate it with `make spelling` rather than
editing it.

### Mermaid diagrams

`make nixie` validates every Mermaid diagram in the tracked Markdown by running
the external `nixie` tool with `--no-sandbox`. It is not part of `make all` and
not run by CI, so it must be run deliberately when a diagram is added or
changed. `nixie` must be on `PATH`; the target fails with a clear message when
it is not.

### Commit messages and atomicity

Commit-message format, subject-line limits, body wrapping, and the
atomic-commit rules are in [AGENTS.md](../AGENTS.md) and are not restated here.

## Publishing a release

Hecate publishes to PyPI as `hecate-enforce` and attaches the same bytes to the
tag's GitHub Release. The design is recorded in
[ADR 004](adrs/adr-0004-attested-reconciled-release-pipeline.md); this section
is the operator's view.

### Cutting a release

1. Set `version` in `pyproject.toml` to the release version, and update
   `docs/migration-hecate.md` with the user-facing changes. The tag and the
   manifest must match exactly: `v0.2.0` matches `0.2.0`, and a pre-release
   such as `v0.2.0b1` matches `0.2.0b1`. Use the normalized PEP 440 spelling:
   Hatchling writes that form into the archives' metadata, and the archive
   check compares that text with the manifest.
2. Run `uv lock` so `uv.lock` records the same version, and commit both files.
3. Merge to `main` and wait for the pull request's checks to pass.
4. Tag the merge commit and push the tag:

   ```shell
   git tag v0.2.0
   git push origin v0.2.0
   ```

The tag push starts `release.yml`. Nothing else is needed for a first release
once the repository settings below exist.

### What the workflow does

Six jobs run in dependency order, each with only the permissions it needs.
`check-version` and `build-wheels` start together, so the build lane never
queues behind the version check; `attest` waits for both.

- `check-version` compares the tag with `pyproject.toml` and reports whether
  the version is a pre-release.
- `build-wheels` runs the `pure-python-wheel` composite action, which builds
  the sdist and then the wheel from it with `uv build` and uploads both as
  `wheels-pure`.
- `attest` collects every wheel and exactly one sdist, fails on a missing,
  empty, or unexpected file, and attests them with
  `actions/attest-build-provenance`. It stages the Sigstore bundle as
  `hecate-enforce-<tag>.sigstore.json` and hands the files and bundle on as
  `release-dist`.
- `draft-release` creates the tag's GitHub Release as a draft, or reuses an
  existing one, and snapshots its assets.
- `publish-pypi` runs in the `pypi` environment, reads PyPI's Simple index,
  and uploads only the filenames PyPI does not already list, with
  `skip-existing: true`. It holds no GitHub token.
- `publish-release` reads the index again, polling until it lists every name
  this run built, then uploads only the assets the draft lacks, verifies that
  every name has the same SHA-256 on PyPI and on GitHub, and finally un-drafts
  the release with the pre-release flag when the version check asked for one.
  The initial read polls for the same reason the final one does: staging from a
  listing that predates `publish-pypi`'s upload would copy this run's rebuild
  into the release, and GitHub never overwrites an asset.

The bundle is named after the tag alone, so a re-run meets the name the release
already holds. It is attached only when every artefact's canonical bytes are
the ones this run built; a re-run that rebuilt different bytes withholds it,
because the attestation would otherwise describe bytes the release does not
ship. The run's attestation still reaches the repository's attestation store. A
release is never published without a bundle, though, and the check reads the
bundle's subjects: every digest the release ships must be one the bundle
attests. If the release lacks the bundle, or holds one that covers only part of
what it ships, the check fails and the release stays a draft. The bundle is
also authenticated with `gh attestation verify` before the release becomes
visible, so a file that names the right digests without a signature over them
is refused.

Recovery is to give the release a single attested build, which is only possible
while PyPI holds one build of the version. When one run built every shipped
file, attach that run's bundle and re-run. When PyPI lacks files the original
run built, upload them from that run's `release-dist` artefact before another
run uploads its own; PyPI accepts new filenames for an existing version, so
every shipped digest then belongs to that run and its bundle covers the
release. Once a re-run has uploaded its own file under a new name, the version
holds two builds and no bundle can attest all of it -- PyPI refuses a filename
it has already accepted, even after the file is deleted -- so delete the draft
and publish a new version.

Every step that reads PyPI or the GitHub Release says what it did.
`scripts/release_report.sh`, which those steps source, writes one row per PyPI
index read to the job summary: job, attempt, HTTP status class, outcome, and
elapsed seconds. It also emits one structured record per step outcome, with the
run's correlation, `GITHUB_RUN_ID` and `GITHUB_RUN_ATTEMPT`, as a field. Every
diagnostic line those steps print carries the same correlation, and the
reconciliation scripts append it to their notices and errors, so a log line can
be tied to exactly one run attempt. The labels are bounded: no filename, URL,
or release body appears in a record. The design rationale is in
[ADR 004](adrs/adr-0004-attested-reconciled-release-pipeline.md#observability-of-a-release-run).

### Re-running a release

Re-running the release workflow is safe once every file of the version comes
from one build: use **Re-run all jobs** on the failed run, or
`gh run rerun <run-id>`, so the new attempt runs against the same tag. If an
earlier attempt uploaded some files to PyPI and then failed, upload that run's
remaining files from its `release-dist` artefact first, and attach its bundle;
a re-run that uploads its own rebuilt files instead would leave the version
holding two builds, and the Release would stay a draft. Pushing that tag again
changes no ref and therefore starts no run; only a tag pushed at a different
commit triggers one. Each filename's canonical bytes are taken from PyPI first,
then from the GitHub Release, then from this run, and each destination is sent
only the names it lacks. A complete second run uploads nothing, adds no second
bundle, and overwrites nothing. If the two destinations already disagree on a
name, `publish-release` fails and the release stays a draft; recovery is
manual, by deleting the offending GitHub Release asset. A PyPI file can be
deleted by its owner, but PyPI never accepts that filename again, so only the
Release side can be brought back into agreement.

PyPI serves its Simple index through a CDN cache, so both index reads in
`publish-release` poll, within a bounded number of attempts, until the listing
shows every name this run built. A cache that is merely behind delays the
release rather than failing it, and a stale first read can never stage a
rebuild under a name PyPI already holds.

### Release scripts

The reconciliation rules live in `scripts/release_policy.py`, and the adapter
that gathers their inputs and carries out their results in
`scripts/release_assets.py`. The interfaces the workflow and its tests share
are:

- `Source` names the destination a filename's canonical bytes come from:
  `PYPI`, `GITHUB`, or `LOCAL` (this run's build), in that precedence order.
- `plan(local, on_pypi, on_github)` is pure: given the names this run built and
  what each destination holds, it returns a `Plan` whose `canonical` mapping
  names each filename's source and whose `pypi_uploads` and `github_uploads`
  sets name only what each side lacks. It performs no I/O, so a test can state
  any combination of holdings directly.
- `State` holds the publish directory and both destinations' listings.
  `State.names()` is the one fallible read of the publish directory: it lists
  and validates the staged names and raises `ReleaseAssetError` for an unsafe
  name or `OSError` when the directory cannot be read. `State.local_digests()`
  is the matching hash query: it returns the SHA-256 of each named staged file
  and raises `OSError` when one cannot be read. `State.plan(names)`,
  `attests_canonical_bytes(state, names)`, and the verification helpers take
  those names as input, and each command reads them once and passes the same
  tuple to every decision it makes. One operation therefore never acts on two
  different listings, and the rest of the module never re-reads the directory
  behind a caller's back.
- `canonical_digest(name, pypi, github, local)` and
  `attests_shipped_bytes(names, pypi, github, local)` are the decisions
  themselves, over the three digest mappings and nothing else. No directory is
  read to answer them, so a test states any combination of digests directly;
  `attests_canonical_bytes()` is only the boundary that hashes the staged files
  and passes the result on.
- `Verification` holds the plain values one complete verification is made from:
  the staged names, the three digest mappings, and the bundle filenames. It
  carries no path and no index or release adapter type, and
  `verification_problems(facts)` is the pure rule over it.
  `verify(state, bundles)` is the boundary: it reads the publish directory
  once, hashes each staged file, reads the attestation directory once through
  `bundle_names()`, and returns the pure rule's answer. It writes nothing.
  `carryover()`, `unattached_bundles()`, and `absent_bundles()` are the same
  shape — plain values in, a decision out — and `stage_pypi()` and
  `stage_github()` are the boundaries that carry out the copies and removals
  their plans chose.
- `unreachable_published_uploads(names, github)` names the staged files a
  published release can never accept, and `stage_pypi()` refuses them before it
  removes or copies anything. `release_is_published(assets)` reads the
  `isDraft` flag from the snapshot `draft-release` hands on, so the refusal
  happens in the job that is about to change PyPI rather than after the upload.

`scripts/release_assets_cli.py` wires those interfaces to the workflow's steps:
`carryover`, `stage-pypi`, `stage-github`, `check-fetched`, `index-expected`,
and `verify`. These three modules, together with `scripts/release_index.py` and
`scripts/release_version.py`, use only the Python standard library and run
under the runner's preinstalled `python3`. That is deliberate: `publish-pypi`
holds the PyPI OpenID Connect credential and must not resolve any third-party
package while it is live. Keep network calls in the workflow's `curl` and `gh`
steps; the scripts only plan for them. The design rationale is in
[ADR 004](adrs/adr-0004-attested-reconciled-release-pipeline.md#stdlib-only-release-scripts).

`scripts/verify_installed_distribution.py` is the pull-request counterpart of
that reconciliation, and it uses the standard library alone for the same
reason. The `wheel-build` job in `ci.yml` builds `dist` with `uv build`,
requires exactly one sdist and exactly one wheel, creates a virtual environment
outside the checkout, and installs the wheel into it. It then runs this script
with `--dist`, `--pyproject`, `--venv`, and the policy fixture at
`tests/fixtures/installed_cli/policy.toml`. The script checks both archives
themselves: the wheel's `METADATA` and the sdist's `PKG-INFO` must name
`hecate-enforce` and declare the version `pyproject.toml` states. Matching is
by exact archive path, so a vendored distribution's metadata cannot stand in.
The script then uses the environment's own interpreter, under `-I`, to check
`importlib.metadata`, `import hecate`, `python -m hecate --help`, and
`hecate --help`, and finishes with `hecate check` against the fixture. A
malformed archive that merely builds therefore fails before a tag could publish
it.

### Release tests

`tests/workflow_contracts/` holds the release's tests. They run the checked-in
step scripts against recording `gh` and `curl` stand-ins and scratch
directories, and pin the workflow's structure:

- `test_release_workflow_contract.py` checks job scopes, the `pypi`
  environment, concurrency, job ordering, pinned action SHAs, checkout
  settings, and the absence of `release-telemetry`.
- `test_workflow_run_scripts.py` scans every `run` script in every workflow and
  composite action for a pasted `${{ }}` expression.
- `test_release_publish_steps.py`, `test_release_github_steps.py`,
  `test_release_reconciliation.py`, and `test_release_rerun.py` execute the
  actual step scripts and assert the reconciliation, digest checks, index
  polling, carried-asset digests, the required bundle, and re-run behaviour.
- `test_release_end_to_end.py` runs the whole job sequence twice, handing each
  job the `dist` directory the previous one uploaded and comparing the bytes
  across every hand-off: the first run publishes every name and un-drafts the
  release, and the second uploads nothing and changes no bytes. One of its
  tests builds the project with the workflow's own `uv build` and follows the
  real sdist and wheel to both destinations, so the names, checksums, and
  metadata the release reconciles are the package's own rather than
  placeholders. Another builds a copy of the project carrying a
  `.venv-coverage` directory, as the coverage job's checkout does, and asserts
  that `uv build` still succeeds and that the sdist holds no virtual
  environment. The module cannot cover the hosted runner's artefact actions,
  Trusted Publishing's OIDC exchange, or the real `gh` API; those need a tag
  run.
- `release_build.py` is the helper for tests that run a real build. Pass
  `uv_build` a directory made by `copy_tracked_project`; it raises `ValueError`
  for the live checkout. The suite runs in parallel, and Hypothesis creates and
  removes directories in the checkout while Hatchling would be walking them.
  The copy holds only files Git tracks, with their current content, so run
  `git add` on a new file before expecting a build test to see it.
  `build_environment` makes a relative `UV_CACHE_DIR`, such as the Makefile's,
  absolute against the test process's working directory, which keeps the cache
  out of the copy, and `git_environment` drops the variables that Git lists as
  belonging to one repository. `built_files` returns the sdist and wheel by
  name. `test_release_build.py` covers the copy, the refusal, and both
  environments, and `test_release_build_property.py` checks the copy and the
  environments over generated trees and settings.
- `test_release_assets.py` and `test_release_property.py` pin the planning,
  digest, and bundle decisions directly, including generated combinations of
  holdings, an interrupted upload completed by the next run, and a rerun that
  changes nothing. Every generated pass also runs `verify`, so the properties
  assert that the names the destinations already disagreed on are exactly the
  ones verification reports, and that agreeing destinations block nothing.
- `test_ci_wheel_build.py` checks the pull-request build's sdist and wheel
  cardinality, the archive metadata (both `PKG-INFO` and `METADATA` name
  `hecate-enforce` and declare `pyproject.toml`'s version), and the
  clean-environment install.

Run them with `uv run pytest tests/workflow_contracts`, or as part of
`make test`. `make test-workflow-contracts` runs only the shared CV-005
contract checker and does not execute these tests.

### Repository settings

Two settings are not in the repository and must exist before the first tag:

- The GitHub `pypi` environment, restricted to tags matching `v*.*.*`.
- A PyPI Trusted Publisher for the `hecate-enforce` project, naming owner
  `leynos`, repository `hecate`, workflow `release.yml`, and environment
  `pypi`. No API token is stored in the repository.

#### Registering the project

A project that does not exist on PyPI yet needs a _pending_ publisher, added at
<https://pypi.org/manage/account/publishing/> with those same five values. PyPI
creates the project on the first successful trusted publish; until then the
project has no page and its Simple index answers `404`. An existing project
adds the publisher under its _Publishing_ settings instead.

A `404` from `https://pypi.org/simple/hecate-enforce/` does not prove that the
name is claimable. The workflow treats it as an empty listing so a first
release can proceed, but the same response can be a transient CDN miss, or
describe a project whose publisher names a different repository, workflow, or
environment. Before the first tag, confirm the name's state in the PyPI web
interface and re-check the publisher tuple; do not treat the workflow's `404`
handling as a collision check or as evidence that the publisher is configured
correctly.

The `hecate-enforce` name was unregistered on PyPI when this pipeline was
adopted; the `hecate` name belongs to an unrelated third-party library, which
is why the distribution is named differently from the import package.

### Release notes

There is no `CHANGELOG.md`. The GitHub Release's generated notes list the
merged pull requests, and `docs/migration-hecate.md` records the changes a
consumer must act on. The pipeline writes no telemetry beyond GitHub's run
history and the attestation store.

## Duplication gate

`make lint` also runs the blocking code-duplication gate, and the whole
pipeline is sequential:

```shell
make duplication    # install the detector and run the gate on its own
make duplication-allow FIRST='path[::name]' REASON='...'
make duplication-allow FIRST='path[::name]' SECOND='path[::name]' REASON='...'
```

The gate is the `df12-duplication` command from `df12-python-lints`, pinned by
commit in the Makefile (`DF12_PYTHON_LINTS_SHA`). `make duplication` runs
`df12-duplication install`, which downloads the `nose` release named by
`[tool.nose]` `version` into `.tools/nose` and verifies it against the digest
table shipped in the package; it is a no-op when the binary is already present
and correct. Set `NOSE_BIN` to run a detector provisioned elsewhere; a relative
path resolves against the repository root. Source compilation never happens, so
a missing release artefact fails provisioning rather than starting a build. The
gate's behaviour, tests, and benchmarks live in `df12-python-lints`; CI runs it
through the shared-actions `df12-duplication` action. Bumping the package pin
means editing `DF12_PYTHON_LINTS_SHA` here and the action SHA in
`.github/workflows/ci.yml`.

The detector is `nose`, the Rust-built `nose-cli` from
<https://github.com/corca-ai/nose>, pinned at the revision recorded in
[ADR 003](adrs/adr-0003-adopt-the-nose-duplication-gate.md). It is not the
Python `nose` test framework on PyPI, and no PyPI package of that name is
installed here.

The scan covers the `hecate` package: maintained production Python. The
repository's helper scripts, tests, and documentation are out of scope. The
scan settings live in `[tool.nose]`; the gate reads the version from there and
refuses to run when the installed binary reports a different one, so a drifted
local install cannot quietly change what blocks the build. Exit codes are 0 for
a clean or fully-allowed scan, 1 for unsuppressed families, and 2 for a
configuration or tool error; a missing binary, a timeout, a failed command, or
a malformed report all fail closed as exit code 2.

### Recording an exception

Genuine duplication should be extracted, not allow-listed; an exception asserts
that a parallel is intentional and reviewable. When that is the right call,
record it with `make duplication-allow`, which keys the entry on locations
rather than line spans:

- `FIRST='path[::name]'` matches any location in a file matching the POSIX
  glob `path`, or additionally requires nose's unit name when `::name` is
  present.
- `SECOND='path[::name]'` may be repeated for families with more members. One
  `SECOND` makes a two-key `members` entry; no `SECOND` makes a single-key
  `unit` entry. Exactly one of the two forms is written.
- `REASON='...'` is stored beside the entry, and is required.

An entry silences a family only when **every** location in it matches one of
the entry's keys, so a new copy in an unlisted file still blocks, and partial
coverage from several entries never adds up. An entry the run does not match is
reported as stale, meaning **unmatched in this scan** — not "the duplication is
gone". The scan is bounded by `top`, so a family that has dropped below the
ranking is simply not reported, and the gate cannot tell that from a family
that no longer exists. Widen the scan before deleting such an entry: raise
`top`, or lower `min-size`, and re-run. Only two causes then remain — the
duplication is genuinely gone, or the family changed shape, for example by
gaining a member outside the entry's keys — and in the second case the
duplication is still present and the entry is the starting point for extending
it rather than for deleting it. Values pass through the environment verbatim,
so spaces, quotes, and dollar signs in a reason are preserved rather than
interpreted as shell or Make program text.

The command holds an advisory lock beside `pyproject.toml` while it rewrites
the entries, so concurrent allow commands cannot interleave their
read-modify-write. It coordinates processes that follow its protocol; it does
not coordinate an unrelated editor.

### Recorded exceptions

The repository records five exceptions, and each one survives for a reason that
is checked beside the entry. Three of them are pairs whose two members differ
only in the policy question they answer: the `allow-` and `warn-` list
predicates in `policy.py`, the group walk that applies them, and the two
classified-edge records in `classification.py`, which build the same fields into
`ArchitectureViolation` and `ArchitectureWarning` respectively. Sharing code
across each pair would mean passing the field, tuple, record type, or
destination map as a parameter, which turns two named predicates into one
function with a mode. The warning list is also not interchangeable with the
allow list: `tests/test_policy.py` pins that a warning target is never also an
allowed target.

A fourth is the shared field block of the two exported diagnostics in
`diagnostics.py`. Their `render` and `to_dict` bodies differ, so the repeated
text is the field declarations plus `identity`, and expressing that once in a
dataclass requires a base class. The diagnostics are unrelated records that
deliberately read the same way, which is a property of the exported surface
rather than an invitation to build a hierarchy behind it.

The fifth is the shared import block between `checker.py` and
`classification.py`: an import list can only be factored through a module that
re-exports the names, which hides which module binds what.

Each of these pairs is worth revisiting if it gains a third member with the
same shape. A pair can be an intentional parallel between two policies; three
copies of one predicate is a missing abstraction, and the entry then needs an
edit rather than a wider key. Note also that a stale report does not close any
of these. The scan is ranked and bounded, so an entry the run cannot match
means only that its family fell outside the reported surface.

______________________________________________________________________

[^1]: The shared-actions caller guide lives in a separate repository and is
    fetched from the `main` branch, so its content may describe a newer version
    of the reusable workflow than this repository currently pins.

## YAML lint

`make lint` runs `make yamllint` and `make actionlint` as prerequisites.
`make yamllint` runs `yamllint --strict` over every tracked `.yml` and `.yaml`
file, reading `.yamllint.yml`, which extends the estate base
`.yamllint-estate.yml` (a verbatim copy of the concordat canon; do not edit
it). The base ignores Helm chart templates (`**/charts/**/templates/`), so a
tracked file there is passed to yamllint but not checked, and a local `ignore`
in `.yamllint.yml` replaces that entry rather than adding to it. Run it from
the repository root, because yamllint resolves `extends` against the current
directory. `make actionlint` checks the GitHub Actions workflows, accepting the
runner labels in `.github/actionlint.yaml`, and runs ShellCheck over their Bash
and `sh` `run:` scripts when it is on `PATH` (it skips PowerShell steps).

Install the tools locally at the versions CI uses:
`uv tool install yamllint==1.38.0`, and the `actionlint` 1.7.12 and
`shellcheck` 0.11.0 release binaries (a package manager's builds can differ and
change what the lint reports). CI installs the same pinned versions with the
`install-yaml-lint` action of `leynos/shared-actions` before it runs
`make lint`. The `YAMLLINT` and `ACTIONLINT` variables name the commands when
they are not on `PATH`.

## The vendored uv helper

Every other uv call goes through the vendored `scripts/uv_gate.py` helper
(`UV_GATE`), which `make` runs with `python3` 3.9 or newer. It finds `uv` on
`PATH` (outside `~/.lody`), uses the global uv cache and runs offline first
with at most one online attempt; there is no `UV` override. `make build` runs
`prepare`, so a stale `uv.lock` fails the build instead of being rewritten.
`scripts/uv_gate.py` is the shared-actions helper copied byte for byte: update
it by copying the canonical file, never by editing it. A `uv` that reports only
`Git operation failed` for a Git source missing from the cache is not retried
online by the helper: warm the cache once with `uv tool run` on that source.
The helper was verified here with uv 0.13.7, which names the offline reason for
a cold cache; an older uv needs that warm-up before the first `make` run.
