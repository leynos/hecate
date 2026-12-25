"""Exercise the published policy assertion examples through the public CLI."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import yaml
from pytest_bdd import given, scenarios, then, when

from hecate.cli import main

from .documented_examples import POLICY_ASSERTIONS, section_examples
from .fixture_setup import write_base_package

if typ.TYPE_CHECKING:
    from _pytest.capture import CaptureFixture
    from _pytest.monkeypatch import MonkeyPatch

scenarios("../features/policy_assertions_guide.feature")


@given("the published policy assertion example", target_fixture="policy_path")
def published_policy(tmp_path: Path, monkeypatch: MonkeyPatch) -> Path:
    """Write the published policy beside a package that imports nothing.

    Parameters
    ----------
    tmp_path : Path
        The project root to create.
    monkeypatch : MonkeyPatch
        The fixture that makes the project root current.

    Returns
    -------
    Path
        The published policy file.
    """
    write_base_package(tmp_path / "sample")
    path = tmp_path / "architecture.toml"
    path.write_text(
        section_examples(POLICY_ASSERTIONS)["policy-assertions-toml"], encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    return path


@given("the application group also allows adapters")
def widen_application(policy_path: Path) -> None:
    """Make the one-word edit the guide describes.

    Parameters
    ----------
    policy_path : Path
        The published policy file, which this rewrites.
    """
    text = policy_path.read_text(encoding="utf-8")
    grant = 'allowed = ["application"]'
    assert text.count(grant) == 1, text
    widened = text.replace(grant, 'allowed = ["application", "adapter"]')
    policy_path.write_text(widened, encoding="utf-8")


@when("Hecate checks the published policy", target_fixture="guide_result")
def check_published_policy(
    policy_path: Path, capsys: CaptureFixture[str]
) -> tuple[int, str]:
    """Run the command from the project root, as the guide does.

    Parameters
    ----------
    policy_path : Path
        The policy file to check.
    capsys : CaptureFixture[str]
        The capture that collects the report.

    Returns
    -------
    tuple[int, str]
        The exit status and standard output.
    """
    status = main(["check", "--config", policy_path.name])
    return status, capsys.readouterr().out


@then("the published policy passes")
def published_policy_passes(guide_result: tuple[int, str]) -> None:
    """Require a clean run for the unmodified example.

    Parameters
    ----------
    guide_result : tuple[int, str]
        The exit status and report of the documented command.
    """
    assert guide_result == (0, "hecate: architecture check passed\n"), (
        f"the published policy must pass cleanly: {guide_result}"
    )


@then("the published failure line is the whole report")
def published_failure_matches(guide_result: tuple[int, str]) -> None:
    """Compare the documented line, unwrapped, with the line the CLI prints.

    Parameters
    ----------
    guide_result : tuple[int, str]
        The exit status and report of the documented command.
    """
    status, report = guide_result
    documented = " ".join(
        section_examples(POLICY_ASSERTIONS)["policy-assertions-output"].split()
    )
    assert (status, report) == (1, f"{documented}\n"), (
        f"the guide documents {documented!r} with status 1, not {guide_result}"
    )


@given("the published workflow example", target_fixture="workflow")
def published_workflow() -> dict[str, typ.Any]:
    """Parse the published workflow.

    Returns
    -------
    dict[str, typing.Any]
        The workflow document.
    """
    return yaml.safe_load(section_examples(POLICY_ASSERTIONS)["policy-assertions-ci"])


@then("the workflow runs Hecate against the pull request head")
def workflow_checks_head(workflow: dict[str, typ.Any]) -> None:
    """Require both the head checkout and the check command.

    Parameters
    ----------
    workflow : dict[str, typing.Any]
        The published workflow document.
    """
    steps = workflow["jobs"]["architecture"]["steps"]
    assert steps[0]["with"]["ref"] == "${{ github.event.pull_request.head.sha }}", (
        f"the workflow must check out the pull request head: {steps[0]}"
    )
    assert "hecate check --config architecture.toml" in steps[-1]["run"], (
        f"the last step must run the documented command: {steps[-1]}"
    )
