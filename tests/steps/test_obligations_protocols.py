"""Exercise obligations on context managers with either or both protocols.

``with`` and ``async with`` call different methods. A worker that only the other
statement would start is not wired in, however similar the two look.
"""

from __future__ import annotations

import typing as typ

import pytest

from .obligation_fixtures import obligation, obligation_records, write_app

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_SERVICES = """
def on_enter(): ...
def on_exit(): ...
def on_async_enter(): ...
def on_async_exit(): ...

class Sync:
    def __enter__(self): on_enter()
    def __exit__(self, *_): on_exit()

class Async:
    async def __aenter__(self): on_async_enter()
    async def __aexit__(self, *_): on_async_exit()

class Both(Sync, Async): ...
"""
_CALLED = ("on_enter", "on_exit", "on_async_enter", "on_async_exit")


def _collector(statement: str, manager: str) -> str:
    """Return a collector that enters one manager with one statement."""
    return (
        f"from app.services import {manager}\n\n"
        f"async def collect():\n    {statement} {manager}():\n        pass\n"
    )


@pytest.mark.parametrize(
    ("statement", "reached"),
    [("with", _CALLED[:2]), ("async with", _CALLED[2:])],
)
def test_statement_starts_only_its_own_protocol(
    tmp_path: Path,
    capsys: CaptureFixture[str],
    statement: str,
    reached: tuple[str, ...],
) -> None:
    """A manager with both protocols runs the pair that the statement names."""
    write_app(tmp_path, _collector(statement, "Both"), services=_SERVICES)
    toml = "".join(
        obligation(name, f"app.services.{name}", action="call") for name in _CALLED
    )
    status, records = obligation_records(tmp_path, capsys, toml)
    assert status == 1, records
    outcomes = {record["obligation"]: record["outcome"] for record in records}
    assert outcomes == {
        name: "evidenced" if name in reached else "missing" for name in _CALLED
    }, f"{statement} must run only its own methods"


@pytest.mark.parametrize(
    "case",
    [
        ("with", "Sync", (0, "evidenced")),
        ("with", "Async", (1, "missing")),
        ("async with", "Async", (0, "evidenced")),
        ("async with", "Sync", (1, "missing")),
        ("with", "Both", (0, "evidenced")),
        ("async with", "Both", (0, "evidenced")),
    ],
)
def test_entering_needs_a_matching_protocol(
    tmp_path: Path, capsys: CaptureFixture[str], case: tuple[str, str, tuple[int, str]]
) -> None:
    """The wrong statement raises, so it does not satisfy ``enter``."""
    statement, manager, expected = case
    write_app(tmp_path, _collector(statement, manager), services=_SERVICES)
    toml = obligation("Service", f"app.services.{manager}")
    status, (record,) = obligation_records(tmp_path, capsys, toml)
    assert (status, record["outcome"]) == expected, record
