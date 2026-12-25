"""The vocabulary of the call analysis: uses, outcomes, and call sites.

A use decides what runs. For example, ``asyncio.run`` awaits a coroutine, but
``print`` only receives it. The walk records each use as a :class:`CallSite`,
and :mod:`hecate.path_search` compares its use with the required action.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

if typ.TYPE_CHECKING:
    from .call_index import ClassInfo, FunctionInfo
    from .obligations import Branch

#: Whether a use has an effect: settled, possible, or None for not at all.
type Certainty = bool | None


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
    KEEP
        Call it, and leave the use of its result to a later step of the walk.
        No :class:`CallSite` has this use.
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
    KEEP = "keeps the result of"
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
