"""Exercise obligations that the source cannot settle or no longer matches."""

from __future__ import annotations

import typing as typ

import pytest

from .obligation_fixtures import (
    LOG,
    MODES,
    obligation,
    obligation_records,
    run_obligations,
    write_app,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_LOG_ONLY = obligation(*LOG[:2])
_NESTED = """
from app.workers import log_worker

async def _run(store):
    async with log_worker(store):
        pass

async def _start(store):
    await _run(store)

async def collect(github, store):
    await _start(store)
"""

_UNKNOWN = {
    "callback-parameter": (
        """
        async def collect(github, store):
            await store()
        """,
        "a call to a value that the source does not identify",
    ),
    "registry": (
        """
        from app.workers import log_worker

        HANDLERS = {"log": log_worker}

        async def collect(github, store):
            async with HANDLERS["log"](store):
                pass
        """,
        "a call to a value that the source does not identify",
    ),
    "unidentified-receiver": (
        """
        from app.workers import log_worker

        class Service:
            async def begin(self):
                async with log_worker(self):
                    pass

        async def collect(github, store):
            await store.begin()
        """,
        "cannot establish that this step reaches app.workers.log_worker",
    ),
    "inherited-from-outside": (
        """
        import asyncio
        import threading
        from app.workers import log_worker

        class Service(threading.Thread):
            def run(self):
                asyncio.run(self.serve())

            async def serve(self):
                async with log_worker(self):
                    pass

        async def collect(github, store):
            store.start()
        """,
        "cannot establish that this step reaches app.workers.log_worker",
    ),
    "exit-stack": (
        """
        import contextlib
        from app.workers import log_worker

        async def collect(github, store):
            async with contextlib.AsyncExitStack() as stack:
                await stack.enter_async_context(log_worker(store))
        """,
        "cannot establish that this step reaches app.workers.log_worker",
    ),
    "opaque-decorator": (
        """
        from app.workers import log_worker
        from elsewhere import traced

        @traced
        async def _run(store):
            async with log_worker(store):
                pass

        async def collect(github, store):
            await _run(store)
        """,
        "cannot establish that this step reaches app.workers.log_worker",
    ),
    "conditional-binding": (
        """
        try:
            from app.workers import log_worker as start
        except ImportError:
            from app.decoy import log_worker as start

        async def collect(github, store):
            async with start(store):
                pass
        """,
        "cannot establish that this step reaches app.workers.log_worker",
    ),
}


@pytest.mark.parametrize("severity", ["error", "warn"])
@pytest.mark.parametrize("case", _UNKNOWN.values(), ids=_UNKNOWN.keys())
def test_opaque_dispatch_is_unknown(
    tmp_path: Path, capsys: CaptureFixture[str], case: tuple[str, str], severity: str
) -> None:
    """Neither a pass nor an omission is claimed, and the project decides."""
    source, detail = case
    write_app(tmp_path, source)
    toml = obligation(*LOG[:2], f'unknown = "{severity}"')
    status, (record,) = obligation_records(tmp_path, capsys, toml)
    assert (record["outcome"], record["detail"]) == ("unknown", detail), record
    assert record["cause"]["line"] > 0, record
    assert (status, record["passed"]) == (
        (1, False) if severity == "error" else (0, True)
    ), f"severity {severity} must decide the exit status: {record}"
    _, report = run_obligations(tmp_path, capsys, toml)
    marker = "HEC004 (warning)" if severity == "warn" else "HEC004: "
    assert marker in report, "An undecided obligation must stay visible."


def test_traversal_bound_is_explained(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A path longer than the bound is undecided, never missing."""
    write_app(tmp_path, _NESTED)
    for depth, outcome in ((2, "unknown"), (3, "evidenced")):
        toml = obligation(*LOG[:2], f"max_depth = {depth}")
        _, (record,) = obligation_records(tmp_path, capsys, toml)
        assert record["outcome"] == outcome, record
        if outcome == "unknown":
            assert record["detail"] == "stopped at max_depth 2", record
            assert record["cause"]["callee"] == "app.cli._run", record


@pytest.mark.parametrize(
    ("toml", "detail"),
    [
        (
            _LOG_ONLY.replace("app.cli.collect", "app.cli.gone"),
            "root 'app.cli.gone' is not a scanned function",
        ),
        (
            obligation("Gone", "app.workers.gone"),
            "target 'app.workers.gone' is not a scanned function or class",
        ),
        (
            MODES.replace('"github", value', '"gitlab", value') + obligation(*LOG),
            "assumed condition 'gitlab' does not occur in 'app.cli.collect'",
        ),
        (
            MODES.replace("app.cli.collect", "app.cli.gone") + obligation(*LOG),
            "assumed function 'app.cli.gone' is not scanned",
        ),
    ],
)
def test_stale_names_fail_even_when_unknown_is_tolerated(
    tmp_path: Path, capsys: CaptureFixture[str], toml: str, detail: str
) -> None:
    """A renamed entry point, operation or condition cannot pass by default."""
    write_app(tmp_path)
    status, records = obligation_records(
        tmp_path, capsys, f'{toml}\nunknown = "warn"\n'
    )
    assert status == 1, records
    assert (records[0]["outcome"], records[0]["detail"]) == ("unmatched", detail), (
        records
    )


@pytest.mark.parametrize(
    ("statement", "expected"),
    [("log_worker", (1, "missing")), ("print(log_worker)", (0, "unknown"))],
)
def test_warning_does_not_hide_a_discarded_worker(
    tmp_path: Path,
    capsys: CaptureFixture[str],
    statement: str,
    expected: tuple[int, str],
) -> None:
    """Naming a worker without using it does not make its entry possible."""
    source = "from app.workers import log_worker\n\nasync def collect(settings):\n"
    write_app(tmp_path, f"{source}    {statement}\n")
    toml = f'{_LOG_ONLY}\nunknown = "warn"\n'
    status, (record,) = obligation_records(tmp_path, capsys, toml)
    assert (status, record["outcome"]) == expected, record


def test_context_from_an_excluded_branch_is_not_evidence(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """A mode cannot enter a context that only the other mode creates."""
    write_app(
        tmp_path,
        """
        from app.workers import log_worker

        async def collect(github, store):
            if github:
                context = log_worker(store)
            else:
                async with context:
                    pass
        """,
    )
    toml = MODES + obligation(*LOG)
    status, records = obligation_records(tmp_path, capsys, toml)
    assert status == 1, records
    assert [item["outcome"] for item in records] == ["missing", "unknown"], records


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            "list(log_worker(store) for _ in [1] if github)",
            {"github": "evidenced", "no-github": "missing"},
        ),
        (
            "assert github, log_worker(store)",
            {"github": "missing", "no-github": "evidenced"},
        ),
        (
            """match store:
        case _ if github:
            return
        case _:
            log_worker(store)""",
            {"github": "missing", "no-github": "evidenced"},
        ),
    ],
    ids=["comprehension-filter", "assertion-message", "match-order"],
)
def test_mode_decides_which_code_runs(
    tmp_path: Path, capsys: CaptureFixture[str], body: str, expected: dict[str, str]
) -> None:
    """A mode applies wherever its condition controls evaluation."""
    write_app(
        tmp_path,
        "from app.workers import log_worker\n"
        f"async def collect(github, store):\n    {body}\n",
    )
    toml = MODES + obligation(*LOG, action="call")
    _, records = obligation_records(tmp_path, capsys, toml)
    assert {item["mode"]: item["outcome"] for item in records} == expected, records


def test_mode_applies_inside_a_chained_comparison(
    tmp_path: Path, capsys: CaptureFixture[str]
) -> None:
    """Python skips the rest of a chain after a false comparison."""
    write_app(
        tmp_path,
        """
        from app.workers import log_worker

        async def collect(github, store):
            github is not None is log_worker(store)
        """,
    )
    modes = MODES.replace('condition = "github"', 'condition = "github is None"')
    _, records = obligation_records(
        tmp_path, capsys, modes + obligation(*LOG, action="call")
    )
    outcomes = {item["mode"]: item["outcome"] for item in records}
    assert outcomes == {"github": "missing", "no-github": "evidenced"}, (
        "a false link must stop the rest of the chain"
    )
