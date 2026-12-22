"""Loading of ``tool.hecate.assertions``."""

from __future__ import annotations

import typing as typ

from .assertions import (
    ASSERTION_RULE_ID,
    EXPECTABLE_OUTCOMES,
    AssertionOutcome,
    PolicyAssertion,
)
from .config_helpers import (
    ConfigError,
    _Choice,
    _Loc,
    _read_choice,
    _read_string,
    _read_table_list,
    _validate_dotted_strings,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

#: The empty default is not a permitted value, so an omitted key is reported
#: with the list of choices instead of being guessed.
_EXPECT_CHOICE = _Choice(key="expect", values=EXPECTABLE_OUTCOMES, default="")


def parse_assertions(
    data: dict[str, object], path: Path, *, default_rule_id: str
) -> tuple[PolicyAssertion, ...]:
    """Return the validated assertions in declared order.

    Whether a selector still names something is a question about the source
    tree, so :func:`hecate.assertions.evaluate_assertions` answers it.
    """
    tables = _read_table_list(
        data.get("assertions", []), key="tool.hecate.assertions", path=path
    )
    assertions = tuple(
        _parse_assertion(table, _Loc(path, f"tool.hecate.assertions[{index}]"))
        for index, table in enumerate(tables)
    )
    names = [assertion.name for assertion in assertions]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        msg = f"{path}: duplicate assertion names: {', '.join(duplicates)}"
        raise ConfigError(msg)
    if assertions and default_rule_id == ASSERTION_RULE_ID:
        msg = (
            f"{path}: default_rule_id {ASSERTION_RULE_ID!r} is reserved for "
            "policy assertions; choose another rule identifier"
        )
        raise ConfigError(msg)
    return assertions


def _parse_assertion(table: dict[str, object], loc: _Loc) -> PolicyAssertion:
    """Parse and validate one assertion table."""
    source = _read_string(table, "source", loc)
    target = _read_string(table, "target", loc)
    _validate_dotted_strings((source, target), loc)
    return PolicyAssertion(
        name=_read_string(table, "name", loc),
        source=source,
        target=target,
        expect=AssertionOutcome(_read_choice(table, _EXPECT_CHOICE, loc)),
    )
