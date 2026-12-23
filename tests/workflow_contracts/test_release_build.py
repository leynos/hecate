"""Check that the release tests build away from the checkout they run in.

The suite runs in parallel, and other tests write to the checkout while a
build reads it. Hypothesis creates and removes ``.hypothesis/tmp`` there, and
Hatchling walks every directory in the project, so a build in the checkout
fails when that directory vanishes part-way through the walk.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[S404]  # Git builds the repository under test.
import typing as typ

import pytest

from .ci_workflows import ROOT
from .release_build import (
    build_environment,
    copy_tracked_project,
    git_environment,
    uv_build,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """Return a Git repository holding tracked, ignored, and untracked files."""
    root = tmp_path / "repository"
    for name, content in {
        ".gitignore": ".hypothesis/\n",
        "pyproject.toml": "[project]\n",
        "package/module.py": "VALUE = 1\n",
        "package/removed.py": "",
        ".hypothesis/tmp/table": "",
        ".venv-coverage/bin/python": "",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for arguments in (["init", "--quiet"], ["add", ".gitignore", "*.toml", "package"]):
        subprocess.run(  # ruff: ignore[S603]  # fixed Git commands.
            ["git", *arguments],  # ruff: ignore[S607]  # Git comes from PATH in CI.
            check=True,
            cwd=root,
            env=git_environment(),
        )
    return root


def test_the_copy_holds_the_tracked_files_as_they_stand(
    repository: Path, tmp_path: Path
) -> None:
    """Uncommitted edits are built; ignored and untracked files are not.

    A file deleted but still in the index is absent from the checkout, so the
    copy leaves it out rather than failing.
    """
    (repository / "package" / "module.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repository / "package" / "removed.py").unlink()

    copy = copy_tracked_project(tmp_path / "copy", repository)

    files = {
        path.relative_to(copy).as_posix(): path.read_text(encoding="utf-8")
        for path in copy.rglob("*")
        if path.is_file()
    }
    assert files == {
        ".gitignore": ".hypothesis/\n",
        "pyproject.toml": "[project]\n",
        "package/module.py": "VALUE = 2\n",
    }, "the copy must hold the tracked files' current content and nothing else"


@pytest.mark.parametrize(
    "name",
    [
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    ],
)
def test_the_copy_ignores_a_callers_repository(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Git hooks export these; they must not redirect the copy elsewhere."""
    monkeypatch.setenv(name, str(tmp_path / "elsewhere"))

    copy = copy_tracked_project(tmp_path / "copy", repository)

    assert (copy / "package" / "module.py").is_file(), (
        f"{name} must not change which repository is copied"
    )


def test_the_git_environment_drops_only_repository_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git's own list decides what goes, and everything else stays."""
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", "/elsewhere")
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", "/elsewhere")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Someone")

    environment = git_environment()

    assert "GIT_ALTERNATE_OBJECT_DIRECTORIES" not in environment, (
        "a caller's extra object stores must not reach the test's repository"
    )
    assert "GIT_OBJECT_DIRECTORY" not in environment, (
        "a caller's object store must not reach the test's repository"
    )
    assert environment["GIT_AUTHOR_NAME"] == "Someone", (
        "a setting that belongs to no repository must stay"
    )


def test_a_build_refuses_the_live_checkout(tmp_path: Path) -> None:
    """Building the shared checkout is an error, not an occasional failure."""
    with pytest.raises(ValueError, match="live checkout"):
        uv_build(tmp_path / "dist", ROOT)
    assert not (tmp_path / "dist").exists(), "a refused build must write nothing"


def test_a_relative_uv_cache_stays_outside_the_project(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The Makefile's relative cache keeps its place when the build moves.

    ``uv`` resolves ``UV_CACHE_DIR`` against its working directory, so a
    relative value would put a cache inside the copy and into its sdist.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("UV_CACHE_DIR", ".uv-cache")

    assert build_environment()["UV_CACHE_DIR"] == str(tmp_path / ".uv-cache"), (
        "the cache must stay where the caller's directory put it"
    )


def test_an_unset_uv_cache_stays_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the Makefile's setting, ``uv`` keeps its own default cache."""
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)

    assert "UV_CACHE_DIR" not in build_environment(), (
        "the build must not invent a cache location"
    )
