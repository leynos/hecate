"""Compare ordinary and lazy dependencies through the public CLI.

The shared sample project keeps group rules identical for both spellings.
The adapter raises if executed, so the checker must rely on static evidence.
"""

from __future__ import annotations

import json
import typing as typ

import pytest

from hecate.cli import main

from .documented_examples import literal_examples
from .fixture_setup import policy_toml, write_base_package

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Create a project with literal checking enabled in TOML.

    Returns
    -------
    Path
        The root containing the sample package and its policy.
    """
    sample = tmp_path / "sample"
    write_base_package(sample)
    adapter = sample / "adapters" / "outbound" / "db.py"
    adapter.write_text('raise RuntimeError("executed adapter")\n', encoding="utf-8")
    policy = policy_toml().replace(
        "[tool.hecate]", literal_examples()["literal-imports-toml"].rstrip(), 1
    )
    (tmp_path / "architecture.toml").write_text(policy, encoding="utf-8")
    return tmp_path


def _check(
    project: Path, capsys: CaptureFixture[str], statement: str, *flags: str
) -> tuple[int, str]:
    """Run a check with a deferred dependency on line four.

    Returns
    -------
    tuple[int, str]
        For example, an allowed dependency gives zero and a pass notice.
    """
    service = project / "sample" / "application" / "service.py"
    service.write_text(
        f"import importlib\n\ndef load():\n    {statement}\n", encoding="utf-8"
    )
    config = project / "architecture.toml"
    status = main(["check", "--config", str(config), *flags])
    return status, capsys.readouterr().out


@pytest.mark.parametrize("output", ["text", "json"])
def test_literal_matches_ordinary_import(
    project: Path, capsys: CaptureFixture[str], output: str
) -> None:
    """An adapter loaded inside a function reports the same edge at the call."""
    target = "sample.adapters.outbound.db"
    ordinary = _check(project, capsys, f"import {target}", "--format", output)
    result = _check(
        project, capsys, f'importlib.import_module("{target}")', "--format", output
    )
    assert result == ordinary, "Keep diagnostics and exit status identical."
    status, report = result
    assert status == 1, "Reject the adapter dependency."
    if output == "json":
        (edge,) = json.loads(report)["violations"]
        assert (edge["rule_id"], edge["imported"], edge["line"]) == (
            "HEC001",
            target,
            4,
        ), report
    else:
        assert "HEC001: sample.application.service:4" in report, report


@pytest.mark.parametrize(
    "statement",
    [
        'importlib.import_module("sample.domain.port")',
        "importlib.import_module(target)",
        'importlib = other\n    importlib.import_module("sample.adapters.outbound.db")',
    ],
)
def test_allowed_or_uncertain_call_passes(
    project: Path, capsys: CaptureFixture[str], statement: str
) -> None:
    """Allowed, computed and shadowed calls introduce no violations."""
    status, report = _check(project, capsys, statement)
    assert status == 0, report
    assert "architecture check passed" in report, report


def test_command_line_overrides_policy(
    project: Path, capsys: CaptureFixture[str]
) -> None:
    """Both CLI switches take precedence and omission preserves the old default."""
    statement = 'importlib.import_module("sample.adapters.outbound.db")'
    disabled, report = _check(project, capsys, statement, "--no-check-literal-imports")
    assert disabled == 0, report
    (project / "architecture.toml").write_text(policy_toml(), encoding="utf-8")
    default, report = _check(project, capsys, statement)
    assert default == 0, report
    enabled, report = _check(project, capsys, statement, "--check-literal-imports")
    assert enabled == 1, report
