"""Three-valued evaluation of branch conditions under declared assumptions.

A mode declares the truth of some conditions. This module works out what those
declarations settle, and answers ``None`` for everything else, so that the walk
in :mod:`hecate.call_flow` keeps every branch that production could take.
"""

from __future__ import annotations

import ast
import operator
import typing as typ

from .call_refs import ExternalRef

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Scope
    from .call_resolution import Resolver

_TYPING_GUARD = ExternalRef("typing.TYPE_CHECKING")
#: Comparisons that negate another, so one assumption covers both spellings.
_NEGATED: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.IsNot: ast.Is,
    ast.NotEq: ast.Eq,
    ast.NotIn: ast.In,
}


def normalize(expression: ast.expr) -> tuple[ast.expr, bool]:
    """Strip outer negation from a condition.

    Parameters
    ----------
    expression : ast.expr
        The condition as written.

    Returns
    -------
    tuple[ast.expr, bool]
        The core expression, and whether it keeps the original sense.
    """
    is_positive = True
    while isinstance(expression, ast.UnaryOp) and isinstance(expression.op, ast.Not):
        expression, is_positive = expression.operand, not is_positive
    if isinstance(expression, ast.Compare) and len(expression.ops) == 1:
        positive = _NEGATED.get(type(expression.ops[0]))
        if positive is not None:
            core = ast.Compare(expression.left, [positive()], expression.comparators)
            return core, not is_positive
    return expression, is_positive


def evaluate(expression: ast.expr, assumed: cabc.Mapping[str, bool]) -> bool | None:
    """Return the truth of a condition under some assumptions.

    Parameters
    ----------
    expression : ast.expr
        The condition as written.
    assumed : cabc.Mapping[str, bool]
        The declared truth of each normalized condition.

    Returns
    -------
    bool | None
        The truth, or ``None`` when nothing decides it.
    """
    core, is_positive = normalize(expression)
    value = assumed.get(ast.unparse(core))
    if value is None:
        value = _structural_truth(core, assumed)
    return value if value is None else value is is_positive


def _structural_truth(core: ast.expr, assumed: cabc.Mapping[str, bool]) -> bool | None:
    """Decide constants and connectives over decided parts."""
    match core:
        case ast.Constant(value=value):
            return bool(value)
        case ast.NamedExpr(value=value):
            return evaluate(value, assumed)
        case ast.Tuple() | ast.List() | ast.Set() | ast.Dict():
            return has_items(core)
        case ast.BoolOp() | ast.Compare(ops=[_, _, *_]):
            truths = [evaluate(operand, assumed) for operand in _operands(core)]
            # An ``or`` ends at a true operand, and an ``and`` or a chained
            # comparison at a false one.
            decisive = isinstance(core, ast.BoolOp) and isinstance(core.op, ast.Or)
            if decisive in truths:
                return decisive
            return None if None in truths else not decisive
        case _:
            return None


def has_items(iterable: ast.expr) -> bool | None:
    """Return whether a literal has items.

    Parameters
    ----------
    iterable : ast.expr
        The expression that a loop iterates.

    Returns
    -------
    bool | None
        The answer, or ``None`` for anything but a literal.
    """
    match iterable:
        case ast.Constant(value=value):
            return isinstance(value, str | bytes) and bool(value)
        case ast.NamedExpr(value=value):
            return has_items(value)
        case ast.Tuple(elts=items) | ast.List(elts=items) | ast.Set(elts=items):
            unpacked = [isinstance(item, ast.Starred) for item in items]
        case ast.Dict(keys=keys):
            unpacked = [key is None for key in keys]
        case _:
            return None
    # Whatever is unpacked into a literal may itself be empty.
    return None if unpacked and all(unpacked) else bool(unpacked)


def _operands(core: ast.expr) -> cabc.Sequence[ast.expr]:
    """Return the conditions that a connective or chained comparison joins."""
    match core:
        case ast.BoolOp(values=values):
            return values
        case ast.Compare(ops=[_, _, *_]):
            return links(core)
        case _:
            return ()


def links(comparison: ast.Compare) -> list[ast.Compare]:
    """Split a chain such as ``a < b < c`` into the comparisons it joins.

    Parameters
    ----------
    comparison : ast.Compare
        The chain to split.

    Returns
    -------
    list[ast.Compare]
        One comparison for each operator, in order.
    """
    operands = [comparison.left, *comparison.comparators]
    return [
        ast.copy_location(ast.Compare(left, [operator_], [right]), left)
        for left, operator_, right in zip(
            operands[:-1], comparison.ops, operands[1:], strict=True
        )
    ]


def matches(
    subject: ast.expr, pattern: ast.pattern, assumed: cabc.Mapping[str, bool]
) -> bool | None:
    """Return whether a pattern matches its subject.

    Parameters
    ----------
    subject : ast.expr
        The subject of the ``match`` statement.
    pattern : ast.pattern
        The pattern of one ``case``.
    assumed : cabc.Mapping[str, bool]
        The declared truth of each normalized condition.

    Returns
    -------
    bool | None
        The answer, or ``None`` when nothing decides it.
    """
    match pattern:
        case ast.MatchAs(pattern=None):
            return True
        case ast.MatchAs(pattern=ast.pattern() as inner):
            return matches(subject, inner, assumed)
        case ast.MatchOr(patterns=patterns):
            found = {matches(subject, option, assumed) for option in patterns}
            return next((value for value in (True, None) if value in found), False)
        case (
            ast.MatchSingleton(value=value)
            | ast.MatchValue(value=ast.Constant(value=value))
        ):
            if isinstance(subject, ast.Constant):
                is_identity = isinstance(pattern, ast.MatchSingleton)
                compare = operator.is_ if is_identity else operator.eq
                return compare(subject.value, value)
            # A literal whose truth differs from the subject's cannot match it.
            truth = evaluate(subject, assumed)
            return None if truth in {None, bool(value)} else False
        case _:
            return None


def typing_guards(
    nodes: cabc.Iterable[ast.AST], resolver: Resolver, scope: Scope
) -> dict[str, bool]:
    """Return each spelling of ``typing.TYPE_CHECKING`` as a false assumption.

    Parameters
    ----------
    nodes : cabc.Iterable[ast.AST]
        The nodes to search.
    resolver : Resolver
        The resolver that identifies each name.
    scope : Scope
        The scope that holds the nodes.

    Returns
    -------
    dict[str, bool]
        ``False`` for each expression that names the constant.
    """
    return {
        ast.unparse(node): False
        for node in nodes
        if isinstance(node, ast.Name | ast.Attribute)
        and isinstance(node.ctx, ast.Load)
        and resolver.resolve(node, scope) == (_TYPING_GUARD,)
    }


def condition_keys(nodes: cabc.Iterable[ast.AST]) -> set[str]:
    """Return every spelling an assumption can match.

    Parameters
    ----------
    nodes : cabc.Iterable[ast.AST]
        The nodes to search.

    Returns
    -------
    set[str]
        The normalized source of each condition and of its operands.
    """
    keys: set[str] = set()
    for node in nodes:
        match node:
            case (
                ast.If(test=test)
                | ast.While(test=test)
                | ast.IfExp(test=test)
                | ast.Assert(test=test)
            ):
                keys.update(_parts(test))
            case ast.Match(subject=subject):
                keys.update(_parts(subject))
            case ast.match_case(guard=ast.expr() as guard):
                keys.update(_parts(guard))
            case ast.comprehension(ifs=filters):
                for test in filters:
                    keys.update(_parts(test))
            case ast.BoolOp() | ast.Compare(ops=[_, _, *_]):
                keys.update(_parts(node))
    return keys


def _parts(expression: ast.expr) -> cabc.Iterator[str]:
    """Yield a condition and the operands of its connectives."""
    core, _ = normalize(expression)
    yield ast.unparse(core)
    if isinstance(core, ast.NamedExpr):
        yield from _parts(core.value)
    for operand in _operands(core):
        yield from _parts(operand)
