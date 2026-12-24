# Architectural decision record (ADR) 0008: production obligations

## Status

Accepted on 2026-12-22. Projects can require a production entry point to reach
a named operation, and Hecate looks for the path without running the code.

## Date

2026-12-22.

## Context and problem statement

Two background workers in Ishiban had passing tests and permitted imports, but
the production collector entered neither of them.[^1] An import checker cannot
see that omission, because nothing forbidden happens. A direct test of the
worker cannot see it either.

## Decision drivers

- Fail when a required call or context entry is absent from production.
- Never present a guess as evidence.
- Explain every result by file and line.
- Cost nothing for projects that do not opt in.

## Decision outcome / proposed direction

Add optional `[[tool.hecate.obligations]]` tables with a root, a target and an
action, and `[[tool.hecate.modes]]` tables that fix the value of conditions.

The search runs twice over a call graph. The first pass uses only calls whose
target the source settles. A path there is `evidenced`. The second pass adds
everything an unidentified call could reach. A target absent from both passes is
`missing`. A target found only in the second is `unknown`. Matching method
names alone would have been simpler, but any method called `run` could then
have satisfied an obligation.

A call to a method of an unidentified object reaches scanned methods of that
name, any field of that name, and the methods that a scanned class offers to a
base outside the scan. When none leads to the target, the call does not make
the result `unknown`. Reporting every such call was rejected. In a trial on
Hecate's own source it turned 143 of 318 results from `missing` to `unknown`,
so a project using `unknown = "warn"` would no longer notice a removed worker.

An `unknown` result fails by default. A project can downgrade it for one
obligation, because the acceptable uncertainty depends on the wiring concerned.
Names that match nothing always fail, as they do for policy assertions.

Modes state branch conditions as source text. Values for parameters would have
required data-flow analysis to connect them to the conditions. Condition text
is direct to check, and a condition that no longer occurs is reported as
`unmatched`.

Constructing a context manager, coroutine or generator does not run its body.
The analysis therefore records what the caller does with each result: call,
await, enter, leave, iterate, schedule or forward.

Entering and leaving are separate uses, each in a synchronous and an
asynchronous form. One use for all four would have counted `__aenter__` as
evidence for a plain `with`, and exit code as evidence after a body that never
ends. The search therefore visits the entry and exit halves of a decorated
generator separately.

A use can also fail. `await`, `with` and iteration raise when the callee
returns something unsuitable, and code after them was evidence although it
never runs. The analysis therefore examines what a scanned function returns,
and what `__aenter__` and `__aexit__` give Python to await.

A decorator or a metaclass can put something else in a definition's place.
Doubting every class decorator would have made each dataclass method `unknown`,
so a short list names those that keep a class as it is. A decorator from
outside the scan cannot return a scanned function it was never given. It
therefore casts doubt on where a function's name leads only if one of its
arguments may be something scanned. Methods of an object made outside are
assumed not to return what the object received when it was made. Otherwise
`app = App(lifespan=start)` would leave every root that `app` registers
`unknown`. This applies to the root of an obligation too, because the search
would otherwise start in a body that production never runs. A root that only a
branch defines is doubted for the same reason. A target there is not, because a
certain call to it already shows that it exists.

A result can wait in a local name until its use. That holds only while one
assignment identifies it. In any other case the value counts as passed on, so
`manager = worker() if enabled else nullcontext()` leads to `unknown`.

A plain generator is split in the same way. Iterating runs it to its first
`yield`, and a second use, recorded where the consumer goes on, runs the rest.
Without the split, `for item in items(): break` was evidence for code after the
first `yield`.

Hecate builds the call index only when a policy declares an obligation. That
requires a second parse of each file with the standard library's `ast`
module.[^2] Reusing the trees from the import pass would have held every tree
in memory for all projects.

Results use the fixed identifier `HEC004`, reserved only when a policy declares
obligations. The diagnostic conventions follow
[ADR 0007](adr-0007-policy-assertions.md).

## Consequences

Removing production wiring fails the check even when its import, helpers and
tests remain. Indirect wiring gives `unknown` until the project makes it direct
or accepts the gap.

A path shows that control can reach the operation. It does not show that the
operation runs exactly once, stays supervised or is cleaned up. General
data-flow analysis, dependency injection and subclass dispatch remain outside
this decision.

## References

[^1]: [Issue #223](https://github.com/leynos/hecate/issues/223).
[^2]: [ADR 0001: stdlib `ast` import
    engine](adr-0001-stdlib-ast-import-engine.md).
