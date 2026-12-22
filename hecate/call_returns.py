"""How calls to scanned functions can end.

Code after a call to a helper that always raises is not reachable. After a
helper that can only loop or call itself again, neither is the ``finally``
suite around the call.
"""

from __future__ import annotations

import collections
import typing as typ

from .call_sites import Outcome, Reach

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import FunctionInfo

    #: Walk one function, given what is known so far about the ones it calls.
    type Walk = cabc.Callable[
        [FunctionInfo, cabc.Callable[[FunctionInfo], Outcome]], Outcome
    ]

_ENDLESS = Outcome(Reach.NO, Reach.NO)


class CallOutcomes:
    """Decide on demand how a call to each function can end.

    Parameters
    ----------
    walk : Walk
        Tells how one body can end, given how its callees end.
    """

    def __init__(self, walk: Walk) -> None:
        """Start with nothing decided."""
        self._walk = walk
        self._settled: dict[FunctionInfo, Outcome] = {}

    def of(self, function: FunctionInfo) -> Outcome:
        """Return how a call to ``function`` can end.

        Parameters
        ----------
        function : FunctionInfo
            The function that is called.

        Returns
        -------
        Outcome
            How surely the call returns, and how surely it raises.
        """
        if function not in self._settled:
            self._settle(function)
        return self._settled[function]

    def _settle(self, root: FunctionInfo) -> None:
        """Decide a function together with every undecided one it depends on."""
        # Each starts as endless, and is raised only when a walk finds a way
        # out. A function that needs its own result therefore stays there.
        found = {root: _ENDLESS}
        callers: collections.defaultdict[FunctionInfo, set[FunctionInfo]]
        callers = collections.defaultdict(set)
        pending = [root]
        while pending:
            function = pending.pop()

            def ask(callee: FunctionInfo, caller: FunctionInfo = function) -> Outcome:
                """Return the present answer, and note who depends on it."""
                if callee in self._settled:
                    return self._settled[callee]
                callers[callee].add(caller)
                if callee not in found:
                    found[callee] = _ENDLESS
                    pending.append(callee)
                return found[callee]

            known, result = found[function], self._walk(function, ask)
            joined = Outcome(*map(max, known, result, strict=True))
            if joined != known:
                found[function] = joined
                pending.extend(callers[function])
        self._settled.update(found)
