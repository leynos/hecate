"""Load and validate ``tool.hecate.assertions``.

Reject malformed or duplicate assertions, and a ``default_rule_id`` that takes
their reserved identifier, before anything evaluates them.
:func:`hecate.config.load_config` calls :func:`parse_assertions`, and
:mod:`hecate.assertions` holds the model.
"""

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
    _reject_duplicates,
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

    Parameters
    ----------
    data : dict[str, object]
        The ``tool.hecate`` table.
    path : Path
        The configuration file, which errors name.
    default_rule_id : str
        The rule identifier the policy gives to forbidden imports.

    Returns
    -------
    tuple[PolicyAssertion, ...]
        The assertions, or an empty tuple when none is declared.

    Raises
    ------
    ConfigError
        If a table, key, or name is invalid, or ``default_rule_id`` is the
        identifier reserved for assertions.
    """
    tables = _read_table_list(
        data.get("assertions", []), key="tool.hecate.assertions", path=path
    )
    assertions = tuple(
        _parse_assertion(table, _Loc(path, f"tool.hecate.assertions[{index}]"))
        for index, table in enumerate(tables)
    )
    _reject_duplicates("assertion", (item.name for item in assertions), path)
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
