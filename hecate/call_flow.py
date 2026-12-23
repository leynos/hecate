"""Reachable uses of callables inside one function.

The walk follows statement order, so code after ``return``, ``raise`` or an
endless loop is not reachable, and neither is a branch that a mode's
assumptions exclude. A condition nothing decides leaves both branches
reachable. Nothing is executed and no value is computed.
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses as dc
import itertools
import typing as typ

from .call_conditions import evaluate, has_items, matches
from .call_expressions import ExpressionWalker
from .call_index import FunctionInfo, plain_assignment
from .call_refs import ExternalRef
from .call_sites import (
    CallSite,
    Outcome,
    Reach,
    Use,
    annotation_parts,
    computed_parts,
    defaults,
)
from .obligations import Branch
from .settled_names import imported_names

if typ.TYPE_CHECKING:
    import collections.abc as cabc


type _Loop = ast.While | ast.For | ast.AsyncFor


@dc.dataclass(slots=True)
class _Entry:
    """A context that a statement entered, and how its body can end."""

    sites: list[CallSite]
    #: How surely the body ends without an exception.
    calm: Reach = Reach.NO
    #: How surely the context drops an exception from the body.
    dropped: Reach = Reach.NO


class FlowWalker(ExpressionWalker):
    """Collect the reachable call sites of one function under assumptions.

    It takes the same parameters as
    :class:`~hecate.call_expressions.ExpressionWalker`.
    """

    _breaks: list[list[Reach]]
    _continues: list[Reach]
    _returns: list[Reach]
    #: The entries of ``_returns`` that a ``yield`` comes before.
    _resumed: list[Reach]

    def walk(self, *, is_entry: bool = False) -> tuple[tuple[CallSite, ...], Outcome]:
        """Walk the function body.

        Parameters
        ----------
        is_entry : bool
            Whether to stop each path at a ``yield``, as entering a context
            manager does.

        Returns
        -------
        tuple[tuple[CallSite, ...], Outcome]
            The call sites in source order, and how the body can end.
        """
        self._breaks, self._continues, self._returns = [], [], []
        self._resumed, self._yields = [], []
        self._is_entry = is_entry
        self._suite(self._function.node.body)
        end = self._recorder.reach
        yields = max(self._yields, default=Reach.NO)
        outcome = Outcome(
            returns=max([*self._returns, end]),
            raises=max(self._raises, default=Reach.NO),
            yields=yields,
            resumes=min(yields, max([*self._resumed, end])),
        )
        return tuple(self._recorder.sites), outcome

    def _suite(self, body: list[ast.stmt]) -> None:
        """Walk statements until one that control cannot pass."""
        for statement in body:
            if self._recorder.reach is Reach.NO:
                return
            self._statement(statement)

    def _statement(self, node: ast.stmt) -> None:
        """Dispatch one statement."""
        for kind, handler in _STATEMENTS.items():
            if isinstance(node, kind):
                handler(self, node)
                return
        self._children(node, Use.FORWARD)
        if not isinstance(node, ast.Pass | ast.Global | ast.Nonlocal):
            self._may_raise()

    def _expression_statement(self, node: ast.Expr) -> None:
        """Discard a value."""
        self._expression(node.value, Use.CALL)

    def _assign(self, node: ast.Assign | ast.AnnAssign) -> None:
        """Hold a plain name's value until its use, and pass on any other."""
        plain = plain_assignment(node)
        if node.value is not None:
            self._expression(node.value, Use.CALL if plain else Use.FORWARD)
        self._each(node.targets if isinstance(node, ast.Assign) else [node.target])
        if plain:
            target, value = plain
            self._names.bind(target.id, value)
        else:
            self._may_raise()

    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        """Bind the names of a function-level import."""
        self._operate([])
        for name in imported_names(node):
            self._names.bind(name)

    def _return(self, node: ast.Return) -> None:
        """Evaluate the result, then leave the function."""
        self._children(node, Use.FORWARD)
        self._returns.append(self._recorder.reach)
        if self._yields:
            self._resumed.append(self._recorder.reach)
        self._limit(Reach.NO)

    def _raise(self, node: ast.Raise) -> None:
        """Evaluate what ``raise`` carries, then stop this suite."""
        self._operate([node.exc, node.cause])
        self._limit(Reach.NO)

    def _continue(self, _node: ast.Continue) -> None:
        """Record that control can go back to the start of the loop."""
        self._continues.append(self._recorder.reach)
        self._limit(Reach.NO)

    def _break(self, _node: ast.Break) -> None:
        """Record that control can leave the innermost loop."""
        self._breaks[-1].append(self._recorder.reach)
        self._limit(Reach.NO)

    def _if(self, node: ast.If) -> None:
        """Walk each branch that the assumptions leave open."""
        self._expression(node.test, Use.CALL)
        truth = evaluate(node.test, self._assumed)
        exits: list[Reach] = []
        for body, value in ((node.body, True), (node.orelse, False)):
            if truth is not (not value):
                with self._path(exits, is_settled=truth is value):
                    self._branch(node.test, body, value=value)
        self._join(exits)

    def _branch(self, test: ast.expr, body: list[ast.stmt], *, value: bool) -> None:
        """Walk a branch with its condition recorded on every site inside."""
        with self._recorder.branch(Branch(ast.unparse(test), value, test.lineno)):
            self._suite(body)

    def _while(self, node: ast.While) -> None:
        """Walk a loop, whose end is unreachable when nothing stops it."""
        self._expression(node.test, Use.CALL)
        truth = evaluate(node.test, self._assumed)
        if truth is False:
            self._suite(node.orelse)
            return
        condition = Branch(ast.unparse(node.test), value=True, line=node.test.lineno)
        with self._recorder.branch(condition):
            exits, _ = self._iteration(node)
        if truth is not True:
            self._loop_else(node, exits)
        self._join(exits)

    def _for(self, node: ast.For | ast.AsyncFor) -> None:
        """Walk an iterable, the loop body and its ``else`` suite."""
        self._expression(node.iter, Use.ITERATE)
        found = has_items(node.iter)
        breaks: list[Reach] = []
        passes = [] if found else [self._recorder.reach]
        if found is not False:
            breaks, ends = self._iteration(node, node.target)
            passes.extend(ends)
        self._join(passes)
        self._loop_else(node, breaks)
        self._join(breaks)

    def _iteration(
        self, node: _Loop, *targets: ast.expr
    ) -> tuple[list[Reach], list[Reach]]:
        """Walk the loop body once."""
        # Return how each ``break`` leaves the loop, and each way to go on to
        # the next item.
        outer, self._continues = self._continues, []
        self._breaks.append([])
        ends: list[Reach] = []
        with self._path(ends):
            self._each(targets)
            self._suite(node.body)
        ends.extend(self._continues)
        self._continues = outer
        return self._breaks.pop(), ends

    def _loop_else(self, node: _Loop, exits: list[Reach]) -> None:
        """Walk the ``else`` suite, which every ``break`` skips."""
        with self._path(exits, is_settled=not exits):
            self._suite(node.orelse)

    def _with(self, node: ast.With | ast.AsyncWith) -> None:
        """Enter the first context, then treat any others as nested in it."""
        first, *others = node.items
        body: list[ast.stmt] = node.body
        if others:
            body = [ast.copy_location(type(node)(others, body), node)]
        use = Use.ENTER if isinstance(node, ast.With) else Use.ENTER_ASYNC
        entry = _Entry(self._enter(first.context_expr, use))
        with self._before(lambda: self._leave(entry)) as exits:
            raised = self._inside(first, body, exits)
            _, *others_out = self._ways_out()
            entry.calm = max(itertools.chain(exits, *others_out))
        # A manager can also drop an exception, and go on after the statement.
        self._join([self._recorder.reach, min(entry.dropped, raised)])

    def _enter(self, expression: ast.expr, use: Use) -> list[CallSite]:
        """Enter a context, and return each site that may have entered it."""
        start = len(self._recorder.sites)
        self._expression(expression, use)
        return [site for site in self._recorder.sites[start:] if site.use is use]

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

    def _leave(self, entry: _Entry) -> None:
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

    def _try(self, node: ast.Try | ast.TryStar) -> None:
        """Treat every handler as reachable if anything before it can raise."""
        with self._before(lambda: self._suite(node.finalbody)) as exits:
            with self._path(exits):
                with self._raising() as raised:
                    self._suite(node.body)
                self._suite(node.orelse)
            for handler in node.handlers:
                with self._path(exits):
                    self._limit(max(raised, default=Reach.NO))
                    self._each(computed_parts([handler.type]))
                    self._suite(handler.body)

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

    def _match(self, node: ast.Match) -> None:
        """Walk each case in order, stopping after one that always matches."""
        self._expression(node.subject, Use.FORWARD)
        exits: list[Reach] = []
        for case in node.cases:
            if self._case(node.subject, case, exits):
                break
        else:
            exits.append(self._recorder.reach)
        self._join(exits)

    def _case(
        self, subject: ast.expr, case: ast.match_case, exits: list[Reach]
    ) -> bool:
        """Walk a case that can match, and return whether it always does."""
        matched = matches(subject, case.pattern, self._assumed)
        if matched is False:
            return False
        if matched is None:
            self._may_raise()
        guard = case.guard or ast.Constant(value=True)
        text = f"{ast.unparse(subject)} matches {ast.unparse(case.pattern)}"
        condition = Branch(text, value=True, line=subject.lineno)
        truth = evaluate(guard, self._assumed)
        with self._path(exits), self._recorder.branch(condition):
            self._expression(guard, Use.CALL)
            if truth is False:
                self._limit(Reach.NO)
            self._suite(case.body)
        return bool(matched and truth)

    def _define(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Evaluate decorators and defaults, but not the nested body."""
        # Whether annotations run depends on the Python version.
        self._each([*node.decorator_list, *defaults(node.args)])
        with self._deferred():
            self._each(annotation_parts(node))
        self._names.bind(node.name)

    def _define_class(self, node: ast.ClassDef) -> None:
        """Evaluate a class statement, whose body has names of its own."""
        keywords = [keyword.value for keyword in node.keywords]
        self._operate([*node.decorator_list, *computed_parts([*node.bases, *keywords])])
        with self._names.region(), self._recorder.certainty(is_settled=False):
            self._suite(node.body)
        self._names.bind(node.name)

    def _assert(self, node: ast.Assert) -> None:
        """Evaluate the message only where the assertion can fail."""
        self._expression(node.test, Use.CALL)
        truth = evaluate(node.test, self._assumed)
        if node.msg is not None and truth is not True:
            branch = Branch(ast.unparse(node.test), value=False, line=node.test.lineno)
            with self._path([]), self._recorder.branch(branch):
                self._expression(node.msg, Use.FORWARD)
        if truth is not True:
            self._may_raise()
        if truth is False:
            self._limit(Reach.NO)


_STATEMENTS: dict[typ.Any, cabc.Callable[[FlowWalker, typ.Any], None]] = {
    ast.Expr: FlowWalker._expression_statement,
    (ast.Assign, ast.AnnAssign): FlowWalker._assign,
    (ast.Import, ast.ImportFrom): FlowWalker._import,
    ast.Return: FlowWalker._return,
    ast.Raise: FlowWalker._raise,
    ast.Continue: FlowWalker._continue,
    ast.Assert: FlowWalker._assert,
    # Python evaluates an alias only when something asks for its value.
    ast.TypeAlias: lambda _walker, _node: None,
    ast.Break: FlowWalker._break,
    ast.If: FlowWalker._if,
    ast.While: FlowWalker._while,
    (ast.For, ast.AsyncFor): FlowWalker._for,
    (ast.With, ast.AsyncWith): FlowWalker._with,
    (ast.Try, ast.TryStar): FlowWalker._try,
    ast.Match: FlowWalker._match,
    (ast.FunctionDef, ast.AsyncFunctionDef): FlowWalker._define,
    ast.ClassDef: FlowWalker._define_class,
}
