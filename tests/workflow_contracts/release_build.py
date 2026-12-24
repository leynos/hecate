"""Build the project for the release tests, away from the live checkout.

The suite runs in parallel, so other tests write to the checkout while a build
would be reading it. Every build here therefore runs in a private copy of the
tracked files, which is also what a tag run's fresh checkout holds.
"""

from __future__ import annotations

import functools
import os
import shutil
import subprocess  # ruff: ignore[S404]  # the tests run the build the workflow runs.
from pathlib import Path

import pytest

from .ci_workflows import ROOT

__all__ = (
    "build_environment",
    "built_files",
    "copy_tracked_project",
    "git_environment",
    "uv_build",
)


@functools.cache
def _repository_variables() -> frozenset[str]:
    """Return the variables that Git itself ties to one repository."""
    listed = subprocess.run(
        # ruff: ignore[S607]  # Git comes from PATH in CI, as it does here.
        ["git", "rev-parse", "--local-env-vars"],
        check=True,
        capture_output=True,
        text=True,
    )
    return frozenset(listed.stdout.split())


def git_environment() -> dict[str, str]:
    """Return this process's environment without Git's repository settings.

    Git exports these variables to its hooks, and they override the working
    directory. A suite run from a hook would otherwise read, or write to, the
    hook's repository instead of the one a command runs in.

    Returns
    -------
    dict[str, str]
        The environment to run Git with.

    """
    local = _repository_variables()
    return {name: value for name, value in os.environ.items() if name not in local}


def copy_tracked_project(destination: Path, source: Path = ROOT) -> Path:
    """Copy the files Git tracks in ``source``, as they stand on disk.

    Reading the working tree rather than a commit keeps uncommitted edits
    under test. Listing only tracked files keeps out whatever else is in the
    checkout, such as caches, virtual environments, and other tests' files.

    Parameters
    ----------
    destination : Path
        The directory to create and fill.
    source : Path
        The Git checkout to copy, which is this one by default.

    Returns
    -------
    Path
        ``destination``, ready to build.

    """
    listing = subprocess.run(
        # ruff: ignore[S607]  # Git comes from PATH in CI, as it does here.
        ["git", "ls-files", "-z"],
        capture_output=True,
        check=True,
        cwd=source,
        env=git_environment(),
        text=True,
    )
    destination.mkdir()
    for name in filter(None, listing.stdout.split("\0")):
        tracked = source / name
        if not tracked.is_file():
            continue  # Deleted in the working tree but still in the index.
        copied = destination / name
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tracked, copied)
    return destination


def build_environment() -> dict[str, str]:
    """Return this process's environment with any uv cache path made absolute.

    The Makefile exports a relative ``UV_CACHE_DIR``. ``uv`` would resolve it
    against the project it builds and pack that cache into the sdist.

    Returns
    -------
    dict[str, str]
        The environment to build with.

    """
    environment = dict(os.environ)
    if cache := environment.get("UV_CACHE_DIR"):
        environment["UV_CACHE_DIR"] = str(Path(cache).absolute())
    return environment


def uv_build(destination: Path, project: Path) -> Path:
    """Build ``project`` with the workflow's own ``uv build`` command.

    Parameters
    ----------
    destination : Path
        The directory ``uv build`` writes the distributions to.
    project : Path
        A private copy of the project, from ``copy_tracked_project``.

    Returns
    -------
    Path
        ``destination``, holding the sdist and the wheel.

    Raises
    ------
    ValueError
        If ``project`` is the live checkout, which other tests write to.

    """
    if project.resolve() == ROOT:
        message = "build a copy: other tests write to the live checkout"
        raise ValueError(message)
    uv = shutil.which("uv")
    if uv is None:
        pytest.fail("the test suite runs under uv, so the build must find it")
    completed = subprocess.run(  # ruff: ignore[S603]  # the resolved build command runs in a private copy.
        [uv, "build", "--out-dir", str(destination)],
        capture_output=True,
        check=False,
        cwd=project,
        env=build_environment(),
        text=True,
    )
    if completed.returncode != 0:
        pytest.fail(
            "`uv build` must succeed for the release test to mean anything:\n"
            f"{completed.stderr}"
        )
    return destination


def built_files(output: Path) -> dict[str, bytes]:
    """Return the sdist and wheel ``uv build`` wrote, keyed by name.

    ``uv build`` also drops a ``.gitignore`` in its output directory; the
    workflow stages only the distributions, so this does too.

    Parameters
    ----------
    output : Path
        The directory ``uv_build`` returned.

    Returns
    -------
    dict[str, bytes]
        Each distribution's name and content.

    """
    return {
        path.name: path.read_bytes()
        for path in output.iterdir()
        if path.suffix in {".whl", ".gz"}
    }
