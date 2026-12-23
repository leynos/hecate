"""Check what evaluating obligations must leave alone."""

from __future__ import annotations

import json
import typing as typ

import pytest

from hecate.cli import main

from .obligation_fixtures import (
    COLLECTOR,
    LOG,
    MODES,
    OBLIGATIONS,
    obligation,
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


#: An exception that no import uses.
_STALE = """
[[tool.hecate.ignore_imports]]
importer = "app.workers"
imported = "app.cli"
reason = "Already removed."
"""
_CALLBACK = "async def collect(github, store):\n    await store()\n"


@pytest.mark.parametrize(
    "case",
    [
        ("async def collect(github, store): ...\n", "", ("missing", "HEC004: ")),
        (_CALLBACK, 'unknown = "warn"', ("unknown", "HEC004 (warning): ")),
    ],
    ids=["failed", "warning"],
)
def test_unmatched_ignore_does_not_hide_the_obligation(
    tmp_path: Path, capsys: CaptureFixture[str], case: tuple[str, str, tuple[str, str]]
) -> None:
    """Exit code 2 still comes with each obligation that is not evidenced."""
    collector, toml, (outcome, marker) = case
    write_app(tmp_path, collector)
    toml = obligation(*LOG[:2], toml) + _STALE
    flag = "--fail-on-unmatched-ignore"
    status, report = run_obligations(tmp_path, capsys, toml, flag)
    assert status == 2, report
    assert "hecate: unmatched ignore app.workers -> app.cli" in report, report
    assert marker in report, report
    config = str(tmp_path / "architecture.toml")
    assert main(["check", "--config", config, flag, "--format=json"]) == 2, config
    payload = json.loads(capsys.readouterr().out)
    outcomes = [record["outcome"] for record in payload["obligations"]]
    assert (payload["status"], outcomes) == ("failed", [outcome]), (
        "JSON must carry the obligation that lacks evidence"
    )


def test_unmatched_ignore_alone_prints_no_result(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """An evidenced obligation leaves the previous output unchanged."""
    write_app(tmp_path)
    status, report = run_obligations(
        tmp_path, capsys, OBLIGATIONS + _STALE, "--fail-on-unmatched-ignore"
    )
    assert (status, report) == (2, "hecate: unmatched ignore app.workers -> app.cli\n")
