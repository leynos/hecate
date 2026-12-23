"""Exercise assertions whose target reaches several modules."""

from __future__ import annotations

import typing as typ

import pytest

from .assertion_fixtures import (
    NARROW_GROUPS,
    assertion_payload,
    policy,
    run_check,
    write_package,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_EXCEPTION = """
[[tool.hecate.ignore_imports]]
importer = "app.render"
imported = "app.prompt"
reason = "Tracked in issue 9."
"""


def _reexport_store(root: Path, barrel: str) -> None:
    """Define a class in storage and publish it through ``barrel``."""
    write_package(root)
    store = root / "app" / "storage" / "store.py"
    store.write_text("class Store: ...\n", encoding="utf-8")
    source = root / "app" / f"{barrel}.py"
    source.write_text("from app.storage.store import Store\n", encoding="utf-8")


def test_symbol_target_follows_its_reexport(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A permitted barrel cannot hide the forbidden module behind a symbol."""
    _reexport_store(tmp_path, "bootstrap")
    groups = NARROW_GROUPS | {
        "render": 'prefixes = ["app.render"]\nallowed = ["render", "root"]'
    }
    controls = (("symbol", "app.render", "app.bootstrap.Store", "forbidden"),)
    status, (record,) = assertion_payload(
        tmp_path, capsys, policy(groups, controls=controls)
    )
    assert (status, record["passed"]) == (0, True), record
    assert record["evaluated_target"] == "app.storage.store.Store", (
        "the forbidden origin behind the barrel must decide the assertion"
    )


@pytest.mark.parametrize(
    ("barrel", "actual"),
    [
        ("orphan", "unchecked"),
        ("events", "warned"),
        ("prompt", "ignored"),
        ("bootstrap", "forbidden"),
    ],
)
def test_forbidden_origin_cannot_hide_a_weaker_one(
    tmp_path: Path, capsys: CaptureFixture[str], barrel: str, actual: str
) -> None:
    """A re-exporting module must itself satisfy the prohibition."""
    groups = NARROW_GROUPS | {
        "render": 'prefixes = ["app.render"]\nallowed = ["render"]\nwarn = ["events"]',
    }
    extra = _EXCEPTION
    controls = (
        ("symbol", "app.render", f"app.{barrel}.Store", "forbidden"),
        ("module", "app.render", f"app.{barrel}", actual),
    )
    _reexport_store(tmp_path, barrel)
    _, results = assertion_payload(
        tmp_path, capsys, policy(groups, controls=controls, extra=extra)
    )
    assert [item["actual"] for item in results] == [actual, actual], (
        f"the {barrel} barrel must decide the symbol and the module alike"
    )
    assert results[0]["passed"] is (actual == "forbidden"), (
        f"only a forbidden barrel satisfies the prohibition: {results[0]}"
    )


def test_forbidden_origin_fails_a_weaker_expectation(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Expecting a gap does not excuse the violation behind it."""
    _reexport_store(tmp_path, "orphan")
    controls = (("gap", "app.render", "app.orphan.Store", "unchecked"),)
    status, (record,) = assertion_payload(tmp_path, capsys, policy(controls=controls))
    assert (status, record["actual"]) == (1, "forbidden"), (
        f"the violation must outrank the expected gap: {record}"
    )


@pytest.mark.parametrize(
    "case",
    [
        ('root_packages = ["app"]', (), "tool.hecate.root_packages"),
        (
            '[[tool.hecate.package]]\nname = "app"\nroot = "app"',
            (),
            "tool.hecate.package",
        ),
        ('root_packages = ["elsewhere"]', ("--package", "app"), "--package"),
    ],
    ids=["root-packages", "package-tables", "command-line"],
)
def test_unresolved_origin_names_the_declared_packages(
    tmp_path: Path,
    capsys: CaptureFixture[str],
    case: tuple[str, tuple[str, ...], str],
) -> None:
    """The location exists in the policy, or names the option that replaced it."""
    declaration, flags, location = case
    write_package(tmp_path)
    barrel = tmp_path / "app" / "storage" / "store.py"
    barrel.write_text("from app.absent import Store\n", encoding="utf-8")
    controls = (("gap", "app.bootstrap", "app.storage.store.Store", "allowed"),)
    toml = policy(controls=controls, settings="")
    toml = toml.replace('root_packages = ["app"]', declaration, 1)
    if flags:
        flags = (*flags, "--root", str(tmp_path / "app"))
    _, (record,) = assertion_payload(tmp_path, capsys, toml, *flags)
    _, report = run_check(tmp_path, capsys, toml, *flags)
    assert record["responsible"]["location"] == location, record
    assert f"from {location}: 'app.absent" in report, report
