"""Compare each asserted pair with the import it describes.

An assertion is useful only if the check would reach the same verdict once
somebody wrote the import. Each case writes the import for real and asserts the
pair in the same run, then compares the two reports.
"""

from __future__ import annotations

import itertools
import typing as typ

import pytest
from assertion_parity_fixtures import (
    SOURCES,
    TARGETS,
    assert_and_import,
)

from hecate.assertions import AssertionOutcome
from hecate.policy import ArchitecturePolicy, IgnoredImport, ModuleGroup

if typ.TYPE_CHECKING:
    from pathlib import Path

_GROUPS = (
    ModuleGroup("domain", ("pkg.domain",), ("domain",)),
    ModuleGroup(
        "service",
        ("pkg.service", "pkg.barrel"),
        ("service", "domain"),
        warn=("legacy",),
    ),
    ModuleGroup("legacy", ("pkg.legacy",), ()),
    ModuleGroup("store", ("pkg.store", "sqlalchemy"), ("store",)),
)


@pytest.mark.parametrize("external", [False, True], ids=["internal", "external"])
@pytest.mark.parametrize("strict", [False, True], ids=["lenient", "strict"])
@pytest.mark.parametrize(
    "pair",
    [pair for pair in itertools.product(SOURCES, TARGETS) if len(set(pair)) > 1],
)
def test_assertion_agrees_with_the_real_import(
    tmp_path: Path, pair: tuple[str, str], *, strict: bool, external: bool
) -> None:
    """The asserted outcome is the one the written import produces."""
    policy = ArchitecturePolicy(
        groups=_GROUPS,
        ignores=(IgnoredImport("pkg.legacy", "pkg.store", "Migrating."),),
        include_external_packages=external,
        strict=strict,
    )
    record, reported = assert_and_import(tmp_path, pair, policy)
    source, target = pair
    assert record.actual is reported, (
        f"importing {target} from {source} is {reported}, but the assertion "
        f"says {record.actual}"
    )


def test_unresolved_origin_is_explained(tmp_path: Path) -> None:
    """A re-export of a missing module names that module, not a group gap."""
    pair = ("pkg.service", "pkg.barrel.Ghost")
    record, _ = assert_and_import(tmp_path, pair, ArchitecturePolicy(groups=_GROUPS))
    assert record.actual is AssertionOutcome.UNCHECKED, (
        "importing pkg.barrel.Ghost from pkg.service reaches a missing module, "
        f"but the assertion says {record.actual}"
    )
    assert record.responsible.detail == (
        "'pkg.absent.Ghost' resolves to no scanned module"
    ), "the pair pkg.service and pkg.barrel.Ghost must blame the missing module"
