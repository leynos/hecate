"""Exercise the published lazy import example through the public CLI."""

from __future__ import annotations

import typing as typ
from pathlib import Path

from pytest_bdd import given, scenarios, then, when

from hecate.cli import main

from .documented_examples import literal_examples
from .fixture_setup import policy_toml, write_base_package

if typ.TYPE_CHECKING:
    from _pytest.capture import CaptureFixture

scenarios("../features/literal_imports_guide.feature")


@given("the published literal import examples", target_fixture="guide_project")
def published_examples(tmp_path: Path) -> Path:
    """Build a package and policy from both marked guide examples."""
    examples = literal_examples()
    sample = tmp_path / "sample"
    write_base_package(sample)
    (sample / "adapters" / "db.py").write_text(
        'raise RuntimeError("must not execute")\n', encoding="utf-8"
    )
    (sample / "application" / "service.py").write_text(
        examples["literal-imports-python"], encoding="utf-8"
    )
    policy = policy_toml().replace(
        "[tool.hecate]", examples["literal-imports-toml"].rstrip(), 1
    )
    (tmp_path / "architecture.toml").write_text(policy, encoding="utf-8")
    return tmp_path


@when("Hecate checks the published Python example", target_fixture="guide_result")
def check_guide(guide_project: Path, capsys: CaptureFixture[str]) -> tuple[int, str]:
    """Run the CLI against the source loaded from Markdown."""
    status = main(["check", "--config", str(guide_project / "architecture.toml")])
    return status, capsys.readouterr().out


@then("the documented adapter dependency is rejected")
def guide_dependency_rejected(guide_result: tuple[int, str]) -> None:
    """Require a forbidden edge for the documented adapter."""
    status, report = guide_result
    assert status == 1, report
    assert "sample.adapters.db" in report, report
