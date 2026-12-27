"""Test parsing and validation of modes and obligations."""

from __future__ import annotations

import typing as typ

import pytest

from hecate.config import ConfigError, load_config
from hecate.obligations import Assumption
from tests.steps.obligation_fixtures import (
    LOG,
    MODES,
    OBLIGATIONS,
    obligation,
    write_app,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.config import HecateConfig

_ONE = obligation(*LOG[:2])


_CONTRADICTION = """
[[tool.hecate.modes]]
name = "m"
assume = [
  { function = "a.b", condition = "x", value = true },
  { function = "a.b", condition = "not x", value = true },
]
"""


def _load(root: Path, toml: str, settings: str = "") -> HecateConfig:
    """Load a minimal policy followed by ``toml``."""
    write_app(root)
    config = root / "architecture.toml"
    config.write_text(
        f'[tool.hecate]\nroot_packages = ["app"]\n{settings}\n'
        '[[tool.hecate.groups]]\nname = "app"\nprefixes = ["app"]\n'
        f'allowed = ["app"]\n{toml}',
        encoding="utf-8",
    )
    return load_config(config)


def test_obligations_keep_declared_order_and_modes(tmp_path: Path) -> None:
    """Modes are resolved by name, and omitted keys take safe defaults."""
    roadmap, log = _load(tmp_path, OBLIGATIONS).obligations
    assert (roadmap.name, log.name) == ("Roadmap worker", "Log worker"), (
        "obligations must keep their declared order"
    )
    assert [mode.name for mode in log.modes] == ["github", "no-github"], (
        "modes must keep the order the obligation lists"
    )
    assert (log.unknown, log.max_depth) == ("error", 50), (
        "omitted keys must take the safe defaults"
    )


@pytest.mark.parametrize(
    ("condition", "value", "expected"),
    [
        ("github", "true", ("github", True)),
        ("not github", "true", ("github", False)),
        ("x  is not None", "true", ("x is None", False)),
    ],
)
def test_conditions_are_normalized(
    tmp_path: Path, condition: str, value: str, expected: tuple[str, bool]
) -> None:
    """Spacing and outer negation do not affect what a condition matches."""
    toml = (
        '[[tool.hecate.modes]]\nname = "m"\nassume = [{ function = "app.cli.collect", '
        f'condition = "{condition}", value = {value} }}]\n'
        f'{_ONE}modes = ["m"]\n'
    )
    (loaded,) = _load(tmp_path, toml).obligations
    (mode,) = loaded.modes
    assert mode.assumptions == (Assumption("app.cli.collect", *expected),), (
        f"{condition!r} must be stored in its normal form"
    )


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        (_ONE + _ONE, "duplicate obligation names: Log worker"),
        (MODES + MODES, "duplicate mode names: github, no-github"),
        (obligation(*LOG[:2], 'modes = ["x"]'), "names undeclared mode 'x'"),
        (
            MODES + obligation(*LOG[:2], 'modes = ["github", "github"]'),
            "duplicate obligation mode names: github",
        ),
        (obligation(*LOG[:2], action="run"), '"call", "await", "enter"'),
        (obligation(*LOG[:2], 'unknown = "ignore"'), '"error", "warn"'),
        (obligation(*LOG[:2], "max_depth = 0"), "max_depth must be a positive"),
        (obligation(*LOG[:2], "max_depth = true"), "max_depth must be a positive"),
        (obligation("Bad", "app.*"), "invalid dotted string 'app.*'"),
        (MODES.replace('"github", v', '"if", v'), "is not a Python expression"),
        (MODES.replace("true", '"yes"'), "value must be a boolean"),
        ('[[tool.hecate.modes]]\nname = "m"\n', "must hold at least one assumption"),
        (
            _CONTRADICTION,
            "duplicate assumption names: a.b: x",
        ),
    ],
)
def test_invalid_declarations_are_rejected(
    tmp_path: Path, toml: str, message: str
) -> None:
    """Each mistake is reported as a configuration error that names it."""
    with pytest.raises(ConfigError) as caught:
        _load(tmp_path, toml)
    assert message in str(caught.value), str(caught.value)


def test_rule_identifier_is_reserved_only_when_used(tmp_path: Path) -> None:
    """HEC004 stays available to a project without obligations."""
    settings = 'default_rule_id = "HEC004"'
    assert _load(tmp_path, MODES, settings).policy.default_rule_id == "HEC004", (
        "an unused identifier must not be reserved"
    )
    with pytest.raises(ConfigError, match="reserved for production obligations"):
        _load(tmp_path, _ONE, settings)
