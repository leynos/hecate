"""Exercise the published production obligation examples through the CLI."""

from __future__ import annotations

import typing as typ

from pytest_bdd import given, scenarios, then, when

from hecate.cli import main

from .documented_examples import OBLIGATIONS, section_examples
from .obligation_fixtures import WORKERS

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture
    from _pytest.monkeypatch import MonkeyPatch

scenarios("../features/obligations_guide.feature")


@given("the published obligation example", target_fixture="collector")
def published_collector(tmp_path: Path, monkeypatch: MonkeyPatch) -> Path:
    """Write the published collector and policy beside two real workers.

    Parameters
    ----------
    tmp_path : Path
        The project root to create.
    monkeypatch : MonkeyPatch
        The fixture that makes the project root current.

    Returns
    -------
    Path
        The published collector module.
    """
    examples = section_examples(OBLIGATIONS)
    package = tmp_path / "sample"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "workers.py").write_text(WORKERS, encoding="utf-8")
    collector = package / "main.py"
    collector.write_text(examples["obligations-python"], encoding="utf-8")
    policy = tmp_path / "architecture.toml"
    policy.write_text(examples["obligations-toml"], encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return collector


@given("the collector only constructs the log worker")
def construct_only(collector: Path) -> None:
    """Make the edit the guide describes, leaving the import in place.

    Parameters
    ----------
    collector : Path
        The collector module, which this rewrites.
    """
    text = collector.read_text(encoding="utf-8")
    entry = "    async with log_worker():\n"
    assert text.count(entry) == 1, text
    changed = text.replace(entry, "    context = log_worker()\n    if True:\n")
    collector.write_text(changed, encoding="utf-8")


@when("Hecate checks the published collector", target_fixture="guide_result")
def check_collector(
    collector: Path, capsys: CaptureFixture[str]
) -> tuple[int, list[str]]:
    """Run the command from the project root with evidence enabled.

    Parameters
    ----------
    collector : Path
        The collector module, which must exist.
    capsys : CaptureFixture[str]
        The capture that collects the report.

    Returns
    -------
    tuple[int, list[str]]
        The exit status and the lines of standard output.
    """
    assert collector.is_file(), f"the published collector must exist at {collector}"
    status = main(["check", "--config", "architecture.toml", "--show-evidence"])
    return status, capsys.readouterr().out.splitlines()


@then("every mode is evidenced")
def every_mode_passes(guide_result: tuple[int, list[str]]) -> None:
    """Require a pass and one evidence line for each obligation and mode.

    Parameters
    ----------
    guide_result : tuple[int, list[str]]
        The exit status and report lines of the documented command.
    """
    status, lines = guide_result
    assert (status, lines[0]) == (0, "hecate: architecture check passed"), lines
    assert [" evidenced in mode " in line for line in lines[1:]] == [True] * 3, (
        f"each obligation and mode needs one evidence line: {lines}"
    )


@then("the published missing line is reported first")
def published_line_matches(guide_result: tuple[int, list[str]]) -> None:
    """Compare the documented line, unwrapped, with the line the CLI prints.

    Parameters
    ----------
    guide_result : tuple[int, list[str]]
        The exit status and report lines of the documented command.
    """
    status, lines = guide_result
    documented = " ".join(section_examples(OBLIGATIONS)["obligations-output"].split())
    assert (status, lines[0]) == (1, documented), lines
