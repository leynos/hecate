"""Behaviour: ``--locked`` refuses a stale lockfile and never rewrites it.

``test_provenance`` checks that the build goal routes through the gate that
passes ``--locked``. A text claim deserves the behaviour behind it: a matching
lockfile must sync, a stale one must fail, and neither may rewrite the lock.

The probe builds a throwaway project in a temporary directory. ``uv`` resolves
an empty dependency list ``--offline``, so the probe needs no network and
cannot perturb this repository's lock; what it exercises is uv's handling of
the flag, not this project's dependency graph.

Two levels are measured. The ``uv sync`` cases state what the flag does;
``TestTheBuildTarget`` runs the repository's own ``build`` recipe against the
same project, so a future edit to that recipe is exercised rather than read.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # ruff: ignore[S404]  # Runs a pinned executable, no shell.
from pathlib import Path

import pytest

from .reading import REPO_ROOT, RuffPolicyError, repository_files_present

#: The recipe ``TestTheBuildTarget`` drives. It is read, not rewritten: the
#: throwaway project supplies only the ``pyproject.toml`` and lockfile.
MAKEFILE = REPO_ROOT / "Makefile"

#: Files the build probes read. A mutation sandbox need not carry them, so
#: those cases skip; the direct ``uv`` probes read neither and stay active.
BUILD_PROBE_FILES = (MAKEFILE, REPO_ROOT / "scripts" / "uv_gate.py")
requires_build_probe_files = pytest.mark.skipif(
    not repository_files_present(*BUILD_PROBE_FILES),
    reason="the Makefile or scripts/uv_gate.py is absent from this working copy",
)

#: A project with nothing to resolve. ``--offline`` and an empty dependency
#: list keep the probe to one package, so it completes without a network and
#: cannot fail for a reason unrelated to the lockfile. The empty ``dev`` group
#: is what lets the build recipe's own ``--group dev`` resolve: without it uv
#: refuses the group, and the target case would fail for a reason that has
#: nothing to do with the lockfile.
_PROJECT = """\
[project]
name = "lock-probe"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[dependency-groups]
dev = []
"""

#: What ``--locked`` is meant to refuse: a requirement the lock does not
#: satisfy. Changing the version is the smallest edit that makes the existing
#: lock stale without touching a dependency.
_STALE_PROJECT = _PROJECT.replace('version = "0.1.0"', 'version = "0.2.0"')


def _uv() -> str:
    """Return the uv executable, or skip when the probe cannot run.

    Returns
    -------
    str
        The path to ``uv``, as the shell would resolve it.

    """
    executable = shutil.which("uv")
    if executable is None:
        pytest.skip("uv is not installed, so the locked-sync probe cannot run")
    return executable


def _uv_env() -> dict[str, str]:
    """Return the environment to run uv in, isolated from the caller's.

    ``UV_PROJECT_ENVIRONMENT`` names the environment ``uv sync`` targets and
    ``uv sync`` removes what the project does not declare; ``UV_PROJECT`` names
    the project; ``UV_WORKING_DIR`` moves the project root. Inheriting any of
    them would redirect the probe, and the first would uninstall packages from
    a real virtualenv. All three are dropped; everything else passes through,
    because the probes still need ``PATH`` to find uv.

    Returns
    -------
    dict[str, str]
        The caller's environment without the three redirecting variables.

    """
    redirected = ("UV_PROJECT_ENVIRONMENT", "UV_PROJECT", "UV_WORKING_DIR")
    return {key: value for key, value in os.environ.items() if key not in redirected}


def _uv_run(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``uv`` against ``project`` with output captured.

    Parameters
    ----------
    project : Path
        The directory holding the throwaway ``pyproject.toml``.
    *args : str
        The uv arguments, in order.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished run, with its streams decoded.

    """
    return subprocess.run(  # ruff: ignore[S603]  # Literal argv, no shell.
        [_uv(), *args],
        capture_output=True,
        check=False,
        cwd=project,
        env=_uv_env(),
        text=True,
    )


def _locked_project(tmp_path: Path, pyproject: str) -> tuple[Path, str]:
    """Write ``pyproject`` to ``tmp_path`` and lock it.

    Parameters
    ----------
    tmp_path : Path
        Where to write the project.
    pyproject : str
        The ``pyproject.toml`` body.

    Returns
    -------
    tuple[Path, str]
        The project directory and the lockfile's text as ``uv lock`` wrote it.

    Raises
    ------
    RuffPolicyError
        If the throwaway project cannot be locked. Returning an unlocked
        directory would let both cases below pass without a lockfile to
        refuse, which is the vacuous result this test exists to avoid.

    """
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    completed = _uv_run(tmp_path, "lock", "--offline")
    lock = tmp_path / "uv.lock"
    if completed.returncode != 0 or not lock.is_file():
        message = (
            "could not lock the throwaway project, so nothing below would be "
            f"refusing anything: {completed.stderr}"
        )
        raise RuffPolicyError(message)
    return tmp_path, lock.read_text(encoding="utf-8")


class TestLockedSync:
    """A matching lock syncs; a stale one fails; neither rewrites the lock."""

    def test_a_matching_lockfile_syncs(self, tmp_path: Path) -> None:
        """The negative control: ``--locked`` must not refuse a clean lock.

        Without this row a ``--locked`` that rejected everything would satisfy
        the stale case below, and the test would be measuring refusal rather
        than the difference between the two lockfiles.
        """
        project, before = _locked_project(tmp_path, _PROJECT)
        completed = _uv_run(project, "sync", "--locked", "--offline")
        assert completed.returncode == 0, (
            "--locked refused a lockfile that matches the project, so the "
            "flag is rejecting more than staleness and the `make build` it "
            f"guards would fail on a clean tree; stderr was {completed.stderr}"
        )
        after = (project / "uv.lock").read_text(encoding="utf-8")
        assert after == before, (
            "a permitted `uv sync --locked` rewrote the lockfile, so the flag "
            "does not leave a clean tree clean"
        )

    def test_a_stale_lockfile_is_refused(self, tmp_path: Path) -> None:
        """The reported defect: a lock that no longer matches must fail.

        The control is the same stale project synced without the flag, not a
        phrase in the refusal's stderr. A wording check would tie this case to
        uv's message and would still pass if the sync had failed for some other
        reason, whereas a plain sync that succeeds proves the staleness is the
        only difference between the two runs.
        """
        project, before = _locked_project(tmp_path, _PROJECT)
        (project / "pyproject.toml").write_text(_STALE_PROJECT, encoding="utf-8")

        refused = _uv_run(project, "sync", "--locked", "--offline")
        assert refused.returncode != 0, (
            "`uv sync --locked` succeeded against a lockfile the project no "
            "longer matches, so `make build` can install a resolution nobody "
            "reviewed"
        )

        allowed = _uv_run(project, "sync", "--offline")
        assert allowed.returncode == 0, (
            "the same stale project syncs without `--locked`, so the refusal "
            "above is about the flag; this control failing means the fixture "
            f"is broken rather than the lockfile: {allowed.stderr}"
        )
        assert (project / "uv.lock").read_text(encoding="utf-8") != before, (
            "an unlocked sync neither failed nor updated the lockfile, so it "
            "cannot be distinguished from the refused run and proves nothing "
            "about which one the flag refused"
        )

    def test_a_refused_sync_does_not_update_the_lockfile(self, tmp_path: Path) -> None:
        """A refused build must fail loudly rather than quietly fix the lock."""
        project, _ = _locked_project(tmp_path, _PROJECT)
        (project / "pyproject.toml").write_text(_STALE_PROJECT, encoding="utf-8")
        stale = (project / "uv.lock").read_text(encoding="utf-8")
        _uv_run(project, "sync", "--locked", "--offline")
        assert (project / "uv.lock").read_text(encoding="utf-8") == stale, (
            "the refused sync rewrote the lockfile anyway, so the failure is "
            "reported after the unreviewed resolution has already been "
            "written and a second run would succeed"
        )


@requires_build_probe_files
class TestTheBuildTarget:
    """The repository's own ``build`` recipe, driven over the throwaway project.

    The cases above state what ``--locked`` does when it is passed. That is one
    step short of the question this module exists for: does the gate's recipe
    still pass it? ``test_provenance`` reads the recipe's text, and a text
    assertion cannot say the flag reached uv. Running the recipe through
    ``make`` — with the throwaway directory as its working directory and the
    repository's Makefile as its input — answers both at once, and would fail
    if the flag were dropped, renamed or shadowed by a later variable.
    """

    def _make(self, project: Path, *goals: str) -> subprocess.CompletedProcess[str]:
        """Run ``make`` in ``project`` against this repository's Makefile.

        Parameters
        ----------
        project : Path
            The throwaway project, used as make's working directory so the
            recipe's relative paths and prerequisites resolve there.
        *goals : str
            The make goals to run.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished run, with its streams decoded.

        """
        # The recipe names `scripts/uv_gate.py` relative to make's working
        # directory, so point it at this checkout. Quoting keeps a checkout
        # path with a space intact through the recipe's shell expansion; `env`
        # drops the variables that would redirect the sync elsewhere.
        gate = REPO_ROOT / "scripts" / "uv_gate.py"
        argv = [
            "make",
            "-C",
            str(project),
            "-f",
            str(MAKEFILE),
            *goals,
            f'UV_GATE=python3 "{gate}"',
        ]
        return subprocess.run(  # ruff: ignore[S603]  # Literal argv, no shell.
            argv,
            capture_output=True,
            check=False,
            env=_uv_env(),
            text=True,
        )

    def test_the_build_target_syncs_a_matching_lockfile(self, tmp_path: Path) -> None:
        """The negative control: the recipe must not refuse a clean lock."""
        project, before = _locked_project(tmp_path, _PROJECT)
        completed = self._make(project, "build")
        assert completed.returncode == 0, (
            "`make build` failed against a lockfile that matches the project, "
            "so the recipe is refusing more than staleness; stderr was "
            f"{completed.stderr}"
        )
        assert (project / "uv.lock").read_text(encoding="utf-8") == before, (
            "`make build` rewrote the lockfile it had just validated, so the "
            "gate does not leave a clean tree clean"
        )

    def test_the_build_target_refuses_a_stale_lockfile(self, tmp_path: Path) -> None:
        """The defect the flag was added for, measured through the recipe."""
        project, before = _locked_project(tmp_path, _PROJECT)
        (project / "pyproject.toml").write_text(_STALE_PROJECT, encoding="utf-8")
        completed = self._make(project, "build")
        assert completed.returncode != 0, (
            "`make build` succeeded against a lockfile the project no longer "
            "matches, so the gate can install a resolution nobody reviewed"
        )
        assert (project / "uv.lock").read_text(encoding="utf-8") == before, (
            "the refused `make build` rewrote the lockfile anyway, so the "
            "failure is reported after the unreviewed resolution has already "
            "been written"
        )


class TestEnvironmentIsolation:
    """A sync must land in the throwaway project, whatever the caller exports.

    ``UV_PROJECT_ENVIRONMENT`` names the environment ``uv sync`` targets, so a
    caller who exported it — to keep a shared venv out of a checkout, say —
    would have these probes sync into *that* environment instead. Because
    ``uv sync`` also removes what the project does not declare, and the
    throwaway project declares nothing, the effect on a real venv is that its
    packages are uninstalled. The probe is supposed to touch only ``tmp_path``,
    so it has to drop the variable rather than inherit it.
    """

    def _name_outside(self, tmp_path: Path) -> Path:
        """Create an environment for the ambient variable to point at.

        It is made by ``uv`` itself so it is a real venv rather than an empty
        directory, which is what lets the assertions below say the probe left
        a working environment alone rather than that it created a folder.
        """
        named = tmp_path / "elsewhere"
        completed = _uv_run(tmp_path, "venv", str(named))
        assert completed.returncode == 0, (
            f"could not create the named environment: {completed.stderr}"
        )
        return named

    def test_a_named_project_environment_is_not_targeted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The ambient variable must not redirect the probe's sync."""
        project, _ = _locked_project(tmp_path, _PROJECT)
        named = self._name_outside(tmp_path)
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(named))

        completed = _uv_run(project, "sync", "--locked", "--offline")
        assert completed.returncode == 0, (
            f"the sync failed for an unrelated reason: {completed.stderr}"
        )
        assert (project / ".venv").is_dir(), (
            "the sync did not create the throwaway project's own environment, "
            "so it was redirected by the inherited UV_PROJECT_ENVIRONMENT and "
            f"wrote into {named} instead"
        )

    @requires_build_probe_files
    def test_the_build_target_is_not_redirected_either(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The recipe inherits the same environment, so it needs the same guard."""
        project, _ = _locked_project(tmp_path, _PROJECT)
        named = self._name_outside(tmp_path)
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(named))

        completed = TestTheBuildTarget()._make(project, "build")
        assert completed.returncode == 0, (
            f"`make build` failed for an unrelated reason: {completed.stderr}"
        )
        assert (project / ".venv").is_dir(), (
            "`make build` synced into the inherited UV_PROJECT_ENVIRONMENT "
            f"rather than the throwaway project, so a caller with that "
            f"variable exported would have had {named} rewritten"
        )


def test_the_probe_uses_the_uv_on_path() -> None:
    """The probe runs the uv a caller would get, and records which one.

    The version line is the whole assertion. ``scripts/uv_gate.py`` locates uv
    from the cleaned ``PATH`` rather than from a Makefile variable, so the
    probes above depend on a uv this environment can find. What this case
    adds is that the binary was present and answered, which is what a reader
    needs when every probe above has silently skipped.
    """
    completed = subprocess.run(  # ruff: ignore[S603]  # Literal argv, no shell.
        [_uv(), "--version"],
        capture_output=True,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, (
        "`uv --version` failed, so every probe above would skip or fail for a "
        f"reason unrelated to the lockfile; stderr was {completed.stderr}"
    )
    assert "uv " in completed.stdout, (
        f"the PATH-resolved uv printed an unexpected version line: {completed.stdout!r}"
    )
