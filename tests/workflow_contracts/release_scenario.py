"""Shared staging for the release's end-to-end reconciliation tests.

``test_release_reconciliation.py`` and ``test_release_rerun.py`` both drive the
checked-in steps of ``draft-release``, ``publish-pypi``, and
``publish-release`` against the same ``gh`` and ``curl`` stand-ins. The
scenario they share lives here: one workspace per job, this run's artefacts and
bundle, and the destinations seeded with one name per reconciliation case.
"""

from __future__ import annotations

import dataclasses as dc
import re
import shutil
import typing as typ

import pytest

from .release_workflow import (
    FakeRelease,
    attestation_bundle,
    fake_release,
    link_scripts,
    outputs,
    run_bash,
    step,
    step_script,
)

if typ.TYPE_CHECKING:
    import pathlib as pth
    import subprocess

TAG = "v1.2.3"
#: The bundle is named after the tag, not the run, so a re-run meets the name
#: the release already holds and uploads nothing.
BUNDLE = f"hecate-enforce-{TAG}.sigstore.json"
#: One name per reconciliation case: PyPI only, GitHub only, neither, both.
PYPI_ONLY, GITHUB_ONLY, NEITHER, BOTH = (
    "hecate_enforce-1.2.3-py3-none-any.whl",
    "hecate_enforce-1.2.3-cp314-cp314-linux.whl",
    "hecate_enforce-1.2.3-cp314-cp314-macos.whl",
    "hecate_enforce-1.2.3.tar.gz",
)
ARTEFACTS = (PYPI_ONLY, GITHUB_ONLY, NEITHER, BOTH)
DRAFT_STEP = "Note whether the release is a draft"
PUBLISH_STEPS = (
    DRAFT_STEP,
    "Fetch the PyPI index",
    "List the release assets",
    "Stage the assets the release lacks",
    "Check the fetched PyPI bytes",
)


def local(name: str) -> bytes:
    """Return the bytes this run's build produced for ``name``."""
    return f"rebuilt {name}".encode()


def local_bundle() -> bytes:
    """Return a bundle attesting every artefact this run's build produced."""
    return attestation_bundle({name: local(name) for name in ARTEFACTS})


@dc.dataclass(frozen=True, slots=True)
class Job:
    """How one job's workspace is staged.

    ``label`` names the workspace directory, so a test can stage the same job
    twice -- once per run -- without reusing a directory that already holds the
    first run's output. ``dist_from`` models the ``release-dist`` artefact
    hand-off: the job starts with the ``dist`` directory another job uploaded,
    rather than with a fresh copy of this run's build. ``tag`` is the pushed tag
    the steps read; it names the release and, for a synthetic build, the
    bundle.
    """

    label: str | None = None
    dist_from: pth.Path | None = None
    tag: str = TAG


def job_directory(
    fake: FakeRelease, job: str, staged: Job | None = None
) -> tuple[pth.Path, dict[str, str]]:
    """Stage one job's workspace with this run's artefacts and bundle.

    ``job`` names the step lookup; ``staged`` says how the workspace is laid
    out. A test that passes ``dist_from`` is asserting that the workflow's own
    paths carry the bytes, not that each job can rebuild them.
    """
    options = staged or Job()
    cwd = fake.root / (options.label or job)
    if options.dist_from is None:
        for name in ARTEFACTS:
            (cwd / "dist" / "publish").mkdir(parents=True, exist_ok=True)
            (cwd / "dist" / "publish" / name).write_bytes(local(name))
        (cwd / "dist" / "attestations").mkdir(parents=True)
        (cwd / "dist" / "attestations" / BUNDLE).write_bytes(local_bundle())
    else:
        shutil.copytree(options.dist_from, cwd / "dist")
    link_scripts(cwd)
    return cwd, fake.env(GITHUB_REF_NAME=options.tag, GITHUB_OUTPUT=str(cwd / "output"))


_STEP_OUTPUT = re.compile(r"\$\{\{\s*steps\.([\w-]+)\.outputs\.([\w-]+)\s*\}\}")


def _reference(template: str, step_id: str, name: str, stated: dict[str, str]) -> str:
    """Return the value a ``steps.<id>.outputs.<name>`` reference resolves to.

    The workflow writes a step's outputs under whichever key the script chose,
    which is usually but not always ``<id>-<name>``; the bare key is the other
    form in use.
    """
    for key in (f"{step_id}-{name}", name):
        if key in stated:
            return stated[key]
    msg = f"no output {step_id}.{name} was written by the preceding steps"
    raise AssertionError(msg)


def _substitute(value: str, stated: dict[str, str]) -> str:
    """Replace each ``steps.<id>.outputs.<name>`` reference with its value."""
    return _STEP_OUTPUT.sub(
        lambda match: _reference(value, match.group(1), match.group(2), stated),
        value,
    )


def run_step(
    job: str, name: str, cwd: pth.Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run one step with its declared ``env`` resolved as GitHub Actions does.

    Resolving the declaration rather than restating it means the test exercises
    the workflow's real wiring, including any variable a step opts into.
    """
    stated = outputs(cwd / "output")
    declared = typ.cast("dict[str, str]", step(job, name).get("env") or {})
    resolved = {
        variable: _substitute(str(value), stated)
        for variable, value in declared.items()
    }
    return run_bash(step_script(job, name), cwd, {**env, **resolved})


def run_required(job: str, name: str, cwd: pth.Path, env: dict[str, str]) -> None:
    """Run one step and require it to succeed."""
    completed = run_step(job, name, cwd, env)
    assert completed.returncode == 0, (  # ruff: ignore[S101]  # a test helper's contract.
        f"{job}/{name}: {completed.stderr}"
    )


def snapshot_release(
    fake: FakeRelease, *, create: bool = False, staged: Job | None = None
) -> pth.Path:
    """Create or reuse the draft and snapshot its assets; return the workspace."""
    cwd, env = job_directory(fake, "draft-release", staged)
    if create:
        run_required("draft-release", "Create or reuse the draft release", cwd, env)
    run_required("draft-release", "Snapshot the release assets", cwd, env)
    return cwd


def publish_pypi_from_snapshot(
    fake: FakeRelease, snapshot: pth.Path, *, staged: Job | None = None
) -> bool:
    """Stage PyPI's upload set from a snapshot and model the upload.

    Returns whether the step told the workflow that artefacts remain to upload,
    which is the condition the workflow's upload step reads.
    """
    cwd, env = job_directory(fake, "publish-pypi", staged)
    shutil.copytree(snapshot / "github-state", cwd / "github-state")
    run_required("publish-pypi", "Fetch the PyPI index", cwd, env)
    run_required("publish-pypi", "Skip artefacts already on PyPI", cwd, env)
    if outputs(cwd / "output")["remaining"] != "true":
        return False
    for artefact in (cwd / "dist" / "publish").iterdir():
        already_held = (fake.pypi / artefact.name).exists()
        assert not already_held, (  # ruff: ignore[S101]  # a test helper's contract.
            "PyPI never overwrites"
        )
        shutil.copyfile(artefact, fake.pypi / artefact.name)
    return True


def draft_and_publish_pypi(fake: FakeRelease) -> None:
    """Run the snapshot, the PyPI staging, and the modelled PyPI upload."""
    snapshot = snapshot_release(fake)
    publish_pypi_from_snapshot(fake, snapshot)


@dc.dataclass(frozen=True, slots=True)
class ReleaseRun:
    """How one ``publish-release`` run should be staged.

    ``draft`` is the state the stand-in reports for the release, so a test can
    model a re-run against an already published one. ``publish`` runs the final
    step that un-drafts the release.
    """

    label: str = "publish-release"
    verify: bool = True
    draft: bool | None = None
    publish: bool = False
    dist_from: pth.Path | None = None
    tag: str = TAG


def publish_release(fake: FakeRelease, run: ReleaseRun | None = None) -> pth.Path:
    """Run ``publish-release`` up to its digest check; return its workspace."""
    options = run or ReleaseRun()
    cwd, env = job_directory(
        fake,
        "publish-release",
        Job(label=options.label, dist_from=options.dist_from, tag=options.tag),
    )
    if options.draft is not None:
        env = {**env, "FAKE_RELEASE_DRAFT": "true" if options.draft else "false"}
    for name in PUBLISH_STEPS:
        run_required("publish-release", name, cwd, env)
    run_required("publish-release", "Upload the assets the release lacks", cwd, env)
    # The index is re-read after the upload, so the digest check sees PyPI's
    # state now rather than the copy fetched before anything was published.
    run_required("publish-release", "Re-fetch the PyPI index", cwd, env)
    if options.verify:
        run_required(
            "publish-release", "Check both destinations hold the same bytes", cwd, env
        )
    if options.publish:
        run_required("publish-release", "Publish the GitHub Release", cwd, env)
    return cwd


def publish_after_check(
    fake: FakeRelease,
    run: str,
    *,
    draft: bool,
    dist_from: pth.Path,
) -> bool:
    """Run ``publish-release`` as GitHub does: the check gates publication.

    Every step before the digest check runs, and the publish step runs only
    when the check exits zero, because GitHub stops a job at its first failing
    step. Returns whether the release was published.
    """
    snapshot = snapshot_release(
        fake,
        create=True,
        staged=Job(label=f"draft-release-{run}", dist_from=dist_from, tag=TAG),
    )
    publish_pypi_from_snapshot(
        fake,
        snapshot,
        staged=Job(label=f"publish-pypi-{run}", dist_from=dist_from, tag=TAG),
    )
    cwd = publish_release(
        fake,
        ReleaseRun(
            label=f"publish-release-{run}",
            draft=draft,
            verify=False,
            dist_from=dist_from,
            tag=TAG,
        ),
    )
    env = fake.env(GITHUB_REF_NAME=TAG, GITHUB_OUTPUT=str(cwd / "output"))
    checked = run_step(
        "publish-release", "Check both destinations hold the same bytes", cwd, env
    )
    if checked.returncode != 0:
        return False
    run_required("publish-release", "Publish the GitHub Release", cwd, env)
    return True


def publication_edits(fake: FakeRelease) -> list[list[str]]:
    """Return the ``gh release edit`` calls that could make a release visible."""
    return [
        call
        for call in fake.calls("gh")
        if call[:2] == ["release", "edit"] and "--draft=false" in call
    ]


def holdings(directory: pth.Path) -> dict[str, bytes]:
    """Return each file's bytes in one destination."""
    return {path.name: path.read_bytes() for path in directory.iterdir()}


@pytest.fixture
def fake(tmp_path: pth.Path) -> FakeRelease:
    """Return destinations seeded with one name per reconciliation case."""
    release = fake_release(tmp_path)
    (release.pypi / PYPI_ONLY).write_bytes(b"pypi")
    (release.github / GITHUB_ONLY).write_bytes(b"github")
    (release.pypi / BOTH).write_bytes(b"both")
    (release.github / BOTH).write_bytes(b"both")
    return release
