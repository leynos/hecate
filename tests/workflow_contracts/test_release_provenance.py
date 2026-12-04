"""Provenance checks the release must pass before it becomes visible.

A release ships bytes plus the bundle that attests them. Two properties are
checked here, because either alone is satisfiable by a bundle that proves
nothing: the bundle must name every digest the release ships, and it must be a
signed attestation rather than a file that merely lists them. The digest rule
is stated in ``test_release_reconciliation.py``; these tests drive the
workflow's own check step against releases that would pass a weaker one.
"""

from __future__ import annotations

import base64
import json
import sys

import pytest

from . import release_scenario as scene
from .release_workflow import (
    FakeRelease,
    attestation_bundle,
    run_bash,
    step_script,
    unsigned_bundle,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="The release workflow's steps run under Bash on Linux.",
)


def test_a_recovered_bundle_must_cover_every_byte_the_release_ships(
    fake: FakeRelease,
) -> None:
    """A mixed-run release cannot publish on a bundle that covers part of it.

    A first run uploaded only the wheel to PyPI and stopped before attaching
    its bundle. The re-run rebuilds different bytes, so the release ends up
    shipping the first run's wheel beside the re-run's sdist -- a set no single
    run attested. Attaching the first run's bundle, as the recovery instructs,
    leaves the check reading subjects rather than a filename: the sdist is
    uncovered, so the release stays a draft.
    """
    for name in scene.ARTEFACTS:
        (fake.pypi / name).unlink(missing_ok=True)
        (fake.github / name).unlink(missing_ok=True)
    (fake.pypi / scene.PYPI_ONLY).write_bytes(b"the first run's wheel")

    # The re-run completes the PyPI side: it uploads the three names the
    # interrupted run never sent, so the release now mixes both builds.
    scene.draft_and_publish_pypi(fake)
    cwd, env = scene.job_directory(fake, "publish-release")
    for name in scene.PUBLISH_STEPS:
        scene.run_required("publish-release", name, cwd, env)
    scene.run_required(
        "publish-release", "Upload the assets the release lacks", cwd, env
    )
    scene.run_required("publish-release", "Re-fetch the PyPI index", cwd, env)
    # The documented recovery: attach the bundle the first run attested.
    (fake.github / scene.BUNDLE).write_bytes(
        attestation_bundle({
            scene.PYPI_ONLY: b"the first run's wheel",
            scene.GITHUB_ONLY: b"the first run's sdist",
        })
    )

    completed = run_bash(
        step_script("publish-release", "Check both destinations hold the same bytes"),
        cwd,
        fake.env(GITHUB_REF_NAME=scene.TAG, GITHUB_OUTPUT=str(cwd / "output")),
    )

    assert completed.returncode != 0, (
        "a bundle that covers part of the release must not let it publish"
    )
    assert f"{scene.NEITHER} has no provenance" in completed.stderr, (
        "the check must name the artefact the bundle does not attest"
    )
    assert not [call for call in fake.calls("gh") if call[:2] == ["release", "edit"]], (
        "the release must stay a draft until every shipped digest is attested"
    )


def test_an_unsigned_bundle_cannot_publish_the_release(fake: FakeRelease) -> None:
    """A file that names the shipped digests is not provenance without a signature.

    The subjects match the release exactly, so the digest comparison passes;
    only authenticating the bundle shows that nothing signed those claims.
    """
    for name in scene.ARTEFACTS:
        (fake.pypi / name).unlink(missing_ok=True)
        (fake.github / name).unlink(missing_ok=True)
    scene.draft_and_publish_pypi(fake)
    cwd = scene.publish_release(fake, scene.ReleaseRun(verify=False))
    (fake.github / scene.BUNDLE).write_bytes(
        unsigned_bundle({name: scene.local(name) for name in scene.ARTEFACTS})
    )

    completed = run_bash(
        step_script("publish-release", "Check both destinations hold the same bytes"),
        cwd,
        fake.env(GITHUB_REF_NAME=scene.TAG, GITHUB_OUTPUT=str(cwd / "output")),
    )

    assert completed.returncode != 0, (
        "an unsigned bundle must not let the release publish"
    )
    assert "has no signature covering its payload" in completed.stderr, (
        "the failure must say the bundle is unsigned"
    )
    assert not [call for call in fake.calls("gh") if call[:2] == ["release", "edit"]], (
        "the release must stay a draft until its provenance is authenticated"
    )


def test_a_tampered_bundle_cannot_publish_the_release(fake: FakeRelease) -> None:
    """Editing the statement after signing must invalidate the bundle.

    The extra subject leaves every shipped digest covered, so the digest
    comparison passes; only authenticating the bundle notices that the payload
    no longer matches the signature over it.
    """
    for name in scene.ARTEFACTS:
        (fake.pypi / name).unlink(missing_ok=True)
        (fake.github / name).unlink(missing_ok=True)
    scene.draft_and_publish_pypi(fake)
    cwd = scene.publish_release(fake, scene.ReleaseRun(verify=False))
    document = json.loads(
        attestation_bundle({name: scene.local(name) for name in scene.ARTEFACTS})
    )
    statement = json.loads(base64.b64decode(document["dsseEnvelope"]["payload"]))
    statement["subject"].append({"name": "extra.whl", "digest": {"sha256": "0" * 64}})
    document["dsseEnvelope"]["payload"] = base64.b64encode(
        json.dumps(statement).encode()
    ).decode()
    (fake.github / scene.BUNDLE).write_bytes(json.dumps(document).encode())

    completed = run_bash(
        step_script("publish-release", "Check both destinations hold the same bytes"),
        cwd,
        fake.env(GITHUB_REF_NAME=scene.TAG, GITHUB_OUTPUT=str(cwd / "output")),
    )

    assert completed.returncode != 0, (
        "a bundle edited after signing must not let the release publish"
    )
    assert "has no signature covering its payload" in completed.stderr, (
        "the failure must say the bundle's signature no longer matches it"
    )
    assert not [call for call in fake.calls("gh") if call[:2] == ["release", "edit"]], (
        "the release must stay a draft until its provenance authenticates"
    )
