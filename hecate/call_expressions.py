"""Uses of callables in the expressions of one function.

``use`` is what the surrounding code does with an expression's value. The walk
follows evaluation order, so nothing after a call that cannot return is
recorded.
"""

from __future__ import annotations

import ast
import contextlib
import typing as typ

from .call_conditions import evaluate, has_items, links, typing_guards
from .call_index import ClassInfo, FunctionInfo, own_nodes
from .call_recording import SiteRecorder
from .call_refs import ExternalRef, Scope
from .call_sites import ANY_OUTCOME, EXITS, Reach, Use, argument_uses, defaults
from .obligations import Branch
from .settled_names import SettledNames

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref
    from .call_resolution import Resolver
    from .call_sites import CallSite, Outcome

type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp

#: Uses that run methods of the value, which can raise.
_RAISING_USES = frozenset({Use.AWAIT, Use.ENTER, Use.ENTER_ASYNC, Use.ITERATE})
#: Expressions that cannot raise by themselves.
_HARMLESS = (ast.Constant, ast.Tuple, ast.List, ast.Starred)


class ExpressionWalker:
    """Walk expressions, tracking whether control can still get this far.

    Parameters
    ----------
    resolver : Resolver
        The resolver that identifies each callee.
    function : FunctionInfo
        The function to walk.
    assumed : cabc.Mapping[str, bool]
        The declared truth of each normalized condition.
    ends : cabc.Callable[[CallSite], Outcome]
        Tells how control can leave the use of a known callable.
    """

    def __init__(
        self,
        resolver: Resolver,
        function: FunctionInfo,
        assumed: cabc.Mapping[str, bool],
        ends: cabc.Callable[[CallSite], Outcome],
    ) -> None:
        """Start at the top of ``function`` with nothing recorded."""
        # ``ends`` tells how control can leave the use of a known callable.
        self._resolver = resolver
        self._function = function
        self._scope = Scope(function.module, function)
        nodes = own_nodes(function.node.body)
        self._assumed = {**typing_guards(nodes, resolver, self._scope), **assumed}
        self._ends = ends
        self._raises: list[Reach] = []
        self._yields: list[Reach] = []
        self._is_entry = False
        self._recorder = SiteRecorder(resolver)
        self._names = SettledNames(resolver, function)

    # Paths. The recorder holds how surely control gets to the current position.

    @contextlib.contextmanager
    def _path(
        self, exits: list[Reach], *, is_settled: bool = False
    ) -> cabc.Iterator[None]:
        """Walk one alternative and add how control leaves it to ``exits``."""
        entry = self._recorder.reach
        with contextlib.nullcontext() if is_settled else self._names.region():
            yield
        exits.append(self._recorder.reach)
        self._recorder.reach = entry

    def _join(self, exits: cabc.Iterable[Reach]) -> None:
        """Continue from alternatives, of which any may have been taken."""
        self._recorder.reach = max(exits, default=Reach.NO)

    def _limit(self, reach: Reach) -> None:
        """Continue only as surely as one more step allows."""
        self._recorder.reach = min(self._recorder.reach, reach)

    def _may_raise(self, reach: Reach = Reach.YES) -> None:
        """Note that an exception can leave the current position."""
        self._raises.append(min(self._recorder.reach, reach))

    @contextlib.contextmanager
    def _deferred(self) -> cabc.Iterator[None]:
        """Walk code that may never run, and cannot end the code around it."""
        outer, self._raises = self._raises, []
        with self._path([]), self._recorder.certainty(is_settled=False):
            yield
        self._raises = outer

    # Expressions.

    def _each(self, expressions: cabc.Iterable[ast.expr]) -> None:
        """Walk expressions whose values are passed on."""
        for expression in expressions:
            self._expression(expression, Use.FORWARD)

    def _operate(self, operands: cabc.Iterable[ast.expr | None]) -> None:
        """Walk the operands of an operation that can itself raise."""
        self._each(filter(None, operands))
        self._may_raise()

    def _children(self, node: ast.AST, use: Use) -> None:
        """Walk the expressions directly below a node."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self._expression(child, use)
            elif isinstance(child, ast.keyword):
                self._children(child, use)

    def _expression(self, node: ast.expr, use: Use) -> None:
        """Walk one expression, and note that using its value can raise."""
        self._dispatch(node, use)
        if use in _RAISING_USES:
            self._may_raise()

    def _enter(self, node: ast.expr, use: Use) -> list[CallSite]:
        """Begin a use that can suspend, and return the sites it may suspend."""
        start = len(self._recorder.sites)
        self._expression(node, use)
        return [site for site in self._recorder.sites[start:] if site.use is use]

    def _finish(self, begun: list[CallSite]) -> None:
        """Run the rest of each generator whose consumer wants every item."""
        for site in begun:
            self._follow(self._recorder.leave(site, is_settled=True))

    def _dispatch(self, node: ast.expr, use: Use) -> None:
        """Dispatch one expression."""
        for kind, handler in _EXPRESSIONS.items():
            if isinstance(node, kind):
                handler(self, node, use)
                return
        self._children(node, Use.FORWARD)
        if not isinstance(node, _HARMLESS):
            self._may_raise()

    def _call(self, node: ast.Call, use: Use) -> None:
        """Record a call after the arguments it evaluates."""
        refs = self._resolver.resolve(node.func, self._scope)
        names = {ref.name for ref in refs if isinstance(ref, ExternalRef)}
        self._receiver(node.func)
        for argument, argument_use in argument_uses(node, names, use):
            begun = self._enter(argument, argument_use)
            if argument_use is Use.ITERATE:
                self._finish(begun)
        self._use(refs, use, node, is_settled=self._names.covers(node.func))
        if names & EXITS:
            is_exit = len(refs) == 1 and self._names.covers(node.func)
            self._limit(Reach.NO if is_exit else Reach.DOUBTFUL)

    def _use(
        self, refs: tuple[Ref, ...], use: Use, node: ast.expr, *, is_settled: bool
    ) -> None:
        """Record a use, and stop if what it runs never comes back."""
        # If the use itself is in doubt, then so is everything after it.
        self._follow(self._recorder.record(refs, use, node, is_settled=is_settled))

    def _follow(self, site: CallSite | None) -> Outcome:
        """Continue as surely as control comes back from a use."""
        outcome = ANY_OUTCOME if site is None else self._ends(site)
        self._may_raise(outcome.raises)
        if site is not None:
            least = Reach.NO if site.is_certain else Reach.DOUBTFUL
            self._limit(max(least, outcome.returns))
        return outcome

    def _receiver(self, func: ast.expr) -> None:
        """Walk calls inside the callee, such as ``build().start()``."""
        while isinstance(func, ast.Attribute):
            func = func.value
        if not isinstance(func, ast.Name):
            self._expression(func, Use.FORWARD)

    def _await(self, node: ast.Await, _use: Use) -> None:
        """Await the operand, whatever happens to its result."""
        self._expression(node.value, Use.AWAIT)

    def _yield(self, node: ast.Yield | ast.YieldFrom, _use: Use) -> None:
        """Pass values out, which ends the walk of what entry runs."""
        is_delegating = isinstance(node, ast.YieldFrom)
        use = Use.ITERATE if is_delegating else Use.FORWARD
        begun = [] if node.value is None else self._enter(node.value, use)
        self._yields.append(self._recorder.reach)
        if self._is_entry:
            self._limit(Reach.NO)
        # The caller can throw an exception in when it resumes the generator.
        self._may_raise()
        if is_delegating:
            self._finish(begun)

    def _either(self, node: ast.IfExp, use: Use) -> None:
        """Walk each arm of a conditional expression that can be chosen."""
        self._expression(node.test, Use.CALL)
        truth = evaluate(node.test, self._assumed)
        exits: list[Reach] = []
        for arm, value in ((node.body, True), (node.orelse, False)):
            if truth is not (not value):
                path = self._path(exits, is_settled=truth is value)
                branch = Branch(ast.unparse(node.test), value, node.test.lineno)
                with path, self._recorder.branch(branch):
                    self._expression(arm, use)
        self._join(exits)

    def _connective(self, node: ast.BoolOp, use: Use) -> None:
        """Walk operands until one that is known to stop evaluation."""
        steps = zip(node.values, node.values, strict=True)
        self._sequence(steps, use, stops=isinstance(node.op, ast.Or))

    def _compare(self, node: ast.Compare, _use: Use) -> None:
        """Walk operands, which a chain skips after a false comparison."""
        self._expression(node.left, Use.FORWARD)
        steps = zip(node.comparators, links(node), strict=True)
        self._sequence(steps, Use.FORWARD, stops=False)
        if not all(isinstance(operator, ast.Is | ast.IsNot) for operator in node.ops):
            self._may_raise()

    def _sequence(
        self, steps: cabc.Iterable[tuple[ast.expr, ast.expr]], use: Use, *, stops: bool
    ) -> None:
        """Walk operands, each with the test that decides whether to go on."""
        # Evaluation ends at the first test whose truth is ``stops``.
        is_settled = True
        with contextlib.ExitStack() as conditions:
            for operand, test in steps:
                exits = [] if is_settled else [self._recorder.reach]
                with self._path(exits, is_settled=is_settled):
                    self._expression(operand, use)
                self._join(exits)
                truth = evaluate(test, self._assumed)
                if truth is stops:
                    return
                if truth is None:
                    is_settled = False
                    branch = Branch(ast.unparse(test), not stops, operand.lineno)
                    conditions.enter_context(self._recorder.branch(branch))

    def _dict(self, node: ast.Dict, _use: Use) -> None:
        """Walk each key with its value, in the order Python evaluates them."""
        pairs = zip(node.keys, node.values, strict=True)
        self._operate(operand for pair in pairs for operand in pair)

    def _walrus(self, node: ast.NamedExpr, use: Use) -> None:
        """Use the value directly, as well as binding it."""
        self._expression(node.value, use)
        self._names.bind(node.target.id, node.value)

    def _comprehension(self, node: _Comprehension, use: Use) -> None:
        """Walk a comprehension, whose body a generator expression defers."""
        # Python evaluates the first iterable at once. The rest of a generator
        # expression runs only when something iterates it.
        is_generator = isinstance(node, ast.GeneratorExp)
        is_deferred = is_generator and use is not Use.ITERATE
        source = node.generators[0].iter
        begun = self._enter(source, Use.FORWARD if is_deferred else Use.ITERATE)
        exits = [] if has_items(source) and not is_deferred else [self._recorder.reach]
        with self._deferred() if is_deferred else self._path(exits):
            skips = self._clauses(node, begun)
            # A consumer of a generator expression decides whether to go on
            # after an item, but not after one that a filter rejects.
            if is_generator:
                exits.append(self._recorder.reach)
            else:
                skips.append(self._recorder.reach)
            self._join(skips)
            self._finish(begun)
        self._join(exits)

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

    def _lambda(self, node: ast.Lambda, _use: Use) -> None:
        """Walk the defaults, then a deferred body that may never run."""
        self._each(defaults(node.args))
        with self._deferred():
            self._expression(node.body, Use.FORWARD)

    def _reference(self, node: ast.Name | ast.Attribute, use: Use) -> None:
        """Record a held call's use, or a callable mentioned without a call."""
        if isinstance(node, ast.Attribute):
            self._receiver(node)
        elif not isinstance(node.ctx, ast.Load):
            return
        held = self._held_call(node)
        if held is not None:
            refs = self._resolver.resolve(held.func, self._scope)
            self._use(refs, use, node, is_settled=self._names.covers(node))
            return
        if isinstance(node, ast.Attribute) or not self._is_local(node.id):
            self._may_raise()
        with self._recorder.certainty(is_settled=False):
            for ref in self._resolver.resolve(node, self._scope):
                if isinstance(ref, FunctionInfo | ClassInfo):
                    self._recorder.append(ref, Use.REFER, node)

    def _is_local(self, name: str) -> bool:
        """Return whether a function binds the name itself."""
        return name in self._resolver.locals(self._function)

    def _held_call(self, node: ast.expr) -> ast.Call | None:
        """Return the call whose result a local name holds."""
        if not isinstance(node, ast.Name):
            return None
        value = self._resolver.locals(self._function).get(node.id)
        if isinstance(value, ast.Await):
            return None
        return value if isinstance(value, ast.Call) else None


_EXPRESSIONS: dict[typ.Any, cabc.Callable[[ExpressionWalker, typ.Any, Use], None]] = {
    ast.Call: ExpressionWalker._call,
    ast.Await: ExpressionWalker._await,
    (ast.Yield, ast.YieldFrom): ExpressionWalker._yield,
    ast.IfExp: ExpressionWalker._either,
    ast.BoolOp: ExpressionWalker._connective,
    ast.NamedExpr: ExpressionWalker._walrus,
    ast.Dict: ExpressionWalker._dict,
    ast.Compare: ExpressionWalker._compare,
    ast.Lambda: ExpressionWalker._lambda,
    (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp): (
        ExpressionWalker._comprehension
    ),
    (ast.Name, ast.Attribute): ExpressionWalker._reference,
}
