"""Walk ``with`` statements, and code that every way out must pass through.

:class:`ContextWalker` adds to :class:`~hecate.call_expressions.ExpressionWalker`
a record of each way to leave a block: by its end, an exception, ``return``,
``continue`` or ``break``. The exit code of a context manager runs only if one of
them is open. :class:`~hecate.call_flow.FlowWalker` adds the other statements and
uses the same record for ``finally``.
"""

from __future__ import annotations

import abc
import ast
import contextlib
import dataclasses as dc
import itertools
import typing as typ

from .call_expressions import ExpressionWalker
from .call_index import FunctionInfo
from .call_refs import ExternalRef
from .call_sites import CallSite, Reach, Use

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dc.dataclass(slots=True)
class _Entry:
    """A context that a statement entered, and how its body can end."""

    sites: list[CallSite]
    #: How surely the body ends without an exception.
    calm: Reach = Reach.NO
    #: How surely the context drops an exception from the body.
    dropped: Reach = Reach.NO


class ContextWalker(ExpressionWalker, abc.ABC):
    """Walk ``with`` statements, given a way to walk a suite.

    It takes the same parameters as
    :class:`~hecate.call_expressions.ExpressionWalker`.
    """

    _breaks: list[list[Reach]]
    _continues: list[Reach]
    _returns: list[Reach]

    @abc.abstractmethod
    def _suite(self, body: list[ast.stmt]) -> None:
        """Walk statements until one that control cannot pass."""

    def _with(self, node: ast.With | ast.AsyncWith) -> None:
        """Enter the first context, then treat any others as nested in it."""
        first, *others = node.items
        body: list[ast.stmt] = node.body
        if others:
            body = [ast.copy_location(type(node)(others, body), node)]
        use = Use.ENTER if isinstance(node, ast.With) else Use.ENTER_ASYNC
        entry = _Entry(self._enter(first.context_expr, use))
        with self._before(lambda: self._leave_context(entry)) as exits:
            raised = self._inside(first, body, exits)
            _, *others_out = self._ways_out()
            entry.calm = max(itertools.chain(exits, *others_out))
        # A manager can also drop an exception, and go on after the statement.
        self._join([self._recorder.reach, min(entry.dropped, raised)])

    def _inside(
        self, item: ast.withitem, body: list[ast.stmt], exits: list[Reach]
    ) -> Reach:
        """Walk what one context encloses, and return how surely it raises."""
        suppresses = self._suppresses(item.context_expr)
        path = self._path(exits, is_settled=not suppresses)
        with path, self._raising() as raised:
            self._each(filter(None, [item.optional_vars]))
            self._suite(body)
        if suppresses:
            exits.extend(raised)
        return max(raised, default=Reach.NO)

    def _leave_context(self, entry: _Entry) -> None:
        """Leave a context, noting whether it may drop an exception."""
        for site in entry.sites:
            # An exception from the body surfaces at the ``yield`` of a
            # generator, so only a calm way out shows that later code runs.
            is_generator = isinstance(site.callee, FunctionInfo)
            is_settled = entry.calm is Reach.YES or not is_generator
            left = self._recorder.leave(site, is_settled=is_settled)
            entry.dropped = max(entry.dropped, self._follow(left).suppresses)

    @contextlib.contextmanager
    def _raising(self) -> cabc.Iterator[list[Reach]]:
        """Collect how surely the code inside raises, and pass it outwards."""
        outer, self._raises = self._raises, []
        raised = self._raises
        yield raised
        self._raises = outer
        outer.extend(raised)

    def _suppresses(self, expression: ast.expr) -> bool:
        """Return whether a context lets control continue after an exception."""
        if not isinstance(expression, ast.Call):
            return False
        refs = self._resolver.resolve(expression.func, self._scope)
        return ExternalRef("contextlib.suppress") in refs

    @contextlib.contextmanager
    def _before(self, final: cabc.Callable[[], None]) -> cabc.Iterator[list[Reach]]:
        """Walk code whose ways out all lead through some final code."""
        # The final code runs if control can leave the block at all. Each way
        # out takes effect only if the final code then completes.
        outer = self._ways_out()
        self._raises, self._returns, self._continues, *self._breaks = (
            [] for _ in outer
        )
        exits: list[Reach] = []
        yield exits
        inner = self._ways_out()
        self._raises, self._returns, self._continues, *self._breaks = outer
        self._limit(max(itertools.chain(exits, *inner), default=Reach.NO))
        final()
        for kept, found in zip(outer, inner, strict=True):
            kept.extend(min(reach, self._recorder.reach) for reach in found)
        self._limit(max(exits))

    def _ways_out(self) -> list[list[Reach]]:
        """Return the record of each way to leave code other than by its end."""
        return [self._raises, self._returns, self._continues, *self._breaks]
