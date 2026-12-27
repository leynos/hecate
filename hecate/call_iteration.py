"""Walk the expressions that produce items or ask for them.

A generator stops at each ``yield`` until its consumer asks for another item.
What it runs before the first one happens when iteration begins, and the rest
only if the consumer goes on. Comprehensions and ``yield from`` are consumers.
"""

from __future__ import annotations

import ast
import contextlib
import typing as typ

from .call_conditions import evaluate, has_items
from .call_expressions import ExpressionWalker
from .call_sites import Reach, Use
from .obligations import Branch

if typ.TYPE_CHECKING:
    from .call_sites import CallSite

type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp

#: How surely an iterable yields, and ends without yielding, by whether it has
#: items.
_ITEMS = {
    True: (Reach.YES, Reach.NO),
    False: (Reach.NO, Reach.YES),
    None: (Reach.DOUBTFUL, Reach.DOUBTFUL),
}


class IterationWalker(ExpressionWalker):
    """Walk expressions that suspend a generator or resume one.

    It takes the same parameters as
    :class:`~hecate.call_expressions.ExpressionWalker`.
    """

    #: How surely control gets to each ``yield``.
    _yields: list[Reach]
    #: Whether the walk stops at a ``yield``.
    _is_entry: bool

    def _dispatch(self, node: ast.expr, use: Use) -> None:
        """Dispatch one expression."""
        if self._is_using and not isinstance(node, ast.GeneratorExp):
            # Every other expression here is finished once it is evaluated.
            super()._dispatch(node, use)
            return
        match node:
            case ast.Yield() | ast.YieldFrom():
                self._yield(node)
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                self._comprehension(node, use)
            case _:
                super()._dispatch(node, use)

    def _yield(self, node: ast.Yield | ast.YieldFrom) -> None:
        """Pass values out, which ends the walk of what entry runs."""
        is_delegating = isinstance(node, ast.YieldFrom)
        use = Use.ITERATE if is_delegating else Use.FORWARD
        begun = [] if node.value is None else self._enter(node.value, use)
        yields, passes = self._ways_on(node, begun)
        self._yields.append(min(self._recorder.reach, yields))
        if self._is_entry:
            self._limit(passes)
        # The caller can throw an exception in when it resumes the generator.
        self._may_raise()
        # What an inner generator runs without yielding is part of beginning it.
        if is_delegating and not self._is_entry:
            self._finish(begun)

    def _ways_on(
        self, node: ast.Yield | ast.YieldFrom, begun: list[CallSite]
    ) -> tuple[Reach, Reach]:
        """Return how surely an expression yields, and goes on without that."""
        if isinstance(node, ast.Yield):
            return Reach.YES, Reach.NO
        match node.value:
            case ast.Call(func=func) if begun and begun[-1].is_certain:
                # Arguments come first, so only the last site can be this call.
                if begun[-1].expression == ast.unparse(func):
                    outcome = self._ends(begun[-1])
                    return outcome.yields, outcome.passes
        return _ITEMS[has_items(node.value)]

    def _comprehension(self, node: _Comprehension, use: Use) -> None:
        """Walk a comprehension, whose body a generator expression defers."""
        # Python evaluates the first iterable at once. The rest of a generator
        # expression runs only when something iterates it.
        is_generator = isinstance(node, ast.GeneratorExp)
        is_deferred = is_generator and use is not Use.ITERATE
        source = node.generators[0].iter
        if is_generator and use is Use.KEEP:
            self._expression(source, use)
            return
        begun = self._enter(source, Use.FORWARD if is_deferred else Use.ITERATE)
        if is_deferred:
            begun.clear()
        exits = [] if has_items(source) and not is_deferred else [self._recorder.reach]
        ways = self._deferred() if is_deferred else self._path(exits)
        with ways, self._using(is_using=False):
            self._produce(node, begun, exits)
        self._join(exits)

    def _produce(
        self, node: _Comprehension, begun: list[CallSite], exits: list[Reach]
    ) -> None:
        """Walk what makes the items, and run the iterables to their end."""
        skips = self._clauses(node, begun)
        # A consumer of a generator expression decides whether to go on after
        # an item, but not after one that a filter rejects.
        is_generator = isinstance(node, ast.GeneratorExp)
        (exits if is_generator else skips).append(self._recorder.reach)
        self._join(skips)
        self._finish(begun)

    def _clauses(self, node: _Comprehension, begun: list[CallSite]) -> list[Reach]:
        """Walk clauses in order, stopping where no item can get any further."""
        # Return how surely control gets to each point that goes on to another
        # item without producing one. Add to ``begun`` what the clauses iterate.
        skips: list[Reach] = []
        with contextlib.ExitStack() as conditions:
            for position, clause in enumerate(node.generators):
                if position:
                    begun.extend(self._enter(clause.iter, Use.ITERATE))
                    if not has_items(clause.iter):
                        skips.append(self._recorder.reach)
                if not self._can_pass(clause, conditions, skips):
                    self._limit(Reach.NO)
                    break
            self._children(node, Use.FORWARD)
        return skips

    def _can_pass(
        self,
        clause: ast.comprehension,
        conditions: contextlib.ExitStack,
        skips: list[Reach],
    ) -> bool:
        """Walk one clause and return whether any item can get past it."""
        if has_items(clause.iter) is False:
            return False
        self._each([clause.target])
        return all(self._filter(test, conditions, skips) for test in clause.ifs)

    def _filter(
        self, test: ast.expr, conditions: contextlib.ExitStack, skips: list[Reach]
    ) -> bool:
        """Walk one filter and return whether any item can pass it."""
        self._expression(test, Use.CALL)
        truth = evaluate(test, self._assumed)
        if not truth:
            skips.append(self._recorder.reach)
        branch = Branch(ast.unparse(test), value=True, line=test.lineno)
        conditions.enter_context(self._recorder.branch(branch))
        return truth is not False
