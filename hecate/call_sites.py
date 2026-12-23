"""Uses of a callable, and what well-known functions do with one.

A use decides what runs. For example, ``asyncio.run`` awaits a coroutine, but
``print`` only receives it. The walk records each use as a :class:`CallSite`,
and :mod:`hecate.path_search` compares its use with the required action.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import enum
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import ClassInfo, FunctionInfo
    from .obligations import Branch


class Use(enum.StrEnum):
    """What a function does with a callable or with the value it returns.

    Attributes
    ----------
    CALL
        Call it.
    AWAIT
        Await its result.
    ENTER
        Enter its result in a ``with`` statement.
    ENTER_ASYNC
        Enter its result in an ``async with`` statement.
    EXIT
        Leave the body of that ``with`` statement.
    EXIT_ASYNC
        Leave the body of that ``async with`` statement.
    ITERATE
        Take items from its result.
    EXHAUST
        Ask that result for every item it has.
    SCHEDULE
        Run its result as a task.
    FORWARD
        Pass its result to something else.
    REFER
        Name it without calling it.
    """

    CALL = "calls"
    AWAIT = "awaits"
    ENTER = "enters"
    ENTER_ASYNC = "asynchronously enters"
    EXIT = "exits"
    EXIT_ASYNC = "asynchronously exits"
    ITERATE = "iterates"
    EXHAUST = "exhausts"
    SCHEDULE = "schedules"
    FORWARD = "passes the result of"
    REFER = "refers to"


class Reach(enum.IntEnum):
    """How surely control gets to a position, in increasing order.

    Attributes
    ----------
    NO
        Control never gets there.
    DOUBTFUL
        Control may get there.
    YES
        Control gets there unless a condition says otherwise.
    """

    NO = 0
    DOUBTFUL = 1
    YES = 2


class Outcome(typ.NamedTuple):
    """How surely control leaves a call by each way out.

    Attributes
    ----------
    returns : Reach
        How surely the call returns.
    raises : Reach
        How surely the call raises an exception.
    yields : Reach
        How surely the body gets to a ``yield``.
    passes : Reach
        How surely the body ends normally without getting to a ``yield``.
    resumes : Reach
        How surely the body ends normally after a ``yield``.
    suppresses : Reach
        How surely leaving a context manager drops the body's exception.
    """

    returns: Reach
    raises: Reach
    yields: Reach = Reach.NO
    passes: Reach = Reach.NO
    resumes: Reach = Reach.NO
    suppresses: Reach = Reach.NO


#: How a context manager is left after each way to enter it.
EXIT_USES = {Use.ENTER: Use.EXIT, Use.ENTER_ASYNC: Use.EXIT_ASYNC}
#: How each use that can suspend its callee goes on to run the rest of it.
LATER_USES = {**EXIT_USES, Use.ITERATE: Use.EXHAUST}

#: The method that each use of a context manager calls.
CONTEXT_METHODS = {
    Use.ENTER: "__enter__",
    Use.EXIT: "__exit__",
    Use.ENTER_ASYNC: "__aenter__",
    Use.EXIT_ASYNC: "__aexit__",
}

#: What to expect of a call when the source does not say more.
ANY_OUTCOME = Outcome(Reach.YES, Reach.YES)


@dc.dataclass(frozen=True, slots=True)
class CallSite:
    """One use of a scanned callable, or of a value nothing identifies.

    Attributes
    ----------
    callee : FunctionInfo | ClassInfo | None
        The definition, or ``None`` when the value could be any function.
    use : Use
        What the function does with the callee.
    line : int
        The line of the use.
    is_certain : bool
        Whether the source leaves no other possibility.
    branches : tuple[Branch, ...]
        The conditions that enclose the use.
    expression : str
        The source of an unidentified callee.
    """

    callee: FunctionInfo | ClassInfo | None
    use: Use
    line: int
    is_certain: bool
    branches: tuple[Branch, ...] = ()
    expression: str = ""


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
}
_AWAITED_RUNNERS = frozenset({"asyncio.gather", "asyncio.shield", "asyncio.wait_for"})
EXITS = frozenset({"builtins.exit", "builtins.quit", "os._exit", "sys.exit"})
_TYPE_TESTS = frozenset({"builtins.isinstance", "builtins.issubclass"})


#: External functions that treat every positional argument alike.
_VARIADIC = frozenset({"asyncio.gather"})
#: Keywords that name the first parameter of a function above.
_FIRST_KEYWORDS = frozenset({"arg", "coro", "coro_or_future", "fut", "main"})


def argument_uses(
    node: ast.Call, names: set[str], use: Use
) -> cabc.Iterator[tuple[ast.expr, Use]]:
    """Yield each argument of a call to one of ``names`` with its use.

    Only the first argument is run or iterated, so a coroutine or generator in
    any other position is merely passed on.

    Parameters
    ----------
    node : ast.Call
        The call to examine.
    names : set[str]
        The external names that the callee may have.
    use : Use
        The use of the call itself.

    Yields
    ------
    tuple[ast.expr, Use]
        An argument and its use.
    """
    first = _first_argument_use(names, use)
    arguments = node.args
    if names & _TYPE_TESTS:
        arguments = [*arguments[:1], *computed_parts(arguments[1:])]
    for position, argument in enumerate(arguments):
        is_run = position == 0 or bool(names & _VARIADIC)
        yield argument, first if is_run else Use.FORWARD
    for keyword in node.keywords:
        yield keyword.value, first if keyword.arg in _FIRST_KEYWORDS else Use.FORWARD


def computed_parts(types: cabc.Iterable[ast.expr | None]) -> list[ast.expr]:
    """Return what Python computes to obtain some types.

    A class that is only named there is not called, so it is left out.

    Parameters
    ----------
    types : cabc.Iterable[ast.expr | None]
        The type expressions, with ``None`` for each absent one.

    Returns
    -------
    list[ast.expr]
        The expressions that run.
    """
    parts: list[ast.expr] = []
    pending = [*types][::-1]
    while pending:
        match pending.pop():
            case None | ast.Name():
                continue
            case ast.Attribute(value=value):
                pending.append(value)
            case ast.Tuple(elts=elements):
                pending.extend(reversed(elements))
            case ast.BinOp(left=left, right=right):
                pending += [right, left]
            case expression:
                parts.append(expression)
    return parts


def defaults(arguments: ast.arguments) -> list[ast.expr]:
    """Return the default values that a definition evaluates.

    Parameters
    ----------
    arguments : ast.arguments
        The parameters of the definition.

    Returns
    -------
    list[ast.expr]
        The defaults, without the parameters that have none.
    """
    return [*arguments.defaults, *filter(None, arguments.kw_defaults)]


def annotation_parts(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr]:
    """Return what a signature's annotations compute, if anything reads them.

    Parameters
    ----------
    node : ast.FunctionDef | ast.AsyncFunctionDef
        The definition to examine.

    Returns
    -------
    list[ast.expr]
        The expressions that run.
    """
    arguments = [item for item in ast.walk(node.args) if isinstance(item, ast.arg)]
    return computed_parts([*(item.annotation for item in arguments), node.returns])


def _first_argument_use(names: set[str], use: Use) -> Use:
    """Return what a call to one of ``names`` does with an awaitable or iterable."""
    if names & _CONSUMERS:
        return Use.ITERATE
    for name in names:
        if use in {Use.AWAIT, Use.SCHEDULE} and name in _AWAITED_RUNNERS:
            return use
        if name in _RUNNERS:
            return _RUNNERS[name]
    return Use.FORWARD


def special_methods(use: Use) -> tuple[str, ...]:
    """Return the methods that Python may call when a class is used.

    Parameters
    ----------
    use : Use
        What the code does with the result of calling the class.

    Returns
    -------
    tuple[str, ...]
        The constructors, and the methods of each protocol that applies.
    """
    constructors = ("__new__", "__init__")
    if use in EXIT_USES:
        return *constructors, CONTEXT_METHODS[use], CONTEXT_METHODS[EXIT_USES[use]]
    if use is Use.FORWARD:
        return *constructors, *CONTEXT_METHODS.values()
    return constructors
