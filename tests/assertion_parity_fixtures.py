"""Compare an asserted pair with the same import written for real.

The package below is small enough to rewrite for every case. The fixed grid in
:mod:`tests.test_assertion_parity` and the generated policies in
:mod:`tests.test_assertion_properties` both use it.
"""

from __future__ import annotations

import typing as typ

from hecate.assertions import AssertionOutcome, PolicyAssertion
from hecate.checker import ArchitectureCheckResult, check_architecture
from hecate.config import HecateConfig, PackageRoot

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.assertions import AssertionResult
    from hecate.policy import ArchitecturePolicy

FILES = {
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
SOURCES = ("pkg.domain", "pkg.service", "pkg.legacy", "pkg.orphan")
TARGETS = {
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


def write_files(root: Path) -> None:
    """Write the package without the import under test.

    Parameters
    ----------
    root : Path
        The directory that becomes the ``pkg`` package.
    """
    for name, contents in FILES.items():
        (root / name).write_text(contents, encoding="utf-8")


def assert_and_import(
    root: Path, pair: tuple[str, str], policy: ArchitecturePolicy
) -> tuple[AssertionResult, AssertionOutcome]:
    """Assert a pair and import it in one run.

    Parameters
    ----------
    root : Path
        The directory that becomes the ``pkg`` package.
    pair : tuple[str, str]
        A source from ``SOURCES`` and a target from ``TARGETS``.
    policy : ArchitecturePolicy
        The policy that decides both.

    Returns
    -------
    tuple[AssertionResult, AssertionOutcome]
        The assertion's result, and the outcome the written import shows.
    """
    source, target = pair
    write_files(root)
    importing = root / f"{source.removeprefix('pkg.')}.py"
    with importing.open("a", encoding="utf-8") as stream:
        stream.write(f"{TARGETS[target]}\n")
    assertion = PolicyAssertion("pair", source, target, AssertionOutcome.ALLOWED)
    result = check_architecture(
        HecateConfig(
            packages=(PackageRoot("pkg", root),),
            policy=policy,
            assertions=(assertion,),
        )
    )
    (record,) = result.assertions
    reported = _reported_outcome(result, source)
    if reported is None:
        # The checker is silent both when it allows an import and when the
        # policy takes no position on an external one. An assertion tells them
        # apart, so this does too.
        is_claimed = policy.include_external_packages and policy.group_for(target)
        is_scanned = target.startswith("pkg.")
        reported = (
            AssertionOutcome.ALLOWED
            if is_scanned or is_claimed
            else AssertionOutcome.UNCHECKED
        )
    return record, reported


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
