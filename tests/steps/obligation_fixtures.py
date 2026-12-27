"""Build a two-worker collector and the obligations its startup must meet.

The package reproduces the Ishiban review: two context managers own background
workers, a collector starts production, and direct tests of either worker
would pass whether or not the collector ever enters them.
"""

from __future__ import annotations

import json
import textwrap
import typing as typ

from hecate.cli import main

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

WORKERS = """
import contextlib

async def refresh(): ...

@contextlib.asynccontextmanager
async def roadmap_worker(transport):
    await refresh()
    yield

@contextlib.asynccontextmanager
async def log_worker(store):
    yield
"""

#: The names match :data:`WORKERS`, but nothing requires these definitions.
DECOY = WORKERS

COLLECTOR = """
import contextlib
from app.workers import log_worker, roadmap_worker

async def supervise(): ...

async def collect(github, store):
    async with log_worker(store):
        if github:
            async with roadmap_worker(github):
                await supervise()
        else:
            await supervise()
"""

MODES = """
[[tool.hecate.modes]]
name = "github"
assume = [{ function = "app.cli.collect", condition = "github", value = true }]

[[tool.hecate.modes]]
name = "no-github"
assume = [{ function = "app.cli.collect", condition = "github", value = false }]
"""

ROADMAP = ("Roadmap worker", "app.workers.roadmap_worker", 'modes = ["github"]')
LOG = ("Log worker", "app.workers.log_worker", 'modes = ["github", "no-github"]')


def obligation(name: str, target: str, extra: str = "", action: str = "enter") -> str:
    """Return one obligation on the collector entry point.

    Parameters
    ----------
    name : str
        The obligation's name.
    target : str
        The dotted name of the required operation.
    extra : str
        Further TOML for the table.
    action : str
        How the collector must use the target.

    Returns
    -------
    str
        The TOML table.
    """
    return (
        f'[[tool.hecate.obligations]]\nname = "{name}"\nroot = "app.cli.collect"\n'
        f'target = "{target}"\naction = "{action}"\n{extra}\n'
    )


OBLIGATIONS = MODES + obligation(*ROADMAP) + obligation(*LOG)


def write_app(root: Path, collector: str = COLLECTOR, **modules: str) -> Path:
    """Write the package, with ``modules`` overriding or adding files.

    Parameters
    ----------
    root : Path
        The directory that receives the ``app`` package.
    collector : str
        The source of ``app.cli``.
    **modules : str
        Source text by module name.

    Returns
    -------
    Path
        The package directory.
    """
    sources = {"__init__": "", "workers": WORKERS, "decoy": DECOY, "cli": collector}
    package = root / "app"
    package.mkdir(exist_ok=True)
    for name, source in (sources | modules).items():
        text = textwrap.dedent(source)
        (package / f"{name}.py").write_text(text, encoding="utf-8")
    return package


def run_obligations(
    root: Path, capsys: CaptureFixture[str], toml: str, *flags: str
) -> tuple[int, str]:
    """Run the CLI over the written package.

    Parameters
    ----------
    root : Path
        The directory that holds the package.
    capsys : CaptureFixture[str]
        The capture that collects the report.
    toml : str
        The modes and obligations to declare.
    *flags : str
        Further command-line arguments.

    Returns
    -------
    tuple[int, str]
        The exit status, and standard output followed by standard error.
    """
    config = root / "architecture.toml"
    header = '[tool.hecate]\nroot_packages = ["app"]\n'
    group = '[[tool.hecate.groups]]\nname = "app"\nprefixes = ["app"]\n'
    config.write_text(f'{header}{group}allowed = ["app"]\n{toml}', encoding="utf-8")
    status = main(["check", "--config", str(config), *flags])
    captured = capsys.readouterr()
    return status, captured.out + captured.err


def obligation_records(
    root: Path, capsys: CaptureFixture[str], toml: str
) -> tuple[int, list[dict[str, typ.Any]]]:
    """Run the CLI with JSON output.

    Parameters
    ----------
    root : Path
        The directory that holds the package.
    capsys : CaptureFixture[str]
        The capture that collects the report.
    toml : str
        The modes and obligations to declare.

    Returns
    -------
    tuple[int, list[dict[str, typing.Any]]]
        The exit status and the ``obligations`` section.
    """
    status, report = run_obligations(root, capsys, toml, "--format", "json")
    return status, json.loads(report)["obligations"]
