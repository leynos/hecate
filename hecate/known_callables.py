"""What the analysis knows about functions outside the scanned packages.

Their source is not read, so each table states what a few standard functions
do with an argument, or that they never return. Any other external function
is taken only to receive its arguments.
"""

from __future__ import annotations

from .call_sites import Use

#: Built-in functions that iterate their argument before they return.
_CONSUMERS = frozenset(
    f"builtins.{name}"
    for name in ("frozenset", "list", "set", "sorted", "sum", "tuple")
)
#: External functions that run a coroutine passed to them. ``AWAIT`` means the
#: result is also awaited. The rest need an ``await`` of their own.
_RUNNERS = {
    "asyncio.run": Use.AWAIT,
    "asyncio.create_task": Use.SCHEDULE,
    "asyncio.ensure_future": Use.SCHEDULE,
    "asyncio.gather": Use.SCHEDULE,
    "asyncio.shield": Use.SCHEDULE,
}
_AWAITED_RUNNERS = frozenset({"asyncio.gather", "asyncio.shield", "asyncio.wait_for"})
#: External functions that never return.
EXITS = frozenset({"builtins.exit", "builtins.quit", "os._exit", "sys.exit"})
#: Built-in functions whose later arguments name types.
TYPE_TESTS = frozenset({"builtins.isinstance", "builtins.issubclass"})
#: External functions that treat every positional argument alike.
VARIADIC = frozenset({"asyncio.gather"})
#: Keywords that name the first parameter of a function above.
FIRST_KEYWORDS = frozenset({"arg", "coro", "coro_or_future", "fut", "main"})


def first_argument_use(names: set[str], use: Use) -> Use:
    """Return what a call to one of ``names`` does with an awaitable or iterable.

    Parameters
    ----------
    names : set[str]
        The external names that the callee may have.
    use : Use
        The use of the call itself.

    Returns
    -------
    Use
        The use of the first argument, which is only passed on if the names
        disagree.
    """
    uses = {_use_by(name, use) for name in names}
    return uses.pop() if len(uses) == 1 else Use.FORWARD


def _use_by(name: str, use: Use) -> Use:
    """Return what one external function does with its first argument."""
    if name in _CONSUMERS:
        return Use.ITERATE
    is_passed_down = use in {Use.AWAIT, Use.SCHEDULE} or (
        use is Use.KEEP and name not in _RUNNERS
    )
    if is_passed_down and name in _AWAITED_RUNNERS:
        return use
    return _RUNNERS.get(name, Use.FORWARD)
