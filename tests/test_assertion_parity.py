"""Compare each asserted pair with the import it describes.

An assertion is useful only if the check would reach the same verdict once
somebody wrote the import. Each case writes the import for real and asserts the
pair in the same run, then compares the two reports.
"""

from __future__ import annotations

import itertools
import typing as typ

import pytest

from hecate.assertions import AssertionOutcome, PolicyAssertion
from hecate.checker import ArchitectureCheckResult, check_architecture
from hecate.config import HecateConfig, PackageRoot
from hecate.policy import ArchitecturePolicy, IgnoredImport, ModuleGroup

if typ.TYPE_CHECKING:
    from pathlib import Path

_FILES = {
    "__init__.py": "",
    "domain.py": "class Model: ...\n",
    "service.py": "",
    "legacy.py": "",
    "store.py": "class Store: ...\n",
    "orphan.py": "class Lost: ...\n",
    "barrel.py": (
        "from pkg.domain import Model\n"
        "from pkg.store import Store\n"
        "from pkg.orphan import Lost\n"
        "from pkg.absent import Ghost\n"
    ),
}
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
_SOURCES = ("pkg.domain", "pkg.service", "pkg.legacy", "pkg.orphan")
_TARGETS = {
    "pkg.domain": "import pkg.domain",
    "pkg.legacy": "import pkg.legacy",
    "pkg.store": "import pkg.store",
    "pkg.orphan": "import pkg.orphan",
    "pkg.barrel": "import pkg.barrel",
    "pkg.barrel.Model": "from pkg.barrel import Model",
    "pkg.barrel.Store": "from pkg.barrel import Store",
    "pkg.barrel.Lost": "from pkg.barrel import Lost",
    "pkg.barrel.Ghost": "from pkg.barrel import Ghost",
    "sqlalchemy.orm": "import sqlalchemy.orm",
    "falcon": "import falcon",
}


def _reported_outcome(
    result: ArchitectureCheckResult, source: str
) -> AssertionOutcome | None:
    """Return the weightiest diagnostic for ``source``, or None when silent."""
    reported = (
        (result.violations, AssertionOutcome.FORBIDDEN),
        (result.coverage, AssertionOutcome.UNCHECKED),
        (result.warnings, AssertionOutcome.WARNED),
        (result.ignored, AssertionOutcome.IGNORED),
    )
    for diagnostics, outcome in reported:
        if any(item.importer == source for item in diagnostics):
            return outcome
    return None


@pytest.mark.parametrize("external", [False, True], ids=["internal", "external"])
@pytest.mark.parametrize("strict", [False, True], ids=["lenient", "strict"])
@pytest.mark.parametrize(
    "pair",
    [pair for pair in itertools.product(_SOURCES, _TARGETS) if len(set(pair)) > 1],
)
def test_assertion_agrees_with_the_real_import(
    tmp_path: Path, pair: tuple[str, str], *, strict: bool, external: bool
) -> None:
    """The asserted outcome is the one the written import produces."""
    source, target = pair
    for name, contents in _FILES.items():
        (tmp_path / name).write_text(contents, encoding="utf-8")
    importing = tmp_path / f"{source.removeprefix('pkg.')}.py"
    with importing.open("a", encoding="utf-8") as stream:
        stream.write(f"{_TARGETS[target]}\n")
    assertion = PolicyAssertion("pair", source, target, AssertionOutcome.ALLOWED)
    result = check_architecture(
        HecateConfig(
            packages=(PackageRoot("pkg", tmp_path),),
            policy=ArchitecturePolicy(
                groups=_GROUPS,
                ignores=(IgnoredImport("pkg.legacy", "pkg.store", "Migrating."),),
                include_external_packages=external,
                strict=strict,
            ),
            assertions=(assertion,),
        )
    )
    (record,) = result.assertions
    reported = _reported_outcome(result, source)
    if reported is not None:
        assert record.actual is reported, (
            f"importing {target} from {source} is {reported}, but the assertion "
            f"says {record.actual}"
        )
        return
    # The checker is silent both when it allows an import and when the policy
    # takes no position on an external one. An assertion tells them apart.
    is_unclaimed = target == "falcon" or (target == "sqlalchemy.orm" and not external)
    expected = AssertionOutcome.UNCHECKED if is_unclaimed else AssertionOutcome.ALLOWED
    assert record.actual is expected, (
        f"a silent import of {target} from {source} means {expected}, but the "
        f"assertion says {record.actual}"
    )


def test_unresolved_origin_is_explained(tmp_path: Path) -> None:
    """A re-export of a missing module names that module, not a group gap."""
    for name, contents in _FILES.items():
        (tmp_path / name).write_text(contents, encoding="utf-8")
    assertion = PolicyAssertion(
        "ghost", "pkg.service", "pkg.barrel.Ghost", AssertionOutcome.ALLOWED
    )
    config = HecateConfig(
        packages=(PackageRoot("pkg", tmp_path),),
        policy=ArchitecturePolicy(groups=_GROUPS),
        assertions=(assertion,),
    )
    (record,) = check_architecture(config).assertions
    assert record.actual is AssertionOutcome.UNCHECKED, (
        "importing pkg.barrel.Ghost from pkg.service reaches a missing module, "
        f"but the assertion says {record.actual}"
    )
    assert record.responsible.detail == (
        "'pkg.absent.Ghost' resolves to no scanned module"
    ), "the pair pkg.service and pkg.barrel.Ghost must blame the missing module"
