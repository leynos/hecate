"""Load and validate ``tool.hecate.modes`` and ``tool.hecate.obligations``.

Reject malformed or duplicate tables, undeclared modes, and conditions that are
not Python expressions, before any source is parsed.
:func:`hecate.config.load_config` calls :func:`parse_obligations`, and
:mod:`hecate.obligations` holds the model.
"""

from __future__ import annotations

import ast
import typing as typ

from .call_conditions import normalize
from .config_helpers import (
    ConfigError,
    _CheckKind,
    _Choice,
    _Loc,
    _read_choice,
    _read_optional_string_tuple,
    _read_string,
    _read_table_list,
    _reject_duplicates,
    _require,
    _validate_dotted_strings,
)
from .obligations import (
    OBLIGATION_RULE_ID,
    Action,
    Assumption,
    Mode,
    Obligation,
    UnknownSeverity,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

_CHECK_KIND = _CheckKind("obligation", "production obligations", OBLIGATION_RULE_ID)
_ACTION_CHOICE = _Choice(
    key="action", values=tuple(action.value for action in Action), default=""
)
_UNKNOWN_CHOICE = _Choice(key="unknown", values=("error", "warn"), default="error")
_DEFAULT_MAX_DEPTH = 50


def parse_obligations(
    data: dict[str, object], path: Path, *, default_rule_id: str
) -> tuple[Obligation, ...]:
    """Return the validated obligations in declared order.

    Whether a name exists in the source is left to
    :func:`hecate.wiring.evaluate_obligations`.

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
    tuple[Obligation, ...]
        The obligations, or an empty tuple when none is declared.

    Raises
    ------
    ConfigError
        If a mode, assumption, or obligation is invalid, or
        ``default_rule_id`` is the identifier reserved for obligations.
    """
    modes = _parse_modes(data, path)
    key = "tool.hecate.obligations"
    tables = _read_table_list(data.get("obligations", []), key=key, path=path)
    obligations = tuple(
        _parse_obligation(table, modes, _Loc(path, f"{key}[{index}]"))
        for index, table in enumerate(tables)
    )
    return _CHECK_KIND.validate(obligations, default_rule_id=default_rule_id, path=path)


def _parse_modes(data: dict[str, object], path: Path) -> dict[str, Mode]:
    """Return the declared modes by name."""
    key = "tool.hecate.modes"
    tables = _read_table_list(data.get("modes", []), key=key, path=path)
    modes = [
        _parse_mode(table, _Loc(path, f"{key}[{index}]"))
        for index, table in enumerate(tables)
    ]
    _reject_duplicates("mode", (mode.name for mode in modes), path)
    return {mode.name: mode for mode in modes}


def _parse_mode(table: dict[str, object], loc: _Loc) -> Mode:
    """Parse one mode and reject two values for the same condition."""
    key = f"{loc.context}.assume"
    tables = _read_table_list(table.get("assume", []), key=key, path=loc.path)
    if not tables:
        msg = f"{loc.path}: {key} must hold at least one assumption"
        raise ConfigError(msg)
    assumptions = tuple(
        _parse_assumption(item, _Loc(loc.path, f"{key}[{index}]"))
        for index, item in enumerate(tables)
    )
    _reject_duplicates(
        "assumption", (f"{a.function}: {a.expression}" for a in assumptions), loc.path
    )
    return Mode(_read_string(table, "name", loc), assumptions)


def _parse_assumption(table: dict[str, object], loc: _Loc) -> Assumption:
    """Parse one condition, moving any outer negation into its value."""
    function = _read_string(table, "function", loc)
    _validate_dotted_strings((function,), loc)
    condition = _read_string(table, "condition", loc)
    try:
        expression = ast.parse(condition.strip(), mode="eval").body
    except SyntaxError as error:
        msg = f"{loc.path}: {loc.context}.condition is not a Python expression"
        raise ConfigError(msg) from error
    message = f"{loc.path}: {loc.context}.value must be a boolean"
    value = _require(table.get("value"), bool, message)
    core, is_positive = normalize(expression)
    return Assumption(function, ast.unparse(core), value is is_positive)


def _parse_obligation(
    table: dict[str, object], modes: dict[str, Mode], loc: _Loc
) -> Obligation:
    """Parse and validate one obligation table."""
    root = _read_string(table, "root", loc)
    target = _read_string(table, "target", loc)
    _validate_dotted_strings((root, target), loc)
    selected = _read_optional_string_tuple(table, "modes", loc)
    unknown = [name for name in selected if name not in modes]
    if unknown:
        msg = f"{loc.path}: {loc.context}.modes names undeclared mode {unknown[0]!r}"
        raise ConfigError(msg)
    _reject_duplicates("obligation mode", selected, loc.path)
    return Obligation(
        name=_read_string(table, "name", loc),
        root=root,
        target=target,
        action=Action(_read_choice(table, _ACTION_CHOICE, loc)),
        modes=tuple(modes[name] for name in selected),
        unknown=typ.cast("UnknownSeverity", _read_choice(table, _UNKNOWN_CHOICE, loc)),
        max_depth=_read_depth(table, loc),
    )


def _read_depth(table: dict[str, object], loc: _Loc) -> int:
    """Return the positive traversal bound. TOML booleans are not integers."""
    value = table.get("max_depth", _DEFAULT_MAX_DEPTH)
    is_integer = isinstance(value, int) and not isinstance(value, bool)
    if not is_integer or value < 1:
        msg = f"{loc.path}: {loc.context}.max_depth must be a positive integer"
        raise ConfigError(msg)
    return value
