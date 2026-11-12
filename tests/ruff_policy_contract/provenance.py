"""Read the files that say which Ruff the gate runs and how it is built.

A rule inventory is only meaningful against a named binary, and a policy that
can be re-resolved at install time is not a policy. These readers answer the
questions the provenance contract asks: what version ``uv.lock`` pins, and
what recipe ``make build`` runs to install it. Both are read as text rather
than trusted as convention, so a Makefile edit that drops the lockfile pin
fails a test instead of quietly re-resolving.
"""

from __future__ import annotations

import re
import tomllib
import typing as typ

from .reading import REPO_ROOT, RuffPolicyError

if typ.TYPE_CHECKING:
    from pathlib import Path


def locked_ruff_version(lock_text: str) -> str:
    """Return the Ruff version ``uv.lock`` pins.

    Parameters
    ----------
    lock_text : str
        The lockfile source to read.

    Returns
    -------
    str
        The single version recorded for the ``ruff`` package.

    Raises
    ------
    RuffPolicyError
        If the lockfile has no ``ruff`` package entry or more than one. Two
        entries mean the lock is not the flat single-environment lock this
        test understands, and picking either would assert against a version
        the resolver may not install.

    """
    document = tomllib.loads(lock_text)
    packages = document.get("package", [])
    if not isinstance(packages, list):
        message = "uv.lock has no package list"
        raise RuffPolicyError(message)
    versions = [
        package.get("version")
        for package in packages
        if isinstance(package, dict) and package.get("name") == "ruff"
    ]
    if len(versions) != 1 or not isinstance(versions[0], str):
        message = f"uv.lock must pin exactly one ruff version, got {versions!r}"
        raise RuffPolicyError(message)
    return versions[0]


def _read(path: Path) -> str:
    """Return one repository file's text, or say which file could not be read.

    The read is a boundary of its own so the parsers can be functions of text.
    A parser that opened its own file could only be exercised against the real
    one, which means a case could not show what it does with a continuation or
    a missing goal without the repository being edited to contain one.

    Parameters
    ----------
    path : Path
        The file to read.

    Returns
    -------
    str
        The file's text, decoded as UTF-8.

    Raises
    ------
    RuffPolicyError
        If the file cannot be read. ``FileNotFoundError`` is an ``OSError``,
        so an absent file surfaces as the same policy error a partial checkout
        raises everywhere else rather than as a raw exception no contract here
        handles.

    """
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        message = f"cannot read {path}: {error}"
        raise RuffPolicyError(message) from error


def lock_text() -> str:
    """Return the committed ``uv.lock`` source.

    Returns
    -------
    str
        The lockfile's text, unwritten by this reader.

    """
    return _read(REPO_ROOT / "uv.lock")


def makefile_text() -> str:
    """Return the Makefile source.

    Returns
    -------
    str
        The Makefile's text, which the goals are read out of.

    """
    return _read(REPO_ROOT / "Makefile")


def recipe_text(makefile: str, goal: str) -> str:
    """Return a goal's recipe with continuations joined.

    The Makefile is a parameter rather than a file this reads, so a case can
    hold the reader to a recipe spelled in the case itself. The repository's
    own target is then one caller among others, and a change to the parser
    cannot be validated only against the one file it happens to agree with.

    Parameters
    ----------
    makefile : str
        The Makefile source to read the recipe out of.
    goal : str
        The goal's name, as written before the colon.

    Returns
    -------
    str
        The recipe as one line of whitespace-separated words, so a command
        split across continuations can be matched as a single string.

    Raises
    ------
    RuffPolicyError
        If the Makefile declares no recipe for the goal.

    """
    match = re.search(
        rf"^{re.escape(goal)}:.*?\n((?:[ \t].*\n|[ \t].*)+)",
        makefile,
        flags=re.MULTILINE,
    )
    if match is None:
        message = f"{goal} has no recipe in the Makefile"
        raise RuffPolicyError(message)
    return " ".join(match.group(1).replace("\\\n", " ").split())


def uv_gate_text() -> str:
    """Return the source of the ``uv_gate`` helper the build goal runs.

    Returns
    -------
    str
        ``scripts/uv_gate.py``'s text, from which the lockfile switch is read.

    """
    return _read(REPO_ROOT / "scripts" / "uv_gate.py")


