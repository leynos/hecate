"""Check how one obligation becomes a finding, without configuration or CLI.

:mod:`tests.steps.test_obligations_cli` covers the same decisions from a
project's configuration. These tests give each stage its input directly.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

import pytest
from call_fixtures import analyse

from hecate.obligations import Action, Assumption, Mode, Obligation
from hecate.path_search import Goal, search_paths
from hecate.wiring import evaluate_obligations

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.path_search import Obstacle

_SOURCE = """
def target(): ...
def run(x):
    if x: target()
"""


_WIRED = Obligation("wired", root="app.run", target="app.target", action=Action.CALL)


def _mode(name: str, expression: str, *, value: bool, on: str = "app.run") -> Mode:
    """Return a mode with one assumption."""
    return Mode(name, (Assumption(on, expression, value=value),))


def _findings(root: Path, obligation: Obligation) -> list[tuple[str | None, str]]:
    """Return the mode and the outcome of each result for one obligation."""
    program = analyse(root, _SOURCE)
    results = evaluate_obligations((obligation,), program.index, program.origins)
    return [(result.mode, result.finding.outcome.value) for result in results]


@pytest.mark.parametrize(
    ("obligation", "detail"),
    [
        (
            dc.replace(_WIRED, root="app.gone"),
            "root 'app.gone' is not a scanned function",
        ),
        (
            dc.replace(_WIRED, target="app.gone"),
            "target 'app.gone' is not a scanned function or class",
        ),
        (
            dc.replace(_WIRED, modes=(_mode("on", "x", value=True, on="app.gone"),)),
            "assumed function 'app.gone' is not scanned",
        ),
        (
            dc.replace(_WIRED, modes=(_mode("on", "y", value=True),)),
            "assumed condition 'y' does not occur in 'app.run'",
        ),
    ],
    ids=["root", "target", "function", "condition"],
)
def test_name_that_matches_nothing_is_unmatched(
    tmp_path: Path, obligation: Obligation, detail: str
) -> None:
    """Each stale name has its own explanation."""
    program = analyse(tmp_path, _SOURCE)
    (result,) = evaluate_obligations((obligation,), program.index, program.origins)
    found = (result.finding.outcome.value, result.finding.detail)
    assert found == ("unmatched", detail), result


_ROOTS = """
import functools
from other import App, command
app = App()
local = App() if command else silence
def target(): ...
def idle(): ...
def silence(function): return idle
@silence
def hushed(): target()
@silence
def empty(): ...
@command
def outside(): target()
@app.command
def attribute(): target()
@app.group.command(name="x")
def configured(): target()
@local
def either(): target()
@functools.cache
def cached(): target()
class Plain:
    def run(self): target()
    @silence
    def hushed(self): target()
@silence
class Swapped:
    def run(self): target()
class Patched:
    def go(self): target()
Patched.go = idle
"""


@pytest.mark.parametrize(
    ("root", "expected"),
    [
        ("outside", "evidenced"),
        ("attribute", "evidenced"),
        ("configured", "evidenced"),
        ("cached", "evidenced"),
        ("Plain.run", "evidenced"),
        ("hushed", "unknown"),
        ("empty", "unknown"),
        ("either", "unknown"),
        ("Plain.hushed", "unknown"),
        ("Swapped.run", "unknown"),
        ("Patched.go", "unknown"),
    ],
)
def test_root_that_may_be_replaced_proves_nothing(
    tmp_path: Path, root: str, expected: str
) -> None:
    """The entry point's name may lead to another body than the one it names."""
    program = analyse(tmp_path, _ROOTS)
    obligation = dc.replace(_WIRED, root=f"app.{root}")
    (result,) = evaluate_obligations((obligation,), program.index, program.origins)
    assert result.finding.outcome.value == expected, result.finding


_SUPPLIED = """
import functools
from other import App, NAME, choose, wrap
def target(): ...
def idle(): ...
def silence(function): return idle
class Settings: ...
SIZE = 3
HOOKS = [idle]
app = App(lifespan=idle)
stored = choose(idle)
nested = choose(stored)
bound = functools.partial(functools.lru_cache, idle)
loop = choose(loop)
plain = choose(NAME)
"""


@pytest.mark.parametrize(
    ("decorator", "expected"),
    [
        ("choose(idle)", "unknown"),
        ("choose(replacement=idle)", "unknown"),
        ("choose(*[idle])", "unknown"),
        ("choose({'x': (1, idle)})", "unknown"),
        ("choose(wrap(idle))", "unknown"),
        ("choose(lambda: idle())", "unknown"),
        ("choose(HOOKS)", "unknown"),
        ("choose(Settings())", "unknown"),
        ("choose(idle)()", "unknown"),
        ("stored", "unknown"),
        ("nested", "unknown"),
        ("app.command(converter=idle)", "unknown"),
        ("functools.partial(silence)", "unknown"),
        ("functools.partial(choose, idle)", "unknown"),
        ("functools.partial(choose, key=idle)", "unknown"),
        ("functools.partial(functools.partial(choose, idle), 1)", "unknown"),
        ("functools.partial(choose, idle)()", "unknown"),
        ("functools.partial(app.command, idle)", "unknown"),
        ("bound", "unknown"),
        ("functools.partial(choose)", "evidenced"),
        ("functools.partial(choose, NAME, key=1)", "evidenced"),
        ("choose()", "evidenced"),
        ("choose('x', 1, [SIZE, NAME], key=wrap(-1))", "evidenced"),
        ("plain", "evidenced"),
        ("loop", "evidenced"),
        ("app.command", "evidenced"),
        ("app.command(name=NAME)", "evidenced"),
        ("functools.lru_cache(maxsize=Settings.size)", "evidenced"),
    ],
)
def test_outside_decorator_can_return_what_it_receives(
    tmp_path: Path, decorator: str, expected: str
) -> None:
    """A factory outside the scan may keep a scanned function it is given."""
    source = f"{_SUPPLIED}@{decorator}\ndef run(): target()\n"
    program = analyse(tmp_path, source)
    (result,) = evaluate_obligations((_WIRED,), program.index, program.origins)
    assert result.finding.outcome.value == expected, decorator


def test_replaced_root_keeps_the_path_it_would_have(tmp_path: Path) -> None:
    """The report says what is in doubt, and still shows what was found."""
    program = analyse(tmp_path, _ROOTS)
    obligation = dc.replace(_WIRED, root="app.hushed")
    (result,) = evaluate_obligations((obligation,), program.index, program.origins)
    assert "app.hushed may not name the function" in result.finding.detail, result
    assert [step.callee for step in result.finding.path] == ["app.target"], result


def test_each_mode_is_decided_separately(tmp_path: Path) -> None:
    """One obligation gives one result for each mode, in declared order."""
    modes = (_mode("on", "x", value=True), _mode("off", "x", value=False))
    assert _findings(tmp_path, dc.replace(_WIRED, modes=modes)) == [
        ("on", "evidenced"),
        ("off", "missing"),
    ], "each mode must keep its own verdict"


def test_no_mode_gives_one_result(tmp_path: Path) -> None:
    """Without a mode, an undecided branch is a path."""
    assert _findings(tmp_path, _WIRED) == [(None, "evidenced")], (
        "one result without a mode"
    )


def test_no_obligation_gives_nothing(tmp_path: Path) -> None:
    """A project that declares none gets no result."""
    program = analyse(tmp_path, _SOURCE)
    assert not evaluate_obligations((), program.index, program.origins), (
        "no obligation, no result"
    )


_OBSTACLES = """
class target:
    def __enter__(self): ...
    def __exit__(self, *_): ...
def deeper(): ...
def other(): ...
def run(x, y):
    target()
    target()
    deeper()
    other()
    x()
    y()
"""


@pytest.mark.parametrize(
    ("obstacle", "line"),
    [("inert", 8), ("limit", 10), ("opaque", 12)],
)
def test_search_keeps_the_first_obstacle_of_each_kind(
    tmp_path: Path, obstacle: Obstacle, line: int
) -> None:
    """A later obstacle of the same kind does not replace the first."""
    program = analyse(tmp_path, _OBSTACLES)
    goal = Goal(program.index.classes["app.target"], Action.ENTER, max_depth=1)
    root = program.index.functions["app.run"]
    search = search_paths(program.graph(), root, goal, settled=False)
    found = {kind: hop.site.line for kind, hop in search.obstacles.items()}
    assert not search.path, "nothing enters the target"
    assert found.get(obstacle) == line, found
