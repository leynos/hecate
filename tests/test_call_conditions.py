"""Test three-valued condition evaluation of branch conditions."""

from __future__ import annotations

import ast
import operator
import typing as typ

import pytest
from hypothesis import given
from hypothesis import strategies as st

from hecate.call_conditions import condition_keys, evaluate, normalize

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _truth(source: str, **assumed: bool) -> bool | None:
    """Evaluate source text under assumptions about bare names."""
    return evaluate(ast.parse(source, mode="eval").body, assumed)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("ready", True),
        ("not ready", False),
        ("not not ready", True),
        ("other", None),
        ("not other", None),
        ("ready or other", True),
        ("ready and other", None),
        ("other and not ready", False),
        ("other or not ready", None),
        ("0", False),
        ("typing.TYPE_CHECKING", None),
        ("(copy := ready)", True),
    ],
)
def test_partial_knowledge_decides_only_what_it_implies(
    source: str, *, expected: bool | None
) -> None:
    """An undecided operand matters only when the decided one does not settle it."""
    assert _truth(source, ready=True) is expected, source


@pytest.mark.parametrize(
    ("assumed", "written"),
    [
        ("x is None", "x is not None"),
        ("x == 1", "x != 1"),
        ("x in y", "x not in y"),
    ],
)
def test_negated_comparison_shares_one_assumption(assumed: str, written: str) -> None:
    """One declared value covers both spellings of a comparison."""
    expression = ast.parse(written, mode="eval").body
    assert evaluate(expression, {assumed: True}) is False, written
    assert evaluate(expression, {assumed: False}) is True, written


def test_chained_comparison_joins_its_links() -> None:
    """One false link settles a chain, and one true link does not."""
    chain = ast.parse("x is not None is y", mode="eval").body
    assert evaluate(chain, {"x is None": True}) is False, (
        "a false first link must settle the chain"
    )
    assert evaluate(chain, {"x is None": False}) is None, (
        "a true first link must leave the chain undecided"
    )
    assert evaluate(chain, {"x is None": False, "None is y": True}) is True, (
        "two true links must make the chain true"
    )
    assert {"x is None", "None is y"} <= condition_keys([chain]), (
        "each link must be an assumable condition"
    )


def test_condition_keys_cover_connective_operands() -> None:
    """Each operand can be assumed on its own, and other expressions cannot."""
    tree = ast.parse(
        "if a and not b:\n    c()\nd = e or f\ng\n[h for h in i if j]\nassert k"
    )
    keys = condition_keys(ast.walk(tree))
    assert keys == {"a and (not b)", "a", "b", "e or f", "e", "f", "j", "k"}, (
        f"only connective operands are separate conditions: {keys}"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("match a:\n    case False: ...", {"a"}),
        ("match a and b:\n    case False: ...", {"a and b", "a", "b"}),
        ("if (c := a.b): ...", {"(c := a.b)", "a.b"}),
        ("if not (c := a) or b: ...", {"not (c := a) or b", "(c := a)", "a", "b"}),
    ],
    ids=["subject", "compound-subject", "named", "nested-named"],
)
def test_every_evaluated_condition_can_be_assumed(
    source: str, expected: set[str]
) -> None:
    """Match subjects and named values are decided by assumptions too."""
    keys = condition_keys(ast.walk(ast.parse(source)))
    assert keys == expected, f"unexpected conditions: {keys}"


type _Names = tuple[bool, bool, bool]
type _Case = tuple[str, cabc.Callable[[_Names], bool]]

_LEAVES: list[_Case] = [
    ("a", operator.itemgetter(0)),
    ("b", operator.itemgetter(1)),
    ("c", operator.itemgetter(2)),
    ("True", lambda _names: True),
    ("False", lambda _names: False),
]


def _negated(case: _Case) -> _Case:
    """Pair ``not`` in source text with the same operation on the value."""
    source, value = case
    return f"(not {source})", lambda names: not value(names)


def _joined(left: _Case, word: str, right: _Case) -> _Case:
    """Pair a connective in source text with the same operation on values."""
    combine = all if word == "and" else any
    return (
        f"({left[0]} {word} {right[0]})",
        lambda names: combine((left[1](names), right[1](names))),
    )


_CASES = st.recursive(
    st.sampled_from(_LEAVES),
    lambda inner: st.one_of(
        inner.map(_negated),
        st.builds(_joined, inner, st.sampled_from(["and", "or"]), inner),
    ),
    max_leaves=8,
)


@given(case=_CASES, names=st.tuples(st.booleans(), st.booleans(), st.booleans()))
def test_complete_assumptions_agree_with_boolean_logic(
    case: _Case, names: _Names
) -> None:
    """With every name decided, the result is the ordinary Boolean value."""
    source, value = case
    assert _truth(source, **dict(zip("abc", names, strict=True))) is value(names), (
        source
    )


@given(
    case=_CASES,
    names=st.tuples(st.booleans(), st.booleans(), st.booleans()),
    known=st.sets(st.sampled_from("abc")),
)
def test_partial_assumptions_never_contradict_a_completion(
    case: _Case, names: _Names, known: set[str]
) -> None:
    """A result that some names settle holds whatever the others are."""
    source, value = case
    assumed = dict(zip("abc", names, strict=True))
    partial = _truth(source, **{name: assumed[name] for name in known})
    assert partial in {None, value(names)}, f"{source} with {sorted(known)} known"


@given(case=_CASES, names=st.tuples(st.booleans(), st.booleans(), st.booleans()))
def test_normalizing_keeps_the_truth_of_a_condition(case: _Case, names: _Names) -> None:
    """The core and its sense together equal the original condition."""
    source, value = case
    core, is_positive = normalize(ast.parse(source, mode="eval").body)
    truth = evaluate(core, dict(zip("abc", names, strict=True)))
    assert truth is (value(names) is is_positive), source
    opposite = normalize(ast.parse(f"not {source}", mode="eval").body)
    assert (ast.dump(opposite[0]), opposite[1]) == (
        ast.dump(core),
        not is_positive,
    ), f"negating {source} must only change its sense"
