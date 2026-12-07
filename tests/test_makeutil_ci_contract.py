"""Makefile-parser and CI contracts for the contract suite itself."""

from __future__ import annotations

import json
import re
import shutil
import subprocess  # ruff: ignore[S404]  # Contract tests run fixed local tools.
import typing as typ
from pathlib import Path

import yaml
from json_shape_fixtures import mapping, objects, text_sequence

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_MAKEUTIL_VERSION: typ.Final = "0.1.2"
_MAKEUTIL_ACTION: typ.Final = re.compile(
    r"^leynos/shared-actions/\.github/actions/install-makeutil@[0-9a-f]{40}$"
)


def _executable_path(name: str) -> str:
    """Resolve a fixed executable required by this contract suite."""
    executable = shutil.which(name)
    assert executable is not None, (
        f"{name} must be available for the Makefile contracts"
    )
    return executable


def _makefile_report() -> dict[str, object]:
    """Return Makeutil's complete, successfully parsed Makefile report."""
    completed = subprocess.run(  # ruff: ignore[S603]  # Fixed parser command.
        (_executable_path("makeutil"), "parse", "Makefile"),
        capture_output=True,
        check=True,
        cwd=REPOSITORY_ROOT,
        text=True,
    )
    report = typ.cast("dict[str, object]", json.loads(completed.stdout))
    parse = mapping(report.get("parse"), subject="Makeutil parse report")
    assert parse.get("status") == "complete", (
        f"makeutil did not complete the Makefile parse: {parse!r}"
    )
    return report


def _rule_prerequisites(target: str) -> tuple[str, ...]:
    """Return the parsed prerequisites for the sole `target` rule."""
    rules = objects(_makefile_report().get("rules"), subject="rules")
    matches = [
        rule
        for rule in rules
        if target in text_sequence(rule.get("targets"), subject="rule targets")
    ]
    assert len(matches) == 1, (
        f"expected one Makefile rule named {target!r}, found {len(matches)}"
    )
    return text_sequence(matches[0].get("prerequisites"), subject="prerequisites")


def _workflow_job(workflow_path: str, job_name: str) -> dict[str, object]:
    """Return the named job from a repository workflow."""
    workflow = yaml.safe_load((REPOSITORY_ROOT / workflow_path).read_text())
    workflow_mapping = mapping(workflow, subject=f"{workflow_path} workflow")
    jobs = mapping(workflow_mapping.get("jobs"), subject=f"{workflow_path} jobs")
    return mapping(jobs.get(job_name), subject=f"{workflow_path} job {job_name!r}")


def _sole_workflow_step(
    job_name: str,
    step_name: str,
    *,
    workflow_path: str = ".github/workflows/ci.yml",
) -> dict[str, object]:
    """Return the sole named workflow step from `job_name`."""
    steps = objects(
        _workflow_job(workflow_path, job_name).get("steps"),
        subject=f"{workflow_path} job {job_name!r} steps",
    )
    matches = [step for step in steps if step.get("name") == step_name]
    assert len(matches) == 1, (
        f"expected one {step_name!r} step in {workflow_path} job {job_name!r}, "
        f"found {len(matches)}"
    )
    return matches[0]


def _assert_makeutil_installation(step: dict[str, object], *, contract: str) -> None:
    """Assert that `step` installs the released Makeutil parser, not a build."""
    uses = step.get("uses")
    assert isinstance(uses, str), f"{contract} must use the install-makeutil action"
    assert _MAKEUTIL_ACTION.match(uses), (
        f"{contract} must use install-makeutil pinned to a full commit"
    )
    inputs = mapping(step.get("with"), subject=f"{contract} inputs")
    assert inputs.get("version") == _MAKEUTIL_VERSION, (
        f"{contract} must pin Makeutil {_MAKEUTIL_VERSION}"
    )


def test_make_test_requires_makeutil() -> None:
    """The full suite must require its parser before collecting contracts."""
    assert "makeutil" in _rule_prerequisites("test"), (
        "make test must require Makeutil before running parser-backed contracts"
    )


def test_ci_bootstraps_makeutil_for_each_full_suite() -> None:
    """CI must provision the pinned Makefile parser for each full suite."""
    for workflow_path, job_name in (
        (".github/workflows/ci.yml", "lint-test"),
        (".github/workflows/coverage-main.yml", "coverage-upload"),
    ):
        parser_step = _sole_workflow_step(
            job_name, "Install Makefile parser", workflow_path=workflow_path
        )
        _assert_makeutil_installation(
            parser_step,
            contract=f"{workflow_path} {job_name} Makeutil-install contract",
        )
