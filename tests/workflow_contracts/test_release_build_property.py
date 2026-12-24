"""Properties of the private build copy, over generated trees and settings.

The examples in ``test_release_build.py`` name the files and variables that
matter in practice. These properties cover the space around them.
"""

from __future__ import annotations

import enum
import os
import subprocess  # ruff: ignore[S404]  # Git builds the repository under test.
import tempfile
from pathlib import Path
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

from .release_build import build_environment, copy_tracked_project, git_environment

#: Paths without a clash between a file and a directory. Some need quoting in
#: any listing that is not separated by null characters.
_PATHS = ("top.txt", "a b.txt", "é.txt", "line\nbreak.txt", "pkg/one.py", "pkg/x/y.py")
_SETTINGS = settings(max_examples=50, deadline=None)


class _State(enum.Enum):
    """How a file in the checkout relates to Git's index."""

    TRACKED = enum.auto()
    MODIFIED = enum.auto()
    DELETED = enum.auto()
    UNTRACKED = enum.auto()
    IGNORED = enum.auto()


_INDEXED = {_State.TRACKED, _State.MODIFIED, _State.DELETED}


def _git(*arguments: str, cwd: Path | None = None) -> str:
    """Return the output of a Git command that ignores the caller's repository."""
    completed = subprocess.run(  # ruff: ignore[S603]  # fixed Git commands.
        ["git", *arguments],  # ruff: ignore[S607]  # Git comes from PATH in CI.
        capture_output=True,
        check=True,
        cwd=cwd,
        env=git_environment(),
        text=True,
    )
    return completed.stdout


#: What Git itself says belongs to one repository.
_LOCAL_NAMES = frozenset(_git("rev-parse", "--local-env-vars").split())
#: Some start as Git's own do, because the prefix alone decides nothing.
_OTHER_NAMES = st.from_regex(r"(GIT_)?[A-Z][A-Z0-9_]{0,12}", fullmatch=True).filter(
    lambda name: name not in _LOCAL_NAMES
)
_VALUES = st.text("abc/=: é", max_size=8)


@given(
    local=st.dictionaries(st.sampled_from(sorted(_LOCAL_NAMES)), _VALUES),
    others=st.dictionaries(_OTHER_NAMES, _VALUES),
)
@_SETTINGS
def test_git_environment_removes_exactly_the_repository_settings(
    local: dict[str, str], others: dict[str, str]
) -> None:
    """Every other variable keeps its value."""
    with mock.patch.dict(os.environ, local | others, clear=True):
        assert git_environment() == others, (
            "only the variables that Git lists as repository-local may go"
        )


def _write(root: Path, name: str, content: bytes) -> None:
    """Write one file and the directories above it."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _build_checkout(root: Path, tree: dict[str, tuple[_State, bytes]]) -> None:
    """Create a repository whose files are in the given states."""
    root.mkdir()
    _git("init", "--quiet", cwd=root)
    # The content that Git indexes differs from every generated content.
    for name, (state, content) in tree.items():
        _write(root, name, b"indexed" if state is _State.MODIFIED else content)
    indexed = [name for name, (state, _) in tree.items() if state in _INDEXED]
    if indexed:
        _git("add", "--", *indexed, cwd=root)
    for name, (state, content) in tree.items():
        if state is _State.MODIFIED:
            _write(root, name, content)
        elif state is _State.DELETED:
            (root / name).unlink()
        elif state is _State.IGNORED:
            with (root / ".git" / "info" / "exclude").open("a") as patterns:
                patterns.write(f"/{name.replace(chr(10), '?')}\n")


@given(
    tree=st.dictionaries(
        st.sampled_from(_PATHS),
        st.tuples(st.sampled_from(_State), st.binary(max_size=6)),
    )
)
@_SETTINGS
def test_copy_holds_exactly_the_tracked_files_on_disk(
    tree: dict[str, tuple[_State, bytes]],
) -> None:
    """Edits are copied; deleted, untracked and ignored files are not."""
    with tempfile.TemporaryDirectory() as directory:
        checkout = Path(directory) / "checkout"
        _build_checkout(checkout, tree)

        copy = copy_tracked_project(Path(directory) / "copy", checkout)

        copied = {
            path.relative_to(copy).as_posix(): path.read_bytes()
            for path in copy.rglob("*")
            if path.is_file()
        }
    assert copied == {
        name: content
        for name, (state, content) in tree.items()
        if state in {_State.TRACKED, _State.MODIFIED}
    }, "the copy must hold the tracked files' current content and nothing else"


@given(
    cache=st.none()
    | st.lists(
        st.sampled_from([".", "..", ".uv-cache", "a b", "é"]), min_size=1, max_size=4
    ).map("/".join)
)
@_SETTINGS
def test_build_environment_anchors_a_relative_cache(cache: str | None) -> None:
    """A relative cache becomes absolute, and an unset one stays unset."""
    given_environment = {} if cache is None else {"UV_CACHE_DIR": cache}
    with mock.patch.dict(os.environ, given_environment, clear=True):
        environment = build_environment()

    if cache is None:
        assert not environment, "the build must not invent a cache location"
        return
    assert Path(environment["UV_CACHE_DIR"]).is_absolute(), (
        "uv must not resolve the cache against the project it builds"
    )
    assert environment == {"UV_CACHE_DIR": str(Path(cache).absolute())}, (
        "the cache must stay where the caller's directory put it"
    )
