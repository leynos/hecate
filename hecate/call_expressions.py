"""Uses of callables in the expressions of one function.

``use`` is what the surrounding code does with an expression's value. The walk
follows evaluation order, so nothing after a call that cannot return is
recorded.
"""

from __future__ import annotations

import ast
import contextlib
import typing as typ

from .call_conditions import evaluate, links, typing_guards
from .call_index import ClassInfo, FunctionInfo
from .call_kinds import is_always_true
from .call_partials import whole_call
from .call_recording import SiteRecorder
from .call_refs import ExternalRef, InstanceRef, Scope
from .call_sites import ANY_OUTCOME, EXIT_USES, Reach, Use
from .call_syntax import argument_uses
from .known_callables import EXITS
from .obligations import Branch
from .scope_names import defaults, own_nodes
from .settled_names import SettledNames

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref
    from .call_resolution import Resolver
    from .call_sites import CallSite, Outcome

#: Uses that run methods of the value, which can raise.
_RAISING_USES = frozenset({Use.AWAIT, Use.ENTER, Use.ENTER_ASYNC, Use.ITERATE})
#: Expressions that cannot raise by themselves.
_HARMLESS = (ast.Constant, ast.Tuple, ast.List, ast.Starred)
#: Expressions that can give the result of a call without using it.
_RESULTS = (ast.Call, ast.IfExp, ast.BoolOp, ast.NamedExpr, ast.Name)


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
        self._resolver = resolver
        self._function = function
        self._scope = Scope(function.module, function)
        guards = typing_guards(own_nodes(function.node.body), resolver, self._scope)
        self._assumed = {**guards, **assumed}
        self._ends = ends
        self._raises: list[Reach] = []
        self._recorder = SiteRecorder(resolver)
        self._names = SettledNames(resolver, function)
        #: Whether the walk only uses values that it has evaluated already.
        self._is_using = False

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

    @contextlib.contextmanager
    def _using(self, *, is_using: bool) -> cabc.Iterator[None]:
        """Set whether the walk only uses values that are already evaluated."""
        outer, self._is_using = self._is_using, is_using
        yield
        self._is_using = outer

    def _dispatch(self, node: ast.expr, use: Use) -> None:
        """Dispatch one expression."""
        if self._is_using and not isinstance(node, _RESULTS):
            return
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
        is_settled = len(refs) == 1 and self._names.covers(node.func)
        if not self._is_using:
            self._receiver(node.func)
        if is_settled:
            self._arguments(node, refs[0], use)
        elif not self._is_using:
            # Something else may take the arguments, and only pass them on.
            self._each(value for value, _ in argument_uses(node, names | {""}, use))
        self._use(refs, use, node, is_settled=is_settled)
        if names & EXITS:
            self._limit(Reach.NO if is_settled else Reach.DOUBTFUL)

    def _arguments(self, node: ast.Call, callee: Ref, use: Use) -> None:
        """Evaluate every argument of a call, then use those that it runs."""
        name, made = "", None
        if isinstance(callee, ExternalRef):
            name, made = callee.name, callee.made
        whole, bound = whole_call(node, made)
        pairs = [*argument_uses(whole, {name}, use)]
        if not self._is_using:
            # Making a partial already evaluated what it binds.
            self._evaluate(pair for pair in pairs if pair[0] not in bound)
        # The callee gets them all at once, so none can keep it from another.
        exits = [self._recorder.reach]
        for argument, later in pairs:
            is_settled = bound.get(argument, self._scope) == self._scope
            certainty = self._recorder.certainty(is_settled=is_settled)
            with self._path(exits, is_settled=True), certainty:
                self._consume(argument, later)
        self._recorder.reach = min(exits)

    def _evaluate(self, pairs: cabc.Iterable[tuple[ast.expr, Use]]) -> None:
        """Walk arguments in order, before anything uses them."""
        for argument, later in pairs:
            self._expression(argument, later if later is Use.FORWARD else Use.KEEP)

    def _consume(self, argument: ast.expr, use: Use) -> None:
        """Use an argument, and all its items if the callee iterates it."""
        if use in {Use.FORWARD, Use.KEEP}:
            return
        with self._using(is_using=True):
            begun = self._enter(argument, use)
            if use is Use.ITERATE:
                self._finish(begun)

    def _use(
        self, refs: tuple[Ref, ...], use: Use, node: ast.expr, *, is_settled: bool
    ) -> None:
        """Record a use, and stop if what it runs never comes back."""
        use = Use.CALL if use is Use.KEEP else use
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

    def _either(self, node: ast.IfExp, use: Use) -> None:
        """Walk each arm of a conditional expression that can be chosen."""
        if not self._is_using:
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
        stops = isinstance(node.op, ast.Or)
        *left, last = node.values
        steps = [(each, each, self._left_use(each, use, stops=stops)) for each in left]
        self._sequence([*steps, (last, last, use)], stops=stops)

    def _left_use(self, operand: ast.expr, use: Use, *, stops: bool) -> Use:
        """Return the use of an operand that others follow."""
        # It is the result only if its truth ends the evaluation.
        if use is Use.CALL:
            return use
        truth = self._truth(operand)
        if truth is None:
            return Use.FORWARD
        return use if truth is stops else Use.CALL

    def _truth(self, test: ast.expr) -> bool | None:
        """Return the truth of an operand, if anything settles it."""
        if isinstance(test, ast.BoolOp):
            found = {self._truth(operand) for operand in test.values}
            stops = isinstance(test.op, ast.Or)
            if stops in found or None not in found:
                return stops if stops in found else not stops
        elif self._is_true_result(test):
            return True
        return evaluate(test, self._assumed)

    def _is_true_result(self, value: ast.expr) -> bool:
        """Return whether a value comes from one call that gives a true one."""
        value = value.value if isinstance(value, ast.NamedExpr) else value
        call, scope = self._held_call(value) or (value, self._scope)
        if not isinstance(call, ast.Call) or not self._names.covers(value):
            return False
        refs = self._resolver.resolve(call.func, scope)
        return is_always_true(refs, self._resolver)

    def _compare(self, node: ast.Compare, _use: Use) -> None:
        """Walk operands, which a chain skips after a false comparison."""
        self._expression(node.left, Use.FORWARD)
        pairs = zip(node.comparators, links(node), strict=True)
        self._sequence([(*pair, Use.FORWARD) for pair in pairs], stops=False)
        if not all(isinstance(operator, ast.Is | ast.IsNot) for operator in node.ops):
            self._may_raise()

    def _sequence(
        self, steps: cabc.Iterable[tuple[ast.expr, ast.expr, Use]], *, stops: bool
    ) -> None:
        """Walk operands, each with the test that decides whether to go on."""
        # Evaluation ends at the first test whose truth is ``stops``.
        is_settled = True
        with contextlib.ExitStack() as conditions:
            for operand, test, use in steps:
                exits = [] if is_settled else [self._recorder.reach]
                with self._path(exits, is_settled=is_settled):
                    self._expression(operand, use)
                self._join(exits)
                truth = self._truth(test)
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
        if use in {Use.CALL, Use.KEEP} and not self._holds(node.target, node.value):
            use = Use.FORWARD
        self._expression(node.value, use)
        if not self._is_using:
            self._names.bind(node.target.id, node.value)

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
            self._names.assign(node.id)
            return
        held = self._held_call(node)
        if held is not None and use is not Use.KEEP:
            call, scope = held
            refs = self._resolver.resolve(call.func, scope)
            self._use(refs, use, node, is_settled=self._names.covers(node))
            return
        if isinstance(node, ast.Attribute) or not self._is_bound(node):
            self._may_raise()
        self._mention(node, use)

    def _mention(self, node: ast.Name | ast.Attribute, use: Use) -> None:
        """Record what a value may be when no single call explains it."""
        with self._recorder.certainty(is_settled=False):
            for ref in self._resolver.resolve(node, self._scope):
                if isinstance(ref, FunctionInfo | ClassInfo):
                    self._recorder.append(ref, Use.REFER, node)
                elif isinstance(ref, InstanceRef) and use in EXIT_USES:
                    self._recorder.append(ref.cls, use, node)

    def _is_bound(self, node: ast.Name) -> bool:
        """Return whether a name certainly has some value here."""
        return node in self._resolver.index.shadowed or self._names.is_bound(node.id)

    def _holds(self, target: ast.Name, value: ast.expr) -> bool:
        """Return whether every use of a name leads back to one call."""
        # Without that link the value has to count as passed on, or a use that
        # runs its body would go unnoticed.
        held = self._resolver.locals(self._function).get(target.id)
        return held is value and isinstance(value, ast.Call)

    def _held_call(self, node: ast.expr) -> tuple[ast.Call, Scope] | None:
        """Return the call whose result a name holds, and where it was made."""
        index = self._resolver.index
        if not isinstance(node, ast.Name) or node in index.shadowed:
            return None
        match self._resolver.binding(node.id, self._function):
            case (function, ast.Call() as call):
                return call, Scope(function.module, function)
            case _:
                return None


_EXPRESSIONS: dict[typ.Any, cabc.Callable[[ExpressionWalker, typ.Any, Use], None]] = {
    ast.Call: ExpressionWalker._call,
    ast.Await: ExpressionWalker._await,
    ast.IfExp: ExpressionWalker._either,
    ast.BoolOp: ExpressionWalker._connective,
    ast.NamedExpr: ExpressionWalker._walrus,
    ast.Dict: ExpressionWalker._dict,
    ast.Compare: ExpressionWalker._compare,
    ast.Lambda: ExpressionWalker._lambda,
    (ast.Name, ast.Attribute): ExpressionWalker._reference,
}
