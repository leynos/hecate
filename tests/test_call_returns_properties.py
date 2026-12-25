"""Property tests for how calls end, over generated sets of functions.

:class:`~hecate.call_returns.CallOutcomes` revisits only the functions whose
callees changed. The result must equal that of revisiting everything until
nothing changes, whichever function the search asks about first.
"""

from __future__ import annotations

import ast
import typing as typ
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st

from hecate.call_index import FunctionInfo
from hecate.call_returns import CallOutcomes
from hecate.call_sites import Outcome, Reach

if typ.TYPE_CHECKING:
    import collections.abc as cabc

type _Step = tuple[str, int]
type _Program = list[list[_Step]]

_SIZE = 4
_ENDLESS = Outcome(Reach.NO, Reach.NO)
#: How the steps that call nothing end: neither goes on to the next step.
_STEP_OUTCOMES = {"return": _ENDLESS, "raise": Outcome(Reach.NO, Reach.YES)}
_NODE = ast.FunctionDef("f", ast.arguments(), [ast.Pass()])
_FUNCTIONS = [FunctionInfo(f"m.f{n}", "m", _NODE, Path("m.py")) for n in range(_SIZE)]
_STEPS = st.tuples(
    st.sampled_from(["call", "maybe call", "return", "raise"]),
    st.integers(0, _SIZE - 1),
)
_PROGRAMS = st.lists(st.lists(_STEPS, max_size=4), min_size=_SIZE, max_size=_SIZE)


def _walk(steps: list[_Step], ask: cabc.Callable[[FunctionInfo], Outcome]) -> Outcome:
    """Return how a body made of these steps can end."""
    reach, returns, raises = Reach.YES, Reach.NO, Reach.NO
    for kind, number in steps:
        called = _STEP_OUTCOMES.get(kind) or ask(_FUNCTIONS[number])
        raises = max(raises, min(reach, called.raises))
        if kind == "return":
            returns = max(returns, reach)
        if kind != "maybe call":
            reach = min(reach, called.returns)
    return Outcome(max(returns, reach), raises)


def _settle_together(program: _Program) -> list[Outcome]:
    """Revisit every function until no result changes."""
    known = [_ENDLESS] * _SIZE
    while True:
        table = dict(zip(_FUNCTIONS, known, strict=True))
        found = [_walk(steps, table.__getitem__) for steps in program]
        if found == known:
            return found
        known = found


@given(program=_PROGRAMS, order=st.permutations(range(_SIZE)))
@example(
    program=[[("call", 1)], [("call", 0)], [("maybe call", 2)], [("raise", 0)]],
    order=[0, 1, 2, 3],
)
def test_outcomes_do_not_depend_on_the_order_of_questions(
    program: _Program, order: list[int]
) -> None:
    """Cycles settle, and each answer is the least one that fits them all."""
    bodies = dict(zip(_FUNCTIONS, program, strict=True))
    outcomes = CallOutcomes(lambda function, ask: _walk(bodies[function], ask))
    expected = _settle_together(program)
    for number in [*order, *order]:
        assert outcomes.of(_FUNCTIONS[number]) == expected[number], (
            f"f{number} in {program}"
        )
