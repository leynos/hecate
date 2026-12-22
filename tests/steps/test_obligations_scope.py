"""Check what evaluating obligations must leave alone."""

from __future__ import annotations

import json
import typing as typ

import pytest

from .obligation_fixtures import (
    COLLECTOR,
    MODES,
    OBLIGATIONS,
    run_obligations,
    write_app,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture


def test_application_code_never_runs(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A module that would fail on import is still analysed."""
    write_app(tmp_path, f"raise SystemExit(9)\n{COLLECTOR}")
    assert run_obligations(tmp_path, capsys, OBLIGATIONS)[0] == 0, (
        "analysis must not execute the application"
    )


def test_project_without_obligations_is_unchanged(
    tmp_path: Path, capsys: CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No index is built, no key appears, and HEC004 stays available."""

    def refuse(_discoveries: object) -> typ.NoReturn:
        """Fail if the analysis starts."""
        pytest.fail("The call index must not be built.")

    monkeypatch.setattr("hecate.wiring.build_call_index", refuse)
    write_app(tmp_path)
    status, report = run_obligations(tmp_path, capsys, MODES, "--format", "json")
    assert status == 0, report
    assert "obligations" not in json.loads(report), (
        "a project without obligations must keep its previous payload"
    )
