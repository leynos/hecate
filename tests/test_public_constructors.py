"""Check that new settings do not move the arguments that callers already pass.

The configuration and result classes are public, so code outside Hecate may
build them with positional arguments. A field added between two others would
silently give one of those arguments a new meaning.
"""

from __future__ import annotations

import inspect

import pytest

from hecate.checker import ArchitectureCheckResult
from hecate.config import HecateConfig


@pytest.mark.parametrize(
    ("public", "released"),
    [
        pytest.param(
            ArchitectureCheckResult,
            (
                "violations",
                "ignored",
                "coverage",
                "unmatched_ignores",
                "unclassified_modules",
                "warnings",
                "assertions",
                "config_path",
                "policy_keys",
            ),
            id="result",
        ),
        pytest.param(
            HecateConfig,
            (
                "packages",
                "policy",
                "source_path",
                "show_ignored",
                "show_coverage",
                "fail_on_unmatched_ignore",
                "assertions",
                "policy_keys",
            ),
            id="config",
        ),
    ],
)
def test_new_fields_follow_the_existing_ones(
    public: type, released: tuple[str, ...]
) -> None:
    """Every argument that a caller could already pass keeps its position."""
    accepted = tuple(inspect.signature(public).parameters)

    assert accepted[: len(released)] == released, (
        f"{public.__name__} must take new fields after the existing ones"
    )


def test_a_positional_result_keeps_its_meaning() -> None:
    """A result built by position reports its path and still passes."""
    result = ArchitectureCheckResult((), (), (), (), (), (), (), "architecture.toml")

    assert result.config_path == "architecture.toml", (
        "the eighth argument must still be the configuration path"
    )
    assert result.ok, "a result without findings must pass"
