"""Check what evaluating obligations must leave alone.

Analysis never runs application code, so a module that raises on import is
still checked. A project without obligations keeps its previous behaviour: no
call index is built, and its JSON report has no ``obligations`` key. An exit on
an unmatched exception must not hide an unmet obligation either.

The programs and configuration come from
:mod:`tests.steps.obligation_fixtures`.
"""

from __future__ import annotations

import json
import typing as typ

import pytest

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

    monkeypatch.setattr("hecate.checker.build_call_index", refuse)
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


type _Case = tuple[str, str, dict[str, str]]

_UNMET = pytest.mark.parametrize(
    "case",
    [
        (
            "async def collect(github, store): ...\n",
            "",
            {"outcome": "missing", "mark": "HEC004: ", "detail": "no reachable path"},
        ),
        (
            _CALLBACK,
            'unknown = "warn"',
            {
                "outcome": "unknown",
                "mark": "HEC004 (warning): ",
                "detail": "a call to a value that the source does not identify",
            },
        ),
    ],
    ids=["failed", "warning"],
)


def _check_with_stale_exception(
    root: Path, capsys: CaptureFixture[str], case: _Case, *flags: str
) -> str:
    """Return the report of a run that ends early on an unmatched exception."""
    collector, toml, _ = case
    write_app(root, collector)
    toml = obligation(*LOG[:2], toml) + _STALE
    flags = ("--fail-on-unmatched-ignore", *flags)
    status, report = run_obligations(root, capsys, toml, *flags)
    if status != 2:
        pytest.fail(f"exit code {status}, not 2:\n{report}")
    return report


@_UNMET
def test_unmatched_ignore_does_not_hide_the_obligation(
    tmp_path: Path, capsys: CaptureFixture[str], case: _Case
) -> None:
    """The report names the exception, and the obligation with its reason."""
    report = _check_with_stale_exception(tmp_path, capsys, case)
    expected = case[2]
    assert "hecate: unmatched ignore app.workers -> app.cli" in report, report
    assert expected["mark"] in report, report
    assert expected["detail"] in report, report


@_UNMET
def test_unmatched_ignore_keeps_the_obligation_in_json(
    tmp_path: Path, capsys: CaptureFixture[str], case: _Case
) -> None:
    """Standard output holds one document with the outcome and its reason."""
    report = _check_with_stale_exception(tmp_path, capsys, case, "--format=json")
    payload = json.loads(report[: report.rindex("}") + 1])
    (record,) = payload["obligations"]
    expected = {name: case[2][name] for name in ("outcome", "detail")}
    assert payload["status"] == "failed", payload
    assert {name: record[name] for name in expected} == expected, record


def test_unmatched_ignore_alone_prints_no_result(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """An evidenced obligation leaves the previous output unchanged."""
    write_app(tmp_path)
    status, report = run_obligations(
        tmp_path, capsys, OBLIGATIONS + _STALE, "--fail-on-unmatched-ignore"
    )
    assert (status, report) == (2, "hecate: unmatched ignore app.workers -> app.cli\n")
