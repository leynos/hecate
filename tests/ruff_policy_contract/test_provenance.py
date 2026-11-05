"""Contract: the gate runs the Ruff that ``uv.lock`` pins.

The inventory in ``enabled_rules.txt`` records one binary's resolution, and
``test_inventory`` compares it against whatever Ruff the virtualenv holds. That
comparison is only a contract while the virtualenv is built from the lock: a
``make build`` free to re-resolve can install a version nobody reviewed, and
the inventory test would then fail for a reason that has nothing to do with
the rule selection.

Two things make the version reproducible, so both are checked. The build goal
must route through ``scripts/uv_gate.py prepare``, whose ``uv sync``
invocations carry ``--locked``, so a lockfile whose content would have to
change is refused; and the version the lock names must be the version the
interpreter actually imports, which is the end of the chain the inventory
points at.
"""

from __future__ import annotations

import pytest

from .provenance import (
    goal_body,
    lock_text,
    locked_ruff_version,
    uv_gate_text,
)
from .reading import (
    REPO_ROOT,
    RuffPolicyError,
    installed_ruff_version,
    repository_files_present,
)

#: The files this module reads beyond the ones every contract needs. The
#: shared predicate only covers the configuration and the sampled module, so
#: naming these here is what makes a partial checkout skip instead of raising
#: ``FileNotFoundError`` out of ``lock_text`` or ``goal_body``.
REQUIRED_FILES = (REPO_ROOT / "uv.lock", REPO_ROOT / "Makefile")

pytestmark = pytest.mark.skipif(
    not repository_files_present(*REQUIRED_FILES),
    reason=(
        "a file the provenance contract reads is not present in this working "
        "copy (for example inside a mutation-testing sandbox)"
    ),
)


class TestLockedBinary:
    """The lockfile, the build recipe, and the binary must name one version."""

    def test_the_lock_pins_the_ruff_the_gate_runs(self) -> None:
        """A lock and a virtualenv that disagree mean the inventory is stale."""
        locked = locked_ruff_version(lock_text())
        installed = installed_ruff_version()
        assert locked == installed, (
            f"uv.lock pins Ruff {locked} but the gate runs {installed}. The "
            "virtualenv was not built from the lock, so the rule inventory "
            "describes neither version; run `make build` and review whatever "
            "it changes"
        )

    def test_the_build_goal_routes_through_the_locked_gate(self) -> None:
        """A build recipe that bypasses the gate may re-resolve the lock."""
        recipe = goal_body("build").split()
        assert "$(UV_GATE)" in recipe and "prepare" in recipe, (
            "the build target must run the uv gate's `prepare`, which passes "
            "`--locked` to `uv sync`, so a lockfile that no longer matches the "
            "resolution fails instead of silently installing a different "
            f"Ruff; the recipe is: {' '.join(recipe)}"
        )

    def test_the_gate_syncs_against_the_lockfile(self) -> None:
        """A gate that can re-resolve installs a Ruff nobody reviewed."""
        gate = uv_gate_text()
        assert gate.count('"sync", "--locked"') == 2, (
            "both `uv sync` invocations in `scripts/uv_gate.py` must carry "
            "`--locked`; the online retry is as capable of re-resolving as "
            "the offline first attempt"
        )


class TestGoalReader:
    """The Makefile reader the build check depends on."""

    def test_reads_the_recipe_with_continuations_joined(self) -> None:
        """The sync flags must survive the reader, not just the goal name.

        The interpreter is spelled ``$(UV)`` in the recipe, so the fragment
        asserted is the flag sequence rather than the whole command line.
        """
        assert "sync --locked --group dev" in goal_body("build"), (
            "the `build` recipe does not contain `sync --locked --group dev`; "
            "either `goal_body` dropped a flag while joining continuations, "
            "or the `build` recipe changed its `uv sync` flags"
        )

    def test_rejects_a_goal_that_has_no_recipe(self) -> None:
        """A renamed target must fail, not compare an empty recipe as clean."""
        with pytest.raises(RuffPolicyError, match="no recipe"):
            goal_body("no-such-goal-exists")
