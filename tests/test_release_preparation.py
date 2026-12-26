"""Verify the release target prepares the locked development environment."""

from __future__ import annotations

import pathlib
import subprocess  # ruff: ignore[S404]  # Fixed local Make command.


def test_release_prepares_before_building() -> None:
    """Inspect Make's expanded plan without installing or publishing anything."""
    plan = subprocess.run(
        ["/usr/bin/make", "--no-print-directory", "-n", "build-release"],
        cwd=pathlib.Path(__file__).resolve().parents[1],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout
    prepare = "scripts/uv_gate.py prepare --group dev"
    assert prepare in plan
    assert plan.index(prepare) < plan.index("scripts/uv_gate.py run --")
