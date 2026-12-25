# Hecate users' guide

Hecate checks Python package imports against a TOML architecture policy. It is
intended for projects that use hexagonal architecture and need CI-stable
diagnostics for dependency-direction drift.

## Running checks

Hecate is published to PyPI as **`hecate-enforce`**, because the `hecate`
distribution name belongs to an unrelated third-party library. Install it with
`pip install hecate-enforce` or `uv add hecate-enforce`; the installed command
is still `hecate`, and the import package is still `hecate`.

Run Hecate from the project root:

```bash
hecate check
```

The command discovers `[tool.hecate]` in `pyproject.toml`. To use another TOML
file, pass `--config`:

```bash
hecate check --config architecture.toml
```

Use JSON output for machine consumers:

```bash
hecate check --format json
```

Text output is deterministic and suitable for snapshot tests.

## Reading diagnostics

A violation has this shape:

```plaintext
HEC001: sample.domain.model:1 imports forbidden module sample.adapters.db (domain -> adapter)
```

The fields are:

- rule identifier;
- importing module and source line;
- imported module;
- importing group and imported group.

A warning-level edge has the same fields with an explicit severity:

```plaintext
HEC001 (warning): sample.application.service:1 imports warning-level module sample.legacy.old (application -> legacy)
```

Exit code `0` means the package passed, including runs whose only findings are
warnings. Exit code `1` means Hecate found architecture violations, a finding
at error severity such as an unclassified module under
`unclassified_modules = "error"`, a failed
[policy assertion](#policy-assertions), an unmet
[production obligation](#production-obligations), or the run passed
`--fail-on-warnings` and found warning-level edges. Exit code `2` means
configuration, command-line input, or package-root validation failed. `2` also
covers a scanned source file that Hecate could not read or parse: the file and
the reason are reported on standard error, so a broken checkout is never
mistaken for an architecture finding.

Configuration validation also rejects a prefix in a later group when an earlier
group's equal or broader prefix already claims it. The diagnostic names both
groups and prefixes and exits with code `2`. Move a narrower exception group
before the broader group, remove a dead prefix, or correct the group that
should own the prefix. Equal prefixes cannot be fixed by reordering; remove the
duplicate from one group.

## Literal dynamic imports

Literal checks are disabled by default. Enable them in `[tool.hecate]` when a
project wants Hecate to classify supported calls to `importlib.import_module`.

<!-- tested-example: literal-imports-toml -->
```toml
[tool.hecate]
check_literal_imports = true
```

For example, the following function introduces a dependency on
`sample.adapters.db` at the line containing the call.

<!-- tested-example: literal-imports-python -->
```python
from importlib import import_module as load


def connect():
    return load("sample.adapters.db")
```

Hecate also recognizes `import importlib` and `import importlib as loader`
followed by a call to the module's `import_module` function. Use an absolute
name with identifier components and a literal string as the first positional
argument or the `name` keyword. The optional `package` argument can be
positional or named. With two keywords, either order works. Hecate does not
expand starred arguments or resolve relative names against `package`. The
binding must precede the call and be unconditional and unique in its scope.
Hecate skips shadowed or ambiguous bindings, lambda bodies, comprehensions,
type alias values and function parameter and return annotations. It checks
decorators and argument defaults in the enclosing scope. Class type parameters
can shadow a loader in base expressions and methods. Ordinary class attributes
do not shadow the loader inside methods. Star imports make the affected scope
uncertain. A function that imports its own loader still has a known binding. A
declaration such as `load: object` preserves an existing local import. A
declaration inside a function without a local import hides an outer loader.

A `global` or `nonlocal` declaration or assignment expression excludes the
affected name throughout the file. Assigning to or deleting `import_module`
through a known module alias makes every loader alias in the file uncertain.
Hecate cannot detect arbitrary runtime replacement of a loader.

The command-line flags `--check-literal-imports` and
`--no-check-literal-imports` override the TOML value for one run. Computed
names, relative names and `__import__` remain outside this check. The check
reads syntax and never calls the imported module.

## Policy assertions

A group can permit a dependency long before any module imports it. Policy
assertions test the configuration itself. Each one names a source and a target
and states the decision the project relies on. Hecate evaluates the pair
through the same rules as a real import, whether or not that import exists.

Keep the expectations narrow and separate from the group definitions. Add them
to the file that holds the policy.

<!-- tested-example: policy-assertions-toml -->
```toml
[tool.hecate]
root_packages = ["sample"]

[[tool.hecate.groups]]
name = "composition_root"
prefixes = ["sample.config"]
allowed = ["composition_root", "adapter", "application"]

[[tool.hecate.groups]]
name = "application"
prefixes = ["sample.application"]
allowed = ["application"]

[[tool.hecate.groups]]
name = "adapter"
prefixes = ["sample.adapters"]
allowed = ["adapter"]

[[tool.hecate.assertions]]
name = "Services stay independent of storage"
source = "sample.application.service"
target = "sample.adapters.outbound.db"
expect = "forbidden"

[[tool.hecate.assertions]]
name = "The composition root wires storage"
source = "sample.config"
target = "sample.adapters.outbound.db"
expect = "allowed"
```

Suppose a later edit adds `"adapter"` to the application group. No import has
changed, but the first assertion fails and the command exits with code `1`.
Hecate prints one line, wrapped here to fit the page.

<!-- tested-example: policy-assertions-output -->
```plaintext
HEC003: assertion 'Services stay independent of storage' failed
  (architecture.toml: tool.hecate.assertions[0]):
  sample.application.service -> sample.adapters.outbound.db
  expected forbidden, got allowed (application -> adapter)
  from tool.hecate.groups[1].allowed[1]: group 'application' allows 'adapter'
```

The line gives the assertion and its location, the evaluated pair, the expected
and actual decisions, the matched groups and the entry responsible. Locations
use zero-based positions within each TOML array. When a command-line option
supplied the responsible setting, the location is that option. A setting left
out of the file is marked `(default)`.

### Assertion outcomes

`expect` accepts any outcome except `unmatched`. An assertion passes only when
the actual outcome is identical, so a weaker outcome never satisfies a
prohibition.

| Outcome     | Meaning                                                                            |
| ----------- | ---------------------------------------------------------------------------------- |
| `allowed`   | The source group lists the target group in `allowed`.                              |
| `warned`    | The source group lists the target group in `warn`.                                 |
| `forbidden` | Both endpoints match groups, and nothing permits or excuses the dependency.        |
| `ignored`   | An `ignore_imports` entry excuses a dependency that is not allowed.                |
| `unchecked` | An endpoint matches no group, or the policy takes no position on an external name. |
| `unmatched` | A selector names nothing in the scanned packages. This always fails.               |

A group has no implicit access to its own members. Same-group imports are
allowed only when the group lists itself. As for real imports, the first group
with a matching prefix classifies each endpoint.

### Assertion selectors

`source` must be the exact dotted name of a scanned module or package. `target`
can be a scanned module, a symbol that a scanned module binds, or an external
name such as `falcon`. External packages do not need to be installed. Neither
key accepts patterns. A renamed or deleted internal module makes its assertion
fail as `unmatched`, so an expectation cannot outlive the code it describes.

External targets follow `include_external_packages`. A prohibition on `falcon`
reports `unchecked` unless that option is enabled and a group claims the
prefix, because Hecate would not report the real import either. Strict mode
changes how a real gap affects the exit code. It does not turn an `unchecked`
assertion into a `forbidden` one.

A symbol can depend on several modules through re-exports. Every one that is not
`allowed` must then have the expected outcome, so an unclassified barrel fails
a prohibition even when the module behind it is forbidden. The diagnostic names
the first unexpected module, in the order `forbidden`, `unchecked`, `warned`,
`ignored`.

### Assertions in CI and JSON

`hecate check` evaluates assertions on every run. Run it on each pull request
so that a configuration-only change is tested at the proposed head.

<!-- tested-example: policy-assertions-ci -->
```yaml
on: pull_request
jobs:
  architecture:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          ref: ${{ github.event.pull_request.head.sha }}
      - uses: astral-sh/setup-uv@v7
      - run: uvx --python 3.14 --from hecate-enforce hecate check --config architecture.toml
```

JSON output gains an `assertions` array when the policy declares any. It lists
passing and failing assertions in declared order with `assertion`, `source`,
`target`, `evaluated_target`, `expected`, `actual`, `passed`, `source_group`,
`target_group`, `responsible` and the configuration locations. Each record has
`rule_id` set to `HEC003`, so a policy with assertions cannot also use that
identifier as its `default_rule_id`. Projects without assertions keep their
existing output.

An assertion does not count as a use of an `ignore_imports` entry. The entry
still needs a real import to satisfy `--fail-on-unmatched-ignore`. When that
flag fails a run with exit code `2`, Hecate still prints the check result if an
assertion failed or an [obligation](#production-obligations) lacks evidence.

## Production obligations

An import permission shows that a module may use an operation. It does not show
that production ever does. An obligation names a production entry point and an
operation, and fails when Hecate finds no reachable path between them. Hecate
reads the source and never runs it.

Suppose `sample.main.collect` must keep a log worker running at all times, and
a roadmap worker whenever GitHub access is configured:

<!-- tested-example: obligations-python -->
```python
from sample.workers import log_worker, roadmap_worker


async def collect(github):
    async with log_worker():
        if github is not None:
            async with roadmap_worker(github):
                await supervise()
        else:
            await supervise()


async def supervise(): ...
```

<!-- tested-example: obligations-toml -->
```toml
[tool.hecate]
root_packages = ["sample"]

[[tool.hecate.groups]]
name = "sample"
prefixes = ["sample"]
allowed = ["sample"]

[[tool.hecate.modes]]
name = "github"
assume = [
  { function = "sample.main.collect", condition = "github is None", value = false },
]

[[tool.hecate.modes]]
name = "no-github"
assume = [
  { function = "sample.main.collect", condition = "github is None", value = true },
]

[[tool.hecate.obligations]]
name = "The collector owns the log worker"
root = "sample.main.collect"
target = "sample.workers.log_worker"
action = "enter"
modes = ["github", "no-github"]

[[tool.hecate.obligations]]
name = "The collector owns the roadmap worker"
root = "sample.main.collect"
target = "sample.workers.roadmap_worker"
action = "enter"
modes = ["github"]
```

If an edit replaces `async with log_worker():` with a plain
`context = log_worker()`, the import and any direct tests of the worker still
pass. The obligation fails in both modes, and `hecate check` exits with code
`1`. This is the line for the first mode, wrapped to fit the page:

<!-- tested-example: obligations-output -->
```plaintext
HEC004: obligation 'The collector owns the log worker' missing in mode 'github'
  (architecture.toml: tool.hecate.obligations[0]):
  sample.main.collect must enter sample.workers.log_worker:
  the target is used, but no reachable step can enter it:
  sample.main.collect calls sample.workers.log_worker (sample/main.py:5)
```

### Actions

| `action` | Satisfied by                                                                            |
| -------- | --------------------------------------------------------------------------------------- |
| `call`   | Any call, whether or not its result is awaited or entered.                              |
| `await`  | `await target()`, `asyncio.run(target())`, or an awaited `asyncio.gather` around it.    |
| `enter`  | `with target()` or `async with target()`, including through a local name for the value. |

A task made with `asyncio.create_task` runs its coroutine, so a path can
continue through it. It does not satisfy `await`.

`with` and `async with` call different methods, so each satisfies `enter` only
for a target that supports it. A manager written for the other statement does
not count.

### Obligation outcomes

| Outcome     | Meaning                                                         | Exit code        |
| ----------- | --------------------------------------------------------------- | ---------------- |
| `evidenced` | A reachable path performs the action.                           | `0`              |
| `missing`   | No path does, and nothing on the way was undecidable.           | `1`              |
| `unknown`   | An unidentified call or the depth limit prevents a decision.    | Set by `unknown` |
| `unmatched` | The root, target, or an assumption names nothing in the source. | `1`, always      |

`unknown = "error"` is the default. Use `unknown = "warn"` to report an
undecided obligation without failing the check. Each `missing` or `unknown`
line names the root, the action, the mode and the nearest step responsible, or
says that the root itself is in doubt.

Pass `--show-evidence` to print the path behind each satisfied obligation, with
the file and line of every step. JSON output always includes it.

### Modes

A mode states which way named conditions go in named functions. Hecate then
ignores the branches that the mode excludes. An obligation is checked once for
each mode it lists, so a call in the wrong branch cannot satisfy another mode.
Without `modes`, every branch counts as reachable.

The condition must occur in the function as an `if`, `while`, `assert`, guard,
comprehension filter or conditional expression, or as an operand of `and`, `or`
or `not` within one. Spacing does not matter, and `x is not None` is read as
the opposite of `x is None`. Hecate does not check that the value of the
condition stays the same through the function. It cannot tell that two
different conditions are related, so list each one that the mode decides.

A path can pass through a condition that no mode decides. Its evidence line
then shows the condition after `when`, because the path depends on it. The same
applies to a `match` pattern that the source does not decide.

### What Hecate follows

- Functions, methods and classes, identified by qualified name through imports,
  re-exports, module aliases, local aliases and `functools.partial`. Arguments
  that a partial binds to something outside the scan count when it is called, so
  `await partial(asyncio.gather, first())(second())` awaits both.
- Methods of `self`, `cls` and a local instance of a scanned class, including
  inherited methods in Python's method resolution order. A base outside the
  scan could define any method, so the bases after it settle nothing. Overrides
  in subclasses are not considered.
- `with` and `async with` on a class that defines both methods of the protocol.
  A class that certainly lacks one is never entered. If an outside base or an
  assigned attribute may supply or hide one, both the entry and the code inside
  the statement are `unknown`. Hecate assumes that a manager it cannot identify
  works.
- `__new__` and then `__init__` when a class is called. `__init__`, and any
  method called on the result, counts only if `__new__` visibly returns a new
  instance. A special method that an assignment or a branch may replace is
  `unknown`.
- Class decorators and metaclasses. A class keeps its methods under
  `dataclass`, `total_ordering`, `enum.unique`, `typing.final` and
  `runtime_checkable`. Any other decorator, or a scanned metaclass, may replace
  the class, so uses of it and of its subclasses are `unknown`. So is a call to
  a function with a scanned decorator, which may return another function. An
  obligation whose root may be replaced in any of these ways, or by an assigned
  attribute, is `unknown`. So is one whose root is bound only inside a branch,
  a loop or a `try` statement, because the name may not exist.
- The form of a decorator. `@lru_cache` and `@lru_cache(maxsize=128)` keep the
  function below them, but `@lru_cache(other)` caches `other` and calls that
  instead. The same goes for the other standard decorators, such as
  `@staticmethod(other)`. Hecate accepts `maxsize` only as a constant,
  arithmetic on constants or a name for either. Any other value, such as
  `settings.cache_size`, makes the function `unknown`, because it could be
  something to cache. A name that the class body binds before the decorator,
  such as its own `staticmethod`, is not the built-in one.
- Decorators from outside the scan. One casts doubt on a root only if it
  receives something scanned or unidentified, as in `@choose(other)`, because
  it could return that instead. `@app.command(name="run")` is fine. Hecate
  assumes that a method such as `app.command` does not return what `App()`
  itself received, so `app = App(lifespan=start)` casts no doubt.
- Assigned attributes. `worker.start = quiet` may hide any method called
  `start`, so calls to one become `unknown`. So may `del`, `setattr()`,
  `delattr()`, their special methods and an item of `__dict__` or `vars()`, if
  the name is a literal. An assignment that a method makes on its own instance
  affects only that class and its subclasses, as long as Hecate can identify
  the instance wherever that method is used. In `Service.setup(other)` or
  `anything.setup()`, the first parameter could be any object. Hecate does not
  see other ways to replace a method, such as a computed name or
  `__dict__.update()`.
- Coroutines when awaited or scheduled, generators when iterated, and context
  managers when entered. Calling one without that step does not run its body.
  The same holds for a generator expression that nothing iterates.
- Runners such as `asyncio.wait_for()`, which run their argument only once
  something awaits the result. Holding that result in a name first changes
  nothing: `await held` runs the argument then.
- The result that a statement needs. `await`, `with` and iteration raise if a
  scanned function certainly returns something unsuitable, or never returns, so
  the code after them is unreachable, and an `await` or `enter` action is not
  met. The same holds if `__aenter__` or `__aexit__` returns nothing to await.
  When the source does not settle what a function returns, both are `unknown`.
  Hecate does not tell an asynchronous iterator from a synchronous one, and
  assumes that a function outside the scan returns something suitable.
- The two halves of a context manager. `with` runs `__enter__`, or a decorated
  generator up to its `yield`, and `async with` runs `__aenter__`. The exit
  code runs only if control can leave the body, so an endless body never
  reaches it. If the body can only raise, the code after a `yield` is
  undecided, because the exception surfaces at the `yield`.
- The items of a generator. Iterating it runs the code before the first
  `yield`. The rest runs only if the consumer asks for more, so a loop that
  always breaks or returns in its first pass never reaches it.
- Statement order. Code after `return`, `raise`, `sys.exit()` or an endless
  loop is unreachable. So is code after a call to a scanned function that never
  returns, unless it is a method that a subclass could override.
- Exceptions, on the assumption that any operation may raise any of them, even
  reading a global name. Constants, local names that certainly have a value and
  calls to scanned functions that can only loop for ever are exempt. An
  `except` block, and the code after `contextlib.suppress()`, count as
  reachable when something before them can raise. Hecate does not judge which
  exceptions a handler catches.
- Loops over a literal. The body is unreachable for an empty one, and runs at
  least once for one that holds an item. Any other iterable may be empty.
- `finally` blocks, which run when anything can leave the code before them. An
  endless loop that nothing interrupts never reaches its `finally`.
- Short-circuit evaluation. A mode's assumptions apply inside `and`, `or` and
  each link of a chained comparison. A coroutine is always true, so
  `await (first() and second())` awaits only `second()`, and `or` in its place
  only `first()`.

An obligation becomes `unknown` when the only remaining route is through a
parameter, a registry lookup, a field that holds a callable, a returned context
manager, a decorator defined outside the scan, a name with several possible
values or whose binding may not have run, or a function passed to other code.
Inside a nested function, only names bound above its definition, outside any
branch, count as having run. A method inherited from a class outside the scan
can call the methods that a scanned subclass defines, so `service.start()` is
undecided when a scanned `threading.Thread` subclass has a `run()` that reaches
the target. The same doubt applies to a module name or a method that a branch,
a loop or a `try` statement binds, and to one that a later statement replaces.

A method of an unidentified object is not an obstacle when none of these could
connect it to the target. The result is then `missing`, because `unknown` for
every such call would let `unknown = "warn"` hide a removed worker. Give Hecate
a direct call where the wiring matters, or accept the gap with
`unknown = "warn"`.

Python also calls some methods without a visible call: operators, properties,
`__iter__`, `__next__` and `__await__`, for example. Hecate follows only the
constructors and the context-manager methods described above, so a route
through any other such method may be reported as `missing`. Name the method
itself as the root, or call the target directly.

The search visits each function once, so recursion ends it. `max_depth` limits
the number of steps in a path and defaults to `50`.

A reachable path does not prove that a worker starts exactly once, keeps
running, or shuts down cleanly. Test those properties at runtime.

### Obligations in JSON

JSON output gains an `obligations` array when the policy declares any. Each
record has `rule_id` set to `HEC004`, along with `obligation`, `mode`, `root`,
`target`, `action`, `outcome`, `passed`, `detail`, `path`, `cause` and the
configuration location. Every step in `path` and `cause` has `caller`, `callee`,
`use`, `source_path`, `line` and `branches`. A policy with obligations cannot
also use `HEC004` as its `default_rule_id`. Projects without obligations keep
their existing output, and Hecate does not build the call index for them.

## Import outcome states

Hecate evaluates every in-scope import edge it finds and records exactly one
outcome. An edge is in scope when it lies within the scanned package roots, or
when it is external and the configuration puts it there: an external edge is in
scope only when `include_external_packages` is enabled and a configured group
claims its prefix. Any other external import is out of scope and receives no
outcome at all. A green result therefore means no edge was forbidden and no
coverage finding carried error severity, not that in-scope edges were quietly
skipped. The states are:

| State          | Meaning                                                                          |
| -------------- | -------------------------------------------------------------------------------- |
| `permitted`    | Both endpoints are classified, and the importer group may import the target.     |
| `forbidden`    | Both endpoints are classified, and the importer group may not import the target. |
| `warned`       | Both endpoints are classified, and the importer group tolerates the target.      |
| `exempted`     | Not permitted in principle, but covered by a documented `ignore_imports` entry.  |
| `unclassified` | At least one endpoint matched no configured group.                               |
| `unresolved`   | The import target resolved to no known internal module.                          |

`permitted` and `forbidden` edges are the normal case. The remaining states are
reported in different places:

- `unclassified` and `unresolved` appear in the **coverage** section described
  below, and fail the check only under the conditions given there;
- `warned` appears in the **warnings** section, which is always present and
  never fails the check by itself; and
- `exempted` appears in the **ignored** section, which text output shows only
  when `--show-ignored` is passed.

An edge that matches an `ignore_imports` entry is recorded as `exempted`, so it
is reported as ignored and *not* as coverage. A documented ignore is therefore
the way to accept a known `unclassified` or `unresolved` edge without the
coverage section reporting it.

## Coverage reporting

Unclassified and unresolved edges are reported rather than skipped, so a new
package subtree or a misspelled prefix in the policy always leaves a trace
instead of vanishing. Whether that trace fails the build depends on severity:
only an entry at `error` severity sets a non-zero exit code.

JSON output always includes a `coverage` array:

```bash
hecate check --format json | jq '.coverage'
```

Each entry carries `state`, `severity`, `importer`, `imported`, `line`, and
whichever endpoint groups were resolved. Text output hides coverage warnings by
default to keep snapshots stable; pass `--show-coverage` to see them alongside
a pass or fail message. Coverage findings that fail the check are always shown.

An edge covered by a matching `ignore_imports` entry is exempted rather than
reported, so it appears in the ignored section and not in coverage. Only an
`unclassified` or `unresolved` edge with no matching ignore reaches the
coverage section.

Outside strict mode these findings are warnings, so adding a subtree does not
break an existing build. Inside strict mode they become failures.

## Unclassified-module reporting

Coverage reporting watches edges. A module no configured group claims is a
different gap: every import it makes or receives sits outside group-based
enforcement, so a package added without a matching prefix can drift unchecked
while each existing check still passes. `unclassified_modules` reports the
module itself:

```toml
[tool.hecate]
unclassified_modules = "error"
```

The setting accepts three values:

| Mode     | Behaviour                                                            |
| -------- | -------------------------------------------------------------------- |
| `ignore` | Report nothing. This is the default and preserves earlier output.    |
| `warn`   | Report each unclassified module as a warning; the exit code stays 0. |
| `error`  | Report each unclassified module as an error; the check exits 1.      |

A finding names the module and says why it was reported:

```plaintext
HEC002 error sample.newthing: no architecture group matched this module
```

Module findings carry the fixed rule identifier `HEC002`, so a consumer can
tell them apart from edge diagnostics, which use the configured
`default_rule_id`. For that reason `HEC002` is reserved: a configuration that
sets `default_rule_id = "HEC002"` is rejected as invalid.

### What counts as a discovered module

- Every `*.py` file beneath a configured package root, including `__init__.py`
  and files with no imports at all. A new package is reported on its first run,
  before it grows its first import.
- Classification reuses the ordered, first-match rule described under
  [group tables](configuration.md#group-tables). A dotted prefix matches at a
  boundary, so a group for `sample.domain` does not classify a lookalike
  `sample.domainx`.
- A package `__init__.py` is claimed when any configured prefix lies beneath
  it. An initializer imports and re-exports what its submodules bind, so groups
  for `sample.domain` already cover the `sample.domain` package without a
  recursive group for `sample`. That containment stops at the initializer:
  `sample.newthing` is a plain module and is still reported.
- External imports are not modules for this purpose. They continue to follow
  `include_external_packages` and the external prefixes groups declare.

### Reading the output

Text output shows module findings whenever the mode is `warn` or `error`,
because the configuration already asked for them. Under `warn` the pass notice
still appears, since warnings do not change the exit code:

```plaintext
hecate: architecture check passed
HEC002 warning sample.newthing: no architecture group matched this module
```

Under `error` there is no pass notice, and the exit code is `1`.

JSON output carries an `unclassified_modules` array in both reporting modes,
sorted by module name. The array is present and empty when the tree is fully
classified, which a consumer reads as "evaluated and clean" rather than as "not
reported":

```json
{
  "ok": false,
  "unclassified_modules": [
    {
      "message": "no architecture group matched this module",
      "module": "sample.newthing",
      "rule_id": "HEC002",
      "severity": "error",
      "source_path": "/repo/sample/newthing/__init__.py"
    }
  ]
}
```

Under `ignore` the key is absent entirely, so the default payload is unchanged.
The exit code follows from the findings: `warn` leaves it at `0`, `error` makes
it `1`.

A module finding does not change how the edges around that module are
classified. An import edge with an unclassified endpoint stays outside
group-based enforcement in all three modes; the finding exists to make that gap
visible. See [coverage reporting](#coverage-reporting) for how such edges are
reported by strict mode.

## Strict mode

Strict mode rejects architectural blind spots. Enable it in configuration:

```toml
[tool.hecate]
strict = true
```

or for a single run:

```bash
hecate check --strict
```

In strict mode an unclassified internal edge always fails. An unresolved
internal edge also fails unless configured otherwise:

```toml
[tool.hecate]
strict = true
unresolved_internal_severity = "warning"
```

The severity accepts `error`, `warning`, or `exempt`. Use the warning setting
while a known-unresolved edge awaits cleanup, so the edge stays visible without
failing the build.

## Re-export handling

Package barrels do not hide forbidden imports. Hecate keeps two views of every
module, matching Python's own rules:

- the names a module **binds**, which is what `from module import name`
  reaches; and
- the names a module **exports to wildcards**, which `__all__` governs.

`__all__` selects wildcard exports only. It never removes a binding, so an
explicitly imported re-export keeps its origin even when `__all__` omits it or
is set to `[]`. A wildcard over `__all__ = []` binds nothing beyond the module
edge, because that is what Python does. A name `__all__` selects but the module
never binds still counts as exported, and is reported as unresolved, because
the star import raises `AttributeError` when it runs.

When a module binds one name more than once, Hecate reports every origin the
name may hold. A binding written unconditionally runs on every import and
supersedes earlier candidates; a binding inside an `if`, `try`, or loop body
may not run, so it adds an origin instead of replacing one.

Where `__all__` is absent or non-literal, the default public-name rule applies.
Star exports are expanded when the origin module can be resolved statically. A
wildcard whose export set cannot be resolved is reported as unresolved instead
of being approximated away.

## Migrating with warning-level directions

A dependency that should eventually be forbidden, but is still widespread, does
not have to be left undeclared during the migration. Naming it in a group's
`warn` list makes Hecate report the edges without failing the build:

```toml
[[tool.hecate.groups]]
name = "application"
prefixes = ["sample.application"]
allowed = ["application", "domain"]
warn = ["legacy"]

[[tool.hecate.groups]]
name = "domain"
prefixes = ["sample.domain"]
allowed = ["domain"]

[[tool.hecate.groups]]
name = "legacy"
prefixes = ["sample.legacy"]
allowed = ["legacy"]
```

Now every edge from `sample.application` to `sample.legacy` appears in the
output as a warning. The run stays green, and the direction is visible in CI
rather than being assumed:

```plaintext
HEC001 (warning): sample.application.service:1 imports warning-level module sample.legacy.old (application -> legacy)
```

Warnings are shown whether the run passes or fails, so a run that also has a
real violation reports both rather than hiding the warnings behind the failure.

`ok` in JSON output describes the architecture result alone, so it stays `true`
for a warning-only run even under `--fail-on-warnings`. The command outcome is
reported separately as `status`, which is `"failed"` whenever the process exits
non-zero. A consumer deciding whether the command succeeded should read
`status`; `ok` answers whether the package itself passed. JSON output always
carries a `warnings` array, empty when there is nothing to report, so a
consumer can read the key unconditionally:

```bash
hecate check --format json | jq '.warnings'
```

A warning is not a permission to ignore. Once the migration is finished, move
the target from `warn` to `allowed` to make it silent, or delete the entry to
make it forbidden again. Listing a target in both `allowed` and `warn` is a
configuration error, so the two states cannot drift into each other by accident.

To stop the migration from standing still, make warning-level edges fail:

```bash
hecate check --fail-on-warnings
```

That run exits `1` when any warned edge was reported, after printing the
diagnostics, so a pipeline fails on the same output a developer sees. Use it
once the toleration is meant to be temporary and every new warning should be
dealt with as it appears.

Warning targets follow the same rule as `allowed`: they must name declared
groups. A `warn` list that names an undeclared group exits `2` with the
offending groups reported, because such an entry can never match anything and
would read as a migration that is not in place.

## Duplication gate

`make lint` runs a blocking code-duplication gate, so a change that adds
duplication fails lint rather than merely being reported. The gate scans the
`hecate` package with the pinned `nose` detector; the repository's helper
scripts, tests, and documentation are out of scope. Its internals are in the
[developers' guide](developers-guide.md#duplication-gate).

Two targets cover the workflow:

- `make duplication` runs the gate on its own, outside `make lint`. It first
  runs `df12-duplication install`, which downloads the detector into
  `.tools/nose` and verifies it against a digest table shipped in the pinned
  `df12-python-lints` package; it is idempotent.
- `make duplication-allow` records a reasoned exception; see below.

The gate is the `df12-duplication` command from `df12-python-lints`, pinned by
commit in the Makefile (`DF12_PYTHON_LINTS_SHA`). The detector version lives
only in `[tool.nose]`. The gate refuses to run when the binary reports a
different version, and it never compiles one from source. To use a detector
provisioned elsewhere, set `NOSE_BIN`; a relative path resolves against the
repository root. The gate's own behaviour and tests live in
`df12-python-lints`, and CI runs it through the shared-actions
`df12-duplication` action.

The gate exits `0` for a clean or fully-allowed scan and `1` when unsuppressed
families remain. That status is what `make duplication` and `make lint` pass on
as a failed recipe, but Make exits with status `2` for any failed recipe, so a
shell that ran `make` cannot tell a `1` from a `2`. Read the printed
diagnostic, not the exit status, to distinguish blocking duplication from a
gate that could not form a verdict. On failure the gate prints the family
count, one line per family, and the command that would record an exception
(`make duplication-allow` wraps it):

```plaintext
duplicate code: 1 unsuppressed family/families
  hecate/a.py:1-9 run ~ hecate/b.py:1-9 run (exact, value 12.5)
Extract the shared logic into one helper, or record a considered exception that names every location in the family:
  df12-duplication allow --member '<path[::name]>' [--member '<path[::name]>' ...] --reason '<why this stays>'
```

A successful run prints `duplication gate passed (nose <version>)`, with the
number of allowed families appended when reasoned exceptions silenced anything.
A stale entry is reported on a successful run too, as
`allow entry (<keys>) is unmatched in this scan`, followed by the advice to
review it; it is never removed automatically.

The gate fails closed on a saturated scan. When nose reports more families than
`top` lets it show and none of the shown families blocks, the allowed families
may be consuming the budget, so the gate exits `2` rather than pass. Set
`top = 0` (every family) or raise it above the total, adjudicating any newly
visible families. The repository's scan is not saturated today.

Exit `2` means the gate could not produce a verdict, and the diagnostic is
prefixed with the class of failure. A missing detector, a version mismatch, a
failed detector run, a timeout, or a report that is not valid JSON prints an
`error:` line; `make duplication` installs the pinned detector again. An allow
entry that is readable but wrong, such as one with a missing reason, both
`unit` and `members` set, or a malformed location key, prints a
`configuration error:` line naming the offending entry. A `pyproject.toml` that
is missing or is not valid TOML also prints a `configuration error:` line
naming the file.

Genuine duplication should be extracted, not allow-listed; an exception asserts
that a parallel is intentional and reviewable. Record one with:

```bash
make duplication-allow FIRST='path[::name]' REASON='why this stays'
make duplication-allow FIRST='path[::name]' SECOND='path[::name]' REASON='why this stays'
```

`FIRST` names one location key and is required. Repeat `SECOND` for a family
with more members, adding one key per option with `SECOND=... SECOND+=...`.
`REASON` is required and is stored beside the entry. A key is a POSIX glob
`path` matching any location in a matching file, or `path::name`, which
additionally requires the detector's unit name. An entry silences a family only
when **every** location in it matches one of the entry's keys, so a new copy in
an unlisted file still blocks, and partial coverage from several entries never
adds up. The command runs the detector first and refuses a key set that covers
no reported family, so a misspelled key fails instead of recording an exception
that changes nothing.

An entry the current run cannot match is reported as stale, meaning **unmatched
in this scan** rather than proven gone. The scan is bounded by `top`, so a
family below the ranking is not reported at all and the gate cannot tell that
from a family that no longer exists. Widen the scan before deleting such an
entry: raise `top`, or lower `min-size`, and re-run.

## Local validation

Run the full local gate before publishing changes:

```bash
make check-fmt
make lint
make typecheck
make test
make crosshair
```

`make crosshair` analyses only bounded pure helper contracts. It intentionally
does not analyse filesystem traversal, `ast.parse`, TOML parsing, or the CLI.
