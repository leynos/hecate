"""Property tests for policy assertions over generated policies.

The tables in :mod:`tests.test_assertion_parity` and the CLI tests pin single
rules under one policy. These properties vary the groups, grants, exceptions,
and settings, where a change to the precedence would show first.
"""

from __future__ import annotations

import dataclasses as dc
import functools
import tempfile
from pathlib import Path

from assertion_parity_fixtures import (
    SOURCES,
    TARGETS,
    assert_and_import,
    write_files,
)
from discovery_fixtures import discover_package_roots
from hypothesis import example, given
from hypothesis import strategies as st

from hecate.assertions import AssertionOutcome, PolicyAssertion, evaluate_assertions
from hecate.config import PackageRoot
from hecate.decisions import decide_edge
from hecate.expansion import expand_from
from hecate.namespaces import analyse_namespaces
from hecate.origins import OriginIndex, build_origin_index
from hecate.policy import ArchitecturePolicy, EdgeState, IgnoredImport, ModuleGroup

_NAMES = ("first", "second", "third")
_PREFIXES = (
    "pkg",
    "pkg.domain",
    "pkg.service",
    "pkg.legacy",
    "pkg.store",
    "pkg.barrel",
    "sqlalchemy",
    "falcon",
)
#: Every origin that some target reaches, so that a generated exception matches.
_ORIGINS = (
    "pkg.domain",
    "pkg.domain.Model",
    "pkg.legacy",
    "pkg.store",
    "pkg.store.Store",
    "pkg.orphan",
    "pkg.orphan.Lost",
    "pkg.absent.Ghost",
    "pkg.barrel",
    "sqlalchemy.orm",
    "falcon",
)
#: From the outcome that must win to the one that adds nothing to a finding.
_SEVERITY = (
    AssertionOutcome.FORBIDDEN,
    AssertionOutcome.UNCHECKED,
    AssertionOutcome.WARNED,
    AssertionOutcome.IGNORED,
)
_STATE_OUTCOMES = {
    None: AssertionOutcome.UNCHECKED,
    EdgeState.PERMITTED: AssertionOutcome.ALLOWED,
    EdgeState.WARNED: AssertionOutcome.WARNED,
    EdgeState.FORBIDDEN: AssertionOutcome.FORBIDDEN,
    EdgeState.EXEMPTED: AssertionOutcome.IGNORED,
    EdgeState.UNCLASSIFIED: AssertionOutcome.UNCHECKED,
    EdgeState.UNRESOLVED: AssertionOutcome.UNCHECKED,
}


@st.composite
def _groups(draw: st.DrawFn) -> tuple[ModuleGroup, ...]:
    """Draw groups whose prefixes may overlap, but whose grants never do."""
    return tuple(
        ModuleGroup(
            name,
            tuple(draw(st.lists(st.sampled_from(_PREFIXES), min_size=1, unique=True))),
            tuple(other for other, grant in grants.items() if grant == "allowed"),
            warn=tuple(other for other, grant in grants.items() if grant == "warn"),
        )
        for name in _NAMES
        for grants in [
            draw(
                st.fixed_dictionaries({
                    other: st.sampled_from(("allowed", "warn", "none"))
                    for other in _NAMES
                })
            )
        ]
    )


_POLICIES = st.builds(
    ArchitecturePolicy,
    groups=_groups(),
    ignores=st.lists(
        st.builds(
            IgnoredImport,
            st.sampled_from(SOURCES),
            st.sampled_from(_ORIGINS),
            st.just("Generated."),
        ),
        max_size=6,
        unique=True,
    ).map(tuple),
    include_external_packages=st.booleans(),
    strict=st.booleans(),
)
_PAIRS = st.tuples(st.sampled_from(SOURCES), st.sampled_from(tuple(TARGETS))).filter(
    lambda pair: pair[0] != pair[1]
)


@functools.cache
def _origin_index() -> OriginIndex:
    """Index the package once, because no property here changes its source."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        write_files(root)
        packages = (PackageRoot("pkg", root),)
        namespaces = analyse_namespaces(discover_package_roots(packages))
        return build_origin_index(packages, namespaces)


@given(policy=_POLICIES, pair=_PAIRS)
def test_generated_policy_decides_both_alike(
    policy: ArchitecturePolicy, pair: tuple[str, str]
) -> None:
    """No policy separates an assertion from the import it describes."""
    with tempfile.TemporaryDirectory() as directory:
        record, reported = assert_and_import(Path(directory), pair, policy)
    assert record.actual is reported, (
        f"{pair} is reported as {reported}, but asserted as {record.actual}"
    )


@given(
    policy=_POLICIES,
    source=st.sampled_from(SOURCES),
    origin=st.sampled_from(_ORIGINS),
)
@example(
    # An exception names prefixes, so one for a module covers its symbols.
    policy=ArchitecturePolicy(
        groups=(ModuleGroup("first", ("pkg",), ()),),
        ignores=(IgnoredImport("pkg.service", "pkg.store", "Generated."),),
    ),
    source="pkg.service",
    origin="pkg.store.Store",
)
def test_exception_covers_only_what_the_policy_refuses(
    policy: ArchitecturePolicy, source: str, origin: str
) -> None:
    """An exception never replaces a grant or widens the policy's scope."""
    origins = _origin_index()
    bare = dc.replace(policy, ignores=())
    without = decide_edge(source, origin, policy=bare, origins=origins).state
    actual = decide_edge(source, origin, policy=policy, origins=origins).state
    is_excused = any(
        f"{source}.".startswith(f"{item.importer}.")
        and f"{origin}.".startswith(f"{item.imported}.")
        for item in policy.ignores
    )
    is_refused = without not in {None, EdgeState.PERMITTED}
    expected = EdgeState.EXEMPTED if is_excused and is_refused else without
    assert actual is expected, (
        f"{source} -> {origin} is {without} without exceptions, so with "
        f"{policy.ignores} it must be {expected}, not {actual}"
    )


@given(
    policy=_POLICIES,
    source=st.sampled_from(SOURCES),
    symbol=st.sampled_from(("Model", "Store", "Lost", "Ghost")),
    expect=st.sampled_from((*_SEVERITY, AssertionOutcome.ALLOWED)),
)
def test_reported_origin_hides_no_other(
    policy: ArchitecturePolicy, source: str, symbol: str, expect: AssertionOutcome
) -> None:
    """The weightiest unexpected origin wins, and a permitted one comes last."""
    origins = _origin_index()
    outcomes = {
        _STATE_OUTCOMES[decide_edge(source, item, policy=policy, origins=origins).state]
        for item in expand_from("pkg.barrel", (symbol,), origins=origins)
    }
    assertion = PolicyAssertion("pair", source, f"pkg.barrel.{symbol}", expect)
    (result,) = evaluate_assertions((assertion,), policy=policy, origins=origins)
    unexpected = [item for item in _SEVERITY if item in outcomes - {expect}]
    fallback = expect if expect in outcomes else AssertionOutcome.ALLOWED
    winner = unexpected[0] if unexpected else fallback
    assert result.actual is winner, (
        f"{source} reaches {outcomes} and expects {expect}, so the report must "
        f"say {winner}, not {result.actual}"
    )
