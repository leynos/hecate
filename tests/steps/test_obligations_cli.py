"""Exercise required production wiring through the public CLI."""

from __future__ import annotations

import typing as typ

import pytest

from .obligation_fixtures import (
    COLLECTOR,
    LOG,
    MODES,
    OBLIGATIONS,
    ROADMAP,
    obligation,
    obligation_records,
    run_obligations,
    write_app,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_LOG_ONLY = obligation(*LOG[:2])


def _outcomes(records: list[dict[str, typ.Any]]) -> list[tuple[str, str | None, str]]:
    """Return the identity and outcome of each record."""
    return [(item["obligation"], item["mode"], item["outcome"]) for item in records]


def test_each_mode_is_evidenced(tmp_path: Path, capsys: CaptureFixture[str]) -> None:
    """The reviewed startup, once wired, satisfies all three checks quietly."""
    write_app(tmp_path)
    status, report = run_obligations(tmp_path, capsys, OBLIGATIONS)
    assert (status, report) == (0, "hecate: architecture check passed\n"), (
        "the wired startup must satisfy every obligation"
    )


def test_evidence_shows_file_and_line_on_request(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The path names every hop, with the condition that guards it."""
    write_app(tmp_path)
    toml = MODES + obligation(*ROADMAP)
    status, report = run_obligations(tmp_path, capsys, toml, "--show-evidence")
    source = tmp_path / "app" / "cli.py"
    line = (
        source
        .read_text(encoding="utf-8")
        .splitlines()
        .index("            async with roadmap_worker(github):")
    )
    assert status == 0, report
    assert report.splitlines()[1] == (
        "HEC004: obligation 'Roadmap worker' evidenced in mode 'github' "
        f"({tmp_path / 'architecture.toml'}: tool.hecate.obligations[0]): "
        "app.cli.collect must enter app.workers.roadmap_worker: app.cli.collect "
        f"asynchronously enters app.workers.roadmap_worker ({source}:{line + 1}) "
        f"when github is true (line {line})"
    ), "the evidence line must give the step, its position, and its condition"


def test_wrong_branch_cannot_satisfy_another_mode(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A log worker started only with GitHub is missing without it."""
    write_app(
        tmp_path,
        """
        from app.workers import log_worker, roadmap_worker

        async def collect(github, store):
            if not github:
                return
            async with roadmap_worker(github), log_worker(store):
                pass
        """,
    )
    status, records = obligation_records(tmp_path, capsys, OBLIGATIONS)
    assert status == 1, records
    assert _outcomes(records) == [
        ("Roadmap worker", "github", "evidenced"),
        ("Log worker", "github", "evidenced"),
        ("Log worker", "no-github", "missing"),
    ], f"only the unguarded mode must lack the log worker: {records}"
    assert records[2]["detail"] == "the mode excludes this step", records[2]
    assert records[2]["cause"]["callee"] == "app.workers.log_worker", records[2]


def test_missing_reports_the_excluded_branch(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """JSON and text both name the branch that keeps the worker out."""
    write_app(tmp_path)
    toml = MODES + obligation(*ROADMAP[:2], 'modes = ["no-github"]')
    status, (record,) = obligation_records(tmp_path, capsys, toml)
    assert (status, record["outcome"], record["passed"]) == (1, "missing", False), (
        record
    )
    assert (record["root"], record["action"], record["mode"]) == (
        "app.cli.collect",
        "enter",
        "no-github",
    ), record
    (branch,) = record["cause"]["branches"]
    assert (branch["expression"], branch["value"]) == ("github", True), (
        "the cause must name the condition that excludes the worker"
    )
    _, report = run_obligations(tmp_path, capsys, toml)
    assert "missing in mode 'no-github'" in report, report
    assert "when github is true" in report, report


_HELPERS = {
    "aliased-import": """
        from app.workers import log_worker as start

        async def collect(github, store):
            async with start(store):
                pass
        """,
    "module-attribute": """
        import app.workers as workers

        async def collect(github, store):
            async with workers.log_worker(store):
                pass
        """,
    "held-context": """
        from app import workers

        async def collect(github, store):
            context = workers.log_worker(store)
            async with context:
                pass
        """,
    "async-helper": """
        from app.workers import log_worker

        async def _run(store):
            async with log_worker(store):
                pass

        async def _start(store):
            await _run(store)

        async def collect(github, store):
            await _start(store)
        """,
    "context-helper": """
        import contextlib
        from app.workers import log_worker

        @contextlib.asynccontextmanager
        async def _workers(store):
            async with log_worker(store):
                yield

        async def collect(github, store):
            async with _workers(store):
                pass
        """,
    "task": """
        import asyncio
        from app.workers import log_worker

        async def _run(store):
            async with log_worker(store):
                pass

        async def collect(github, store):
            task = asyncio.create_task(_run(store))
            await task
        """,
    "method": """
        from app.workers import log_worker

        class Base:
            async def start(self):
                async with log_worker(self):
                    pass

        class Collector(Base):
            async def run(self):
                await self.start()

        async def collect(github, store):
            collector = Collector()
            await collector.run()
        """,
    "partial": """
        import functools
        from app.workers import log_worker

        start = functools.partial(log_worker, None)

        async def collect(github, store):
            async with start():
                pass
        """,
    "recursive-helper": """
        from app.workers import log_worker

        async def _retry(store):
            if store.failed:
                await _retry(store)
                await collect(None, store)
            async with log_worker(store):
                pass

        async def collect(github, store):
            await _retry(store)
        """,
    "finally": """
        from app.workers import log_worker

        async def collect(github, store):
            try:
                return
            finally:
                async with log_worker(store):
                    pass
        """,
}


@pytest.mark.parametrize("source", _HELPERS.values(), ids=_HELPERS.keys())
def test_supported_paths_are_evidence(
    tmp_path: Path, capsys: CaptureFixture[str], source: str
) -> None:
    """Direct, aliased and helper-mediated entry all satisfy the obligation."""
    write_app(tmp_path, source)
    status, (record,) = obligation_records(tmp_path, capsys, _LOG_ONLY)
    assert (status, record["outcome"]) == (0, "evidenced"), record


_MISSING = {
    "endless-recursion": """
        from app.workers import log_worker

        async def _retry(store):
            await _retry(store)
            async with log_worker(store):
                pass

        async def collect(github, store):
            await _retry(store)
        """,
    "import-remains": """
        from app.workers import log_worker

        async def collect(github, store):
            pass
        """,
    "unreachable-helper": """
        from app.workers import log_worker

        async def _unused(store):
            async with log_worker(store):
                pass

        async def collect(github, store):
            pass
        """,
    "after-return": """
        from app.workers import log_worker

        async def collect(github, store):
            return
            async with log_worker(store):
                pass
        """,
    "after-endless-loop": """
        from app.workers import log_worker

        async def collect(github, store):
            while True:
                pass
            async with log_worker(store):
                pass
        """,
    "same-name-elsewhere": """
        from app.decoy import log_worker

        async def collect(github, store):
            async with log_worker(store):
                pass
        """,
    "constructed": """
        from app.workers import log_worker

        async def collect(github, store):
            context = log_worker(store)
        """,
    "coroutine-never-awaited": """
        from app.workers import log_worker

        async def _run(store):
            async with log_worker(store):
                pass

        async def collect(github, store):
            _run(store)
        """,
    "recursion-without-entry": """
        async def _again(store):
            await collect(None, store)

        async def collect(github, store):
            await _again(store)
        """,
}


@pytest.mark.parametrize("source", _MISSING.values(), ids=_MISSING.keys())
def test_unwired_worker_is_missing(
    tmp_path: Path, capsys: CaptureFixture[str], source: str
) -> None:
    """Imports, helpers and construction are no substitute for entry."""
    write_app(tmp_path, source)
    status, (record,) = obligation_records(tmp_path, capsys, _LOG_ONLY)
    assert (status, record["outcome"]) == (1, "missing"), record


def test_restoring_the_entry_passes_again(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The verdict follows the source and nothing else."""
    for source, expected in ((_MISSING["constructed"], 1), (COLLECTOR, 0)):
        write_app(tmp_path, source)
        assert run_obligations(tmp_path, capsys, _LOG_ONLY)[0] == expected, (
            f"the verdict must follow this source:\n{source}"
        )


def test_construction_is_named_as_the_cause(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """The diagnostic points at the context manager nobody entered."""
    write_app(tmp_path, _MISSING["constructed"])
    status, report = run_obligations(tmp_path, capsys, _LOG_ONLY)
    source = tmp_path / "app" / "cli.py"
    assert status == 1, report
    assert (
        "the target is used, but no reachable step can enter it: app.cli.collect "
        f"calls app.workers.log_worker ({source}:5)" in report
    ), report


@pytest.mark.parametrize(
    "case",
    [
        ("await refresh()", "await", "evidenced"),
        ("await refresh()", "call", "evidenced"),
        ("refresh()", "call", "evidenced"),
        ("refresh()", "await", "missing"),
        ("asyncio.run(refresh())", "await", "evidenced"),
        ("asyncio.create_task(refresh())", "await", "missing"),
        ("asyncio.create_task(asyncio.wait_for(refresh(), 5))", "call", "evidenced"),
        ("asyncio.create_task(asyncio.wait_for(refresh(), 5))", "await", "missing"),
        ("asyncio.ensure_future(asyncio.shield(refresh()))", "call", "evidenced"),
        ("await asyncio.gather(refresh())", "await", "evidenced"),
        ("await refresh()", "enter", "missing"),
        ("print(refresh)", "call", "unknown"),
    ],
)
def test_actions_are_distinct(
    tmp_path: Path, capsys: CaptureFixture[str], case: tuple[str, str, str]
) -> None:
    """Calling, awaiting and entering are three different requirements."""
    statement, action, outcome = case
    imports = "import asyncio\nfrom app.workers import refresh\n"
    write_app(tmp_path, f"{imports}async def collect():\n    {statement}\n")
    toml = obligation("Refresh", "app.workers.refresh", action=action)
    _, (record,) = obligation_records(tmp_path, capsys, toml)
    assert record["outcome"] == outcome, record
