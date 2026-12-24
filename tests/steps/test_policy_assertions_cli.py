"""Exercise declared policy assertions through the public CLI."""

from __future__ import annotations

import dataclasses as dc
import json
import typing as typ

import pytest

from hecate.cli import main

from .assertion_fixtures import (
    CONTROLS,
    NARROW_GROUPS,
    assertion_payload,
    policy,
    run_check,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_STORAGE = "Rendering stays independent of storage"


def _single(
    source: str, target: str, expect: str
) -> tuple[tuple[str, str, str, str], ...]:
    """Return one control named for the pair it asserts."""
    return ((f"{source} to {target}", source, target, expect),)


def test_narrow_policy_satisfies_every_control(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Three prohibitions and one permission hold without any such import."""
    status, report = run_check(tmp_path, capsys, policy())
    assert (status, report) == (0, "hecate: architecture check passed\n"), (
        "the narrow policy must satisfy every control"
    )
    sources = [path.read_text(encoding="utf-8") for path in tmp_path.rglob("*.py")]
    assert not any(sources), "The fixture must contain no source at all."


@pytest.mark.parametrize(
    ("grant", "failed"),
    [
        (("prompt", "web"), "Prompts stay independent of HTTP"),
        (("render", "storage"), _STORAGE),
        (("events", "lody"), "Events stay independent of Lody"),
    ],
)
def test_widening_one_group_fails_its_prohibition(
    tmp_path: Path,
    capsys: CaptureFixture[str],
    grant: tuple[str, str],
    failed: str,
) -> None:
    """A grant added to configuration alone fails exactly the matching control."""
    group, granted = grant
    widened = NARROW_GROUPS | {
        group: f'prefixes = ["app.{group}"]\nallowed = ["{group}", "{granted}"]'
    }
    status, results = assertion_payload(tmp_path, capsys, policy(widened))
    assert status == 1, results
    assert [item["assertion"] for item in results if not item["passed"]] == [failed], (
        f"granting {granted} to {group} must fail only its own control"
    )


def test_same_group_access_can_break_a_prohibition(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Folding storage into the rendering group permits the edge, as reviewed."""
    merged = NARROW_GROUPS | {
        "render": 'prefixes = ["app.render", "app.storage"]\nallowed = ["render"]',
        "root": 'prefixes = ["app.bootstrap"]\nallowed = ["root", "render", "lody"]',
    }
    del merged["storage"]
    status, results = assertion_payload(tmp_path, capsys, policy(merged))
    (failure,) = [item for item in results if not item["passed"]]
    assert (status, failure["assertion"], failure["actual"]) == (
        1,
        _STORAGE,
        "allowed",
    ), "the merged group must permit the edge the control forbids"
    assert failure["source_group"]["name"] == failure["target_group"]["name"], (
        "both endpoints must belong to the merged group"
    )


def test_group_without_self_grant_forbids_its_own_members(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Sharing a group confers nothing unless the group lists itself."""
    groups = NARROW_GROUPS | {
        "storage": 'prefixes = ["app.storage"]\nallowed = ["lody"]'
    }
    controls = _single("app.storage", "app.storage.store", "forbidden")
    status, report = run_check(tmp_path, capsys, policy(groups, controls=controls))
    assert status == 0, report


def test_removing_a_grant_fails_the_permission(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The composition root loses storage and only its own control fails."""
    narrowed = NARROW_GROUPS | {
        "root": 'prefixes = ["app.bootstrap"]\nallowed = ["root", "lody"]'
    }
    status, report = run_check(tmp_path, capsys, policy(narrowed))
    assert status == 1, report
    config = tmp_path / "architecture.toml"
    assert report == (
        f"HEC003: assertion 'Bootstrap wires storage' failed "
        f"({config}: tool.hecate.assertions[3]): app.bootstrap -> "
        "app.storage.store expected allowed, got forbidden (root -> storage) "
        "from tool.hecate.groups[0].allowed: group 'root' does not list "
        "'storage' in allowed or warn\n"
    ), "the report must hold only the failed permission"


def test_first_matching_group_decides(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """An earlier, narrower prefix takes the module from the broader group."""
    groups = {
        "exception": 'prefixes = ["app.storage.store"]\nallowed = ["exception"]',
        "everything": 'prefixes = ["app"]\nallowed = ["everything"]',
    }
    controls = (
        *_single("app.render", "app.storage", "allowed"),
        *_single("app.render", "app.storage.store", "forbidden"),
    )
    status, results = assertion_payload(
        tmp_path, capsys, policy(groups, controls=controls)
    )
    assert status == 0, results
    assert [item["target_group"] for item in results] == [
        {
            "name": "everything",
            "prefix": "app",
            "location": "tool.hecate.groups[1].prefixes[0]",
        },
        {
            "name": "exception",
            "prefix": "app.storage.store",
            "location": "tool.hecate.groups[0].prefixes[0]",
        },
    ], "the first group with a matching prefix must classify each target"


@pytest.mark.parametrize(
    "selectors",
    [
        ("app.gone", "app.storage.store", "source 'app.gone' is not a scanned module"),
        ("app.render", "app.storage.gone", "target 'app.storage.gone' matches no"),
        ("falcon", "app.render", "source 'falcon' is not a scanned module"),
    ],
)
@pytest.mark.parametrize("expect", ["allowed", "forbidden", "unchecked"])
def test_stale_selector_fails_whatever_was_expected(
    tmp_path: Path,
    capsys: CaptureFixture[str],
    selectors: tuple[str, str, str],
    expect: str,
) -> None:
    """A renamed or removed module cannot leave its assertion vacuously true."""
    source, target, detail = selectors
    toml = policy(controls=_single(source, target, expect))
    status, report = run_check(tmp_path, capsys, toml)
    assert status == 1, report
    assert "got unmatched" in report, report
    assert detail in report, report


_WARNING = NARROW_GROUPS | {
    "render": 'prefixes = ["app.render"]\nallowed = ["render"]\nwarn = ["storage"]'
}
_EXCEPTION = """
[[tool.hecate.ignore_imports]]
importer = "app.render"
imported = "app.storage"
reason = "Tracked in issue 9."
"""


@dc.dataclass(frozen=True, slots=True)
class _WeakCase:
    """A policy whose decision is neither allowed nor forbidden."""

    target: str
    actual: str
    location: str
    groups: dict[str, str] = dc.field(default_factory=lambda: NARROW_GROUPS)
    extra: str = ""


_WEAK_CASES = {
    "warning": _WeakCase(
        "app.storage.store", "warned", "tool.hecate.groups[2].warn[0]", groups=_WARNING
    ),
    "exception": _WeakCase(
        "app.storage.store",
        "ignored",
        "tool.hecate.ignore_imports[0]",
        extra=_EXCEPTION,
    ),
    "unclassified": _WeakCase("app.orphan", "unchecked", "tool.hecate.groups"),
    "unclaimed-external": _WeakCase("sqlite3", "unchecked", "tool.hecate.groups"),
}


@pytest.mark.parametrize("strict", [False, True], ids=["lenient", "strict"])
@pytest.mark.parametrize("case", _WEAK_CASES.values(), ids=_WEAK_CASES.keys())
def test_weaker_outcome_never_satisfies_a_prohibition(
    tmp_path: Path, capsys: CaptureFixture[str], case: _WeakCase, *, strict: bool
) -> None:
    """Warnings, exceptions and gaps are reported as what they are."""
    settings = f"include_external_packages = true\nstrict = {str(strict).lower()}"

    def check(expect: str) -> tuple[int, dict[str, typ.Any]]:
        """Return the exit status and the sole record for one expectation."""
        controls = _single("app.render", case.target, expect)
        toml = policy(
            case.groups, controls=controls, settings=settings, extra=case.extra
        )
        status, (record,) = assertion_payload(tmp_path, capsys, toml)
        return status, record

    for expect in ("forbidden", "allowed"):
        status, record = check(expect)
        assert (status, record["actual"], record["passed"]) == (
            1,
            case.actual,
            False,
        ), f"{case.actual} must not satisfy {expect}"
        assert record["responsible"]["location"] == case.location, (
            f"the entry behind {case.actual} must be named: {record}"
        )
    status, record = check(case.actual)
    assert (status, record["passed"]) == (0, True), (
        f"expecting {case.actual} must pass: {record}"
    )


_ENABLED = "include_external_packages = true"
_SCOPE_KEY = "tool.hecate.include_external_packages"


@pytest.mark.parametrize(
    "case",
    [
        (
            _ENABLED,
            ("--no-include-external-packages",),
            "--no-include-external-packages",
        ),
        ("include_external_packages = false", (), _SCOPE_KEY),
        ("", (), f"{_SCOPE_KEY} (default)"),
    ],
    ids=["command-line", "configured", "default"],
)
def test_disabled_external_checks_do_not_prohibit(
    tmp_path: Path, capsys: CaptureFixture[str], case: tuple[str, tuple[str, ...], str]
) -> None:
    """A claimed package is unchecked, and the report names what disabled it."""
    settings, flags, location = case
    controls = _single("app.prompt", "falcon", "forbidden")
    status, report = run_check(tmp_path, capsys, policy(controls=controls))
    assert status == 0, report
    toml = policy(controls=controls, settings=settings)
    status, (record,) = assertion_payload(tmp_path, capsys, toml, *flags)
    assert (status, record["actual"]) == (1, "unchecked"), (
        f"a disabled check must not count as a prohibition: {record}"
    )
    detail = "checks on external packages are disabled"
    assert record["responsible"] == {"location": location, "detail": detail}, (
        "the setting that disabled the check must be named as the cause"
    )
    _, report = run_check(tmp_path, capsys, toml, *flags)
    assert f"from {location}: {detail}" in report, report


def test_unmatched_ignore_does_not_hide_the_assertion(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The exception behind an ignored assertion is itself reported as stale."""
    toml = policy(controls=CONTROLS[1:2], extra=_EXCEPTION)
    flag = "--fail-on-unmatched-ignore"
    status, report = run_check(tmp_path, capsys, toml, flag)
    assert status == 2, report
    assert "expected forbidden, got ignored" in report, report
    assert "hecate: unmatched ignore app.render -> app.storage" in report, report
    status = main([
        "check",
        "--config",
        str(tmp_path / "architecture.toml"),
        flag,
        "--format=json",
    ])
    payload = json.loads(capsys.readouterr().out)
    assert (status, payload["status"]) == (2, "failed"), payload
    assert payload["assertions"][0]["actual"] == "ignored", (
        "JSON must carry the assertion that failed with the exception"
    )


def test_stale_selector_names_the_groups_it_matches(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Prefixes still classify a missing module, which helps to find it."""
    toml = policy(controls=_single("app.render", "app.storage.gone", "forbidden"))
    _, report = run_check(tmp_path, capsys, toml)
    assert "got unmatched (render -> storage)" in report, report
    _, (record,) = assertion_payload(tmp_path, capsys, toml)
    groups = (record["source_group"]["name"], record["target_group"]["name"])
    assert groups == ("render", "storage"), (
        "prefixes must still classify a module that no longer exists"
    )


def test_json_failure_identifies_cause(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The record carries every field a CI annotation needs."""
    widened = NARROW_GROUPS | {
        "render": 'prefixes = ["app.render"]\nallowed = ["render", "storage"]'
    }
    toml = policy(widened, controls=CONTROLS[1:2])
    status, report = run_check(tmp_path, capsys, toml, "--format", "json")
    payload = json.loads(report)
    assert (status, payload["ok"], payload["status"]) == (1, False, "failed"), payload
    assert payload["violations"] == [], "No import in the source is at fault."
    assert payload["assertions"] == [
        {
            "rule_id": "HEC003",
            "assertion": _STORAGE,
            "config_path": str(tmp_path / "architecture.toml"),
            "location": "tool.hecate.assertions[0]",
            "source": "app.render",
            "target": "app.storage.store",
            "evaluated_target": "app.storage.store",
            "expected": "forbidden",
            "actual": "allowed",
            "passed": False,
            "source_group": {
                "name": "render",
                "prefix": "app.render",
                "location": "tool.hecate.groups[2].prefixes[0]",
            },
            "target_group": {
                "name": "storage",
                "prefix": "app.storage",
                "location": "tool.hecate.groups[4].prefixes[0]",
            },
            "responsible": {
                "location": "tool.hecate.groups[2].allowed[1]",
                "detail": "group 'render' allows 'storage'",
            },
        }
    ], "the record must identify the assertion, its groups, and the grant"


def test_project_without_assertions_is_unchanged(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Neither the JSON payload nor HEC003 changes until a project opts in."""
    settings = 'default_rule_id = "HEC003"'
    toml = policy(controls=(), settings=settings)
    status, report = run_check(tmp_path, capsys, toml, "--format", "json")
    assert status == 0, report
    assert "assertions" not in json.loads(report), (
        "a project without assertions must keep its previous payload"
    )


def test_assertion_does_not_match_an_ignore_for_real_imports(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A hypothetical edge cannot keep a stale exception alive."""
    controls = _single("app.render", "app.storage.store", "ignored")
    toml = policy(controls=controls, extra=_EXCEPTION)
    status, report = run_check(tmp_path, capsys, toml, "--fail-on-unmatched-ignore")
    assert (status, report) == (
        2,
        "hecate: unmatched ignore app.render -> app.storage\n",
    ), "only a real import may use up an exception"
