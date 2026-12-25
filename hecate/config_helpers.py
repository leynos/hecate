"""Read and validate TOML values for the configuration parsers.

The readers check the type of one value each and report a :class:`ConfigError`
that names the file and table. The module also holds the validation that every
kind of named policy check shares: :meth:`_CheckKind.validate` rejects duplicate
names, and a ``default_rule_id`` equal to the rule identifier that the kind
reserves. :mod:`hecate.config_assertions` and :mod:`hecate.config_obligations`
both use it.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import typing as typ

from .policy import UNCLASSIFIED_MODULE_MODES, Severity

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


class ConfigError(ValueError):
    """Raised when a TOML configuration cannot be loaded or validated."""


@dc.dataclass(frozen=True, slots=True)
class _Loc:
    """Error-reporting location for a configuration read operation."""

    path: Path
    context: str = "tool.hecate"


def _require[T](value: object, kind: type[T], message: str) -> T:
    """Return ``value`` once it is a ``kind``, or fail with ``message``.

    The readers below share one shape -- fetch a configured entry, reject it
    when it is not the expected type, keep it otherwise -- and each supplies
    its own diagnostic. Keeping the type test here leaves the wording with the
    key that knows it, rather than restating the same test per reader.

    Parameters
    ----------
    value : object
        The configured value being read.
    kind : type[T]
        The type the value must have.
    message : str
        Diagnostic naming the offending key and the type it must hold.

    Returns
    -------
    T
        ``value``, narrowed to ``kind``.

    Raises
    ------
    ConfigError
        If ``value`` is not an instance of ``kind``.
    """
    if not isinstance(value, kind):
        raise ConfigError(message)
    return value


def _validate_dotted_strings(values: tuple[str, ...], loc: _Loc) -> None:
    """Raise ConfigError for the first value that is not a dotted identifier path."""
    for value in values:
        if _is_invalid_dotted_string(value):
            msg = f"{loc.path}: {loc.context} contains invalid dotted string {value!r}"
            raise ConfigError(msg)


def _is_invalid_dotted_string(value: str) -> bool:
    """Return whether ``value`` is not a dot-separated run of identifiers.

    Splitting on every dot subsumes the placement cases: an empty string, a
    leading or trailing dot, and an interior ``""`` each yield a segment that
    is not an identifier, so none of them needs a separate check.
    """
    return any(not segment.isidentifier() for segment in value.split("."))


def _reject_duplicates(kind: str, names: cabc.Iterable[str], path: Path) -> None:
    """Raise ConfigError when a name that identifies a result is not unique."""
    counts = collections.Counter(names)
    duplicates = sorted(name for name, count in counts.items() if count > 1)
    if duplicates:
        msg = f"{path}: duplicate {kind} names: {', '.join(duplicates)}"
        raise ConfigError(msg)


class _NamedCheck(typ.Protocol):
    """A configured check whose name identifies its results."""

    @property
    def name(self) -> str:
        """Return the configured name."""
        ...


@dc.dataclass(frozen=True, slots=True)
class _CheckKind:
    """A feature whose named checks report under their own rule identifier."""

    label: str
    feature: str
    rule_id: str

    def validate[T: _NamedCheck](
        self, checks: tuple[T, ...], *, default_rule_id: str, path: Path
    ) -> tuple[T, ...]:
        """Return the checks once their names and rule identifier are unique.

        The identifier is reserved only once a check is declared, because an
        existing project may already use it.
        """
        _reject_duplicates(self.label, (check.name for check in checks), path)
        if checks and default_rule_id == self.rule_id:
            msg = (
                f"{path}: default_rule_id {self.rule_id!r} is reserved for "
                f"{self.feature}; choose another rule identifier"
            )
            raise ConfigError(msg)
        return checks


def _read_mapping(
    data: dict[str, object], key: str, *, path: Path
) -> dict[str, object]:
    """Return the table at ``key``, failing if it is absent or not a table."""
    msg = f"{path}: missing table {key}"
    return _require(data.get(key), dict, msg)


def _read_table_list(
    value: object,
    *,
    key: str,
    path: Path,
) -> list[dict[str, object]]:
    """Validate a configured list-of-tables and return its tables.

    This checks shape only. An empty array is a well-formed table list, so a
    key that must hold at least one table states that requirement at its own
    call site rather than through a mode argument here; that keeps this helper
    answering one question instead of switching between two.

    Parameters
    ----------
    value : object
        The configured array being read.
    key : str
        Dotted configuration key naming the array, such as
        ``tool.hecate.groups``, used in every diagnostic.
    path : Path
        Configuration file the value came from, used in every diagnostic.

    Returns
    -------
    list[dict[str, object]]
        The validated tables, in configured order, possibly empty.

    Raises
    ------
    ConfigError
        If the value is not an array of tables.
    """
    tables = _require(value, list, f"{path}: {key} must be a list of tables")
    return [
        _require(item, dict, f"{path}: {key}[{index}] must be a table")
        for index, item in enumerate(tables)
    ]


def _read_string(
    data: dict[str, object],
    key: str,
    loc: _Loc,
    *,
    default: str | None = None,
) -> str:
    """Return the non-blank string at ``key``, falling back to ``default``."""
    value = data.get(key, default)
    if not isinstance(value, str) or not value.strip():
        msg = f"{loc.path}: {loc.context}.{key} must be a non-empty string"
        raise ConfigError(msg)
    return value


def _read_string_tuple(
    data: dict[str, object],
    key: str,
    loc: _Loc,
) -> tuple[str, ...]:
    """Return the non-empty string list at ``key`` as a tuple."""
    value = data.get(key)
    if not _is_non_empty_string_list(value):
        msg = f"{loc.path}: {loc.context}.{key} must be a non-empty string list"
        raise ConfigError(msg)
    return tuple(typ.cast("list[str]", value))


def _read_optional_string_tuple(
    data: dict[str, object],
    key: str,
    loc: _Loc,
) -> tuple[str, ...]:
    """Read an optional string list, defaulting to an empty tuple.

    Unlike :func:`_read_string_tuple`, an absent key is not an error and an
    empty list is accepted: this reads a list that adds behaviour when present
    rather than one the configuration must always supply.
    """
    value = data.get(key)
    if value is None:
        return ()
    if not _is_string_list(value):
        msg = f"{loc.path}: {loc.context}.{key} must be a string list"
        raise ConfigError(msg)
    return tuple(typ.cast("list[str]", value))


def _is_non_empty_string_list(value: object) -> bool:
    """Return whether ``value`` is a non-empty list of non-blank strings."""
    return isinstance(value, list) and bool(value) and _all_non_blank_strings(value)


def _is_string_list(value: object) -> bool:
    """Return whether ``value`` is a list of non-blank strings, possibly empty."""
    return isinstance(value, list) and _all_non_blank_strings(value)


def _all_non_blank_strings(value: cabc.Sequence[object]) -> bool:
    """Return whether every element is a string with non-blank content.

    The parameter is a ``Sequence`` rather than a ``list`` because the callers
    narrow with ``isinstance(value, list)``, which yields a ``list`` of unknown
    element type; a covariant supertype accepts that without a cast.
    """
    return all(isinstance(item, str) and item.strip() for item in value)


def _read_bool(data: dict[str, object], key: str, *, default: bool, path: Path) -> bool:
    """Return the boolean at ``key``, or ``default`` when the key is absent."""
    msg = f"{path}: tool.hecate.{key} must be a boolean"
    return _require(data.get(key, default), bool, msg)


@dc.dataclass(frozen=True, slots=True)
class _Choice:
    """One configuration key restricted to a documented set of values."""

    key: str
    values: tuple[str, ...]
    default: str


_UNCLASSIFIED_MODULES_CHOICE = _Choice(
    key="unclassified_modules",
    values=UNCLASSIFIED_MODULE_MODES,
    default="ignore",
)


def _read_choice(data: dict[str, object], choice: _Choice, loc: _Loc) -> str:
    """Read a key restricted to a documented set of string values.

    The permitted values are listed in the error message, so an unsupported
    value names the alternatives instead of merely reporting a type mismatch.
    """
    value = data.get(choice.key, choice.default)
    if not isinstance(value, str) or value not in choice.values:
        permitted = ", ".join(f'"{allowed}"' for allowed in choice.values)
        msg = f"{loc.path}: {loc.context}.{choice.key} must be one of {permitted}"
        raise ConfigError(msg)
    return value


def _read_severity(
    data: dict[str, object],
    key: str,
    *,
    default: Severity,
    path: Path,
) -> Severity:
    """Read a severity value, rejecting unknown names with a clear error."""
    msg = f"{path}: tool.hecate.{key} must be a string"
    value = _require(data.get(key, default.value), str, msg)
    try:
        return Severity(value)
    except ValueError as error:
        allowed = ", ".join(severity.value for severity in Severity)
        unknown = f"{path}: tool.hecate.{key} must be one of: {allowed}"
        raise ConfigError(unknown) from error
