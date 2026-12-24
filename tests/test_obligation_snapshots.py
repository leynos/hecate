"""Whole-payload snapshots of the obligation reports.

The behavioural tests assert the fields that each rule concerns. These compare
the complete text and JSON for one run that reaches every outcome, so a change
to the wording, the order or the shape of a record has to be intended. The
directory of the scanned package is replaced by ``<tmp>``. Every other value
comes from the fixture.
"""

from __future__ import annotations

import json
import typing as typ

from hecate.checker import ArchitectureCheckResult, check_architecture
from hecate.config import load_config
from hecate.output import render_json, render_text

if typ.TYPE_CHECKING:
    from pathlib import Path

_SOURCE = """\
def lock(): ...
def log(): ...
def poll(): ...
def collect(github, hook):
    if github:
        lock()
    log
    hook()
def idle():
    log
"""

_CONFIG = """\
[tool.hecate]
root_packages = ["app"]

[[tool.hecate.groups]]
name = "app"
prefixes = ["app"]
allowed = ["app"]

[[tool.hecate.modes]]
name = "github"
assume = [{ function = "app.collect", condition = "github", value = true }]

[[tool.hecate.obligations]]
name = "Lock"
root = "app.collect"
target = "app.lock"
action = "call"
modes = ["github"]

[[tool.hecate.obligations]]
name = "Log"
root = "app.idle"
target = "app.log"
action = "call"

[[tool.hecate.obligations]]
name = "Poll"
root = "app.collect"
target = "app.poll"
action = "call"
unknown = "warn"

[[tool.hecate.obligations]]
name = "Gone"
root = "app.collect"
target = "app.gone"
action = "call"
"""


def _check(root: Path) -> ArchitectureCheckResult:
    """Check a package whose four obligations reach the four outcomes."""
    package = root / "app"
    package.mkdir()
    (package / "__init__.py").write_text(_SOURCE, encoding="utf-8")
    config = root / "architecture.toml"
    config.write_text(_CONFIG, encoding="utf-8")
    result = check_architecture(load_config(config))
    outcomes = [item.finding.outcome.value for item in result.obligations]
    assert outcomes == ["evidenced", "missing", "unknown", "unmatched"], result
    assert not result.ok, "a missing or unmatched obligation must fail the check"
    return result


def _without_root(value: object, root: Path) -> object:
    """Replace the temporary directory in every string of a JSON value."""
    match value:
        case str():
            return value.replace(str(root), "<tmp>").replace("\\", "/")
        case list():
            return [_without_root(item, root) for item in value]
        case dict():
            return {key: _without_root(item, root) for key, item in value.items()}
    return value


_CONFIG_PATH = "<tmp>/architecture.toml"
_SOURCE_PATH = "<tmp>/app/__init__.py"
#: The diagnostics for the three outcomes that a report always shows.
_UNMET = (
    (
        f"HEC004: obligation 'Log' missing ({_CONFIG_PATH}: "
        "tool.hecate.obligations[1]): app.idle must call app.log: no reachable path"
    ),
    (
        f"HEC004 (warning): obligation 'Poll' unknown ({_CONFIG_PATH}: "
        "tool.hecate.obligations[2]): app.collect must call app.poll: a call to a "
        "value that the source does not identify: app.collect calls hook "
        f"({_SOURCE_PATH}:8)"
    ),
    (
        f"HEC004: obligation 'Gone' unmatched ({_CONFIG_PATH}: "
        "tool.hecate.obligations[3]): app.collect must call app.gone: target "
        "'app.gone' is not a scanned function or class"
    ),
)
#: The line that ``--show-evidence`` adds.
_EVIDENCE = (
    f"HEC004: obligation 'Lock' evidenced in mode 'github' ({_CONFIG_PATH}: "
    "tool.hecate.obligations[0]): app.collect must call app.lock: app.collect calls "
    f"app.lock ({_SOURCE_PATH}:6) when github is true (line 5)"
)


def _record(index: int, name: str, **fields: object) -> dict[str, object]:
    """Return an expected JSON record, given what differs from a bare failure."""
    return {
        "rule_id": "HEC004",
        "obligation": name,
        "mode": None,
        "config_path": _CONFIG_PATH,
        "location": f"tool.hecate.obligations[{index}]",
        "root": "app.collect",
        "target": f"app.{name.lower()}",
        "action": "call",
        "passed": False,
        "detail": None,
        "path": [],
        "cause": None,
    } | fields


def _step(callee: str, line: int, *branches: dict[str, object]) -> dict[str, object]:
    """Return the expected JSON for one call that ``collect`` makes."""
    return {
        "caller": "app.collect",
        "use": "calls",
        "callee": callee,
        "source_path": _SOURCE_PATH,
        "line": line,
        "branches": [*branches],
    }


def test_text_snapshot_of_every_outcome(tmp_path: Path) -> None:
    """A failing run names each unmet obligation, and hides the evidence."""
    text = _without_root(render_text(_check(tmp_path), passed=False), tmp_path)
    assert text == "".join(f"{line}\n" for line in _UNMET), text


def test_text_snapshot_with_evidence(tmp_path: Path) -> None:
    """The path of an evidenced obligation follows the diagnostics on request."""
    report = render_text(_check(tmp_path), passed=False, show_evidence=True)
    text = _without_root(report, tmp_path)
    assert text == "".join(f"{line}\n" for line in (*_UNMET, _EVIDENCE)), text


def test_json_snapshot_of_every_outcome(tmp_path: Path) -> None:
    """Each record has the same keys, in declared order, whatever its outcome."""
    report = json.loads(render_json(_check(tmp_path), passed=False))
    payload = _without_root(report, tmp_path)
    branch: dict[str, object] = {"expression": "github", "value": True, "line": 5}
    obligations = [
        _record(
            0,
            "Lock",
            outcome="evidenced",
            mode="github",
            passed=True,
            path=[_step("app.lock", 6, branch)],
        ),
        _record(
            1, "Log", outcome="missing", root="app.idle", detail="no reachable path"
        ),
        _record(
            2,
            "Poll",
            outcome="unknown",
            passed=True,
            detail="a call to a value that the source does not identify",
            cause=_step("hook", 8),
        ),
        _record(
            3,
            "Gone",
            outcome="unmatched",
            detail="target 'app.gone' is not a scanned function or class",
        ),
    ]
    assert payload == {
        "ok": False,
        "status": "failed",
        "violations": [],
        "warnings": [],
        "coverage": [],
        "obligations": obligations,
    }, payload
