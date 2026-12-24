"""Pin what the loader refuses in ``tool.hecate.assertions``."""

from __future__ import annotations

import typing as typ

import pytest
from config_fixtures import assert_config_rejects

if typ.TYPE_CHECKING:
    from pathlib import Path

_HEADER = """
[tool.hecate]
root_packages = ["pkg"]
{settings}
[[tool.hecate.groups]]
name = "pkg"
prefixes = ["pkg"]
allowed = ["pkg"]
"""
_VALID = {
    "name": '"One"',
    "source": '"pkg.a"',
    "target": '"pkg.b"',
    "expect": '"allowed"',
}


def _toml(*tables: dict[str, str], settings: str = "") -> str:
    """Return a policy with one assertion table per mapping of raw TOML values."""
    rendered = [
        "\n".join([
            "[[tool.hecate.assertions]]",
            *(f"{key} = {value}" for key, value in table.items()),
        ])
        for table in tables
    ]
    return "\n".join([_HEADER.format(settings=settings), *rendered])


@pytest.mark.parametrize("missing", sorted(_VALID))
def test_every_key_is_required(tmp_path: Path, missing: str) -> None:
    """An omitted key is named rather than defaulted."""
    table = {key: value for key, value in _VALID.items() if key != missing}
    assert_config_rejects(
        tmp_path, _toml(table), f"tool.hecate.assertions[0].{missing} must be"
    )


@pytest.mark.parametrize("value", ['"denied"', '"unmatched"', "true"])
def test_unknown_expectation_lists_the_choices(tmp_path: Path, value: str) -> None:
    """``unmatched`` is an outcome a project can never ask for."""
    error = assert_config_rejects(tmp_path, _toml(_VALID | {"expect": value}))
    assert error.endswith(
        'tool.hecate.assertions[0].expect must be one of "allowed", "warned", '
        '"forbidden", "ignored", "unchecked"'
    ), f"the error must list exactly the permitted choices: {error}"


@pytest.mark.parametrize("key", ["source", "target"])
def test_selector_must_be_a_dotted_name(tmp_path: Path, key: str) -> None:
    """Patterns are not selectors, so a glob fails instead of matching nothing."""
    assert_config_rejects(
        tmp_path,
        _toml(_VALID | {key: '"pkg.*"'}),
        "tool.hecate.assertions[0]",
        "'pkg.*'",
    )


def test_names_must_be_unique(tmp_path: Path) -> None:
    """A diagnostic has to identify one assertion by its name."""
    assert_config_rejects(
        tmp_path, _toml(_VALID, _VALID), "duplicate assertion names: One"
    )


def test_assertions_must_be_tables(tmp_path: Path) -> None:
    """A scalar in place of the array of tables is a configuration error."""
    assert_config_rejects(
        tmp_path,
        _toml(settings='assertions = "none"'),
        "tool.hecate.assertions must be a list of tables",
    )


def test_rule_identifier_is_reserved_once_assertions_exist(tmp_path: Path) -> None:
    """Edges and assertions may not share an identifier in one report."""
    assert_config_rejects(
        tmp_path,
        _toml(_VALID, settings='default_rule_id = "HEC003"'),
        "default_rule_id 'HEC003' is reserved",
    )
