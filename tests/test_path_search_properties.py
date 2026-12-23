"""Property tests for the path search over generated call graphs.

The example tests pin one outcome each. These properties compare the search with
an independent breadth-first distance over the same edges, for graphs with
cycles, and for every depth limit that could matter.
"""

from __future__ import annotations

import collections
import tempfile
import typing as typ
from pathlib import Path

from discovery_fixtures import discover_package_roots
from hypothesis import example, given
from hypothesis import strategies as st

from hecate.call_graph import CallGraph
from hecate.call_index import CallIndex, FunctionInfo, build_call_index
from hecate.call_resolution import Resolver
from hecate.config import PackageRoot
from hecate.namespaces import analyse_namespaces
from hecate.obligations import Action
from hecate.origins import build_origin_index
from hecate.path_search import Goal, search_paths

if typ.TYPE_CHECKING:
    import collections.abc as cabc

type _Edge = tuple[int, int, str]

_SIZE = 5
#: How one function can refer to another. A method of an unidentified object may
#: be the function of that name, so only the possible search may follow it.
_CALLS = {
    "direct": "    f{}(x)",
    "branch": "    if x.ready:\n        f{}(x)",
    "doubtful": "    x.f{}(x)",
}
_NODES = st.integers(0, _SIZE - 1)
_EDGES = st.lists(
    st.tuples(_NODES, _NODES, st.sampled_from(sorted(_CALLS))), max_size=12
)


def _write(edges: list[_Edge]) -> str:
    """Return a module with one function for each node."""
    lines: list[str] = []
    for node in range(_SIZE):
        # Every function can return, so no call hides the ones after it.
        lines += [f"def f{node}(x):", "    if x.done: return"]
        lines += [
            _CALLS[kind].format(end) for start, end, kind in edges if start == node
        ]
    return "\n".join(lines) + "\n"


def _build(source: str) -> tuple[CallGraph, CallIndex]:
    """Index one module and return its call graph without a mode."""
    with tempfile.TemporaryDirectory() as directory:
        package = Path(directory) / "app"
        package.mkdir()
        (package / "__init__.py").write_text(source, encoding="utf-8")
        roots = (PackageRoot("app", package),)
        discoveries = discover_package_roots(roots)
        origins = build_origin_index(roots, analyse_namespaces(discoveries))
        index = build_call_index(discoveries)
    return CallGraph(Resolver(index, origins), None), index


def _distance(edges: cabc.Iterable[_Edge], start: int, end: int) -> int | None:
    """Return the least number of calls that lead from one node to another."""
    following = collections.defaultdict(set)
    for source, target, _ in edges:
        following[source].add(target)
    reached, length = following[start], 1
    seen = set(reached)
    while reached:
        if end in reached:
            return length
        reached = {item for node in reached for item in following[node]} - seen
        seen |= reached
        length += 1
    return None


@given(edges=_EDGES, ends=st.tuples(_NODES, _NODES), max_depth=st.integers(1, 6))
@example(edges=[(0, 0, "direct"), (0, 1, "doubtful")], ends=(0, 1), max_depth=1)
@example(edges=[(0, 1, "direct"), (1, 0, "direct")], ends=(0, 0), max_depth=2)
def test_search_finds_a_shortest_path_within_the_limit(
    edges: list[_Edge], ends: tuple[int, int], max_depth: int
) -> None:
    """Both searches agree with the distance over the edges they may follow."""
    graph, index = _build(_write(edges))
    root, target = (index.functions[f"app.f{node}"] for node in ends)
    settled = [edge for edge in edges if edge[2] != "doubtful"]
    goal = Goal(target, Action.CALL, max_depth)
    found = {
        is_settled: search_paths(graph, root, goal, settled=is_settled).path
        for is_settled in (True, False)
    }
    for is_settled, allowed in ((True, settled), (False, edges)):
        distance = _distance(allowed, *ends)
        expected = distance if distance and distance <= max_depth else 0
        assert len(found[is_settled]) == expected, (
            f"settled={is_settled}: expected {expected} steps in {edges}"
        )
    assert found[False] or not found[True], "evidence must also be possible"
    assert all(hop.is_certain for hop in found[True]), "evidence must be certain"


@given(edges=_EDGES, ends=st.tuples(_NODES, _NODES))
def test_path_is_a_chain_from_the_root_to_the_target(
    edges: list[_Edge], ends: tuple[int, int]
) -> None:
    """Each step starts in the function that the step before it runs."""
    graph, index = _build(_write(edges))
    root, target = (index.functions[f"app.f{node}"] for node in ends)
    path = search_paths(
        graph, root, Goal(target, Action.CALL, _SIZE + 1), settled=False
    ).path
    if path:
        callees: list[FunctionInfo | object] = [hop.site.callee for hop in path]
        assert [hop.caller for hop in path] == [root, *callees[:-1]], path
        assert callees[-1] is target, path
