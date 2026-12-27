"""Check which special methods a use calls, without searching for a path."""

from __future__ import annotations

import typing as typ

import pytest
from call_fixtures import analyse

from hecate.call_protocols import Protocols, may_drop, special_methods
from hecate.call_resolution import Resolver
from hecate.call_sites import CallSite, Reach, Use

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.call_sites import Certainty

_CLASSES = """
from other import Base

class Both:
    def __init__(self): ...
    def __enter__(self): ...
    def __exit__(self, *_): ...

class Half:
    def __enter__(self): ...

class Opaque(Base): ...

class Coroutines:
    async def __aenter__(self): ...
    async def __aexit__(self, *_): ...

class Plain:
    def __aenter__(self): ...
    def __aexit__(self, *_): ...
"""


def _protocols(root: Path, name: str, use: Use) -> tuple[Protocols, CallSite]:
    """Return the unit under test, and one use of a class to ask about."""
    program = analyse(root, _CLASSES)
    protocols = Protocols(Resolver(program.index, program.origins))
    cls = program.index.classes[f"app.{name}"]
    return protocols, CallSite(cls, use, line=1, is_certain=True)


@pytest.mark.parametrize(
    ("name", "use", "expected"),
    [
        ("Both", Use.ENTER, True),
        ("Both", Use.ENTER_ASYNC, None),
        ("Half", Use.ENTER, None),
        ("Opaque", Use.ENTER, False),
        ("Coroutines", Use.ENTER_ASYNC, True),
        ("Coroutines", Use.ENTER, None),
    ],
)
def test_statement_needs_both_methods(
    tmp_path: Path, name: str, use: Use, expected: Certainty
) -> None:
    """One missing method makes the statement raise, and a hidden base may add it."""
    protocols, site = _protocols(tmp_path, name, use)
    reach = {True: Reach.YES, False: Reach.DOUBTFUL, None: Reach.NO}[expected]
    assert protocols.can_enter(site) is expected, site
    assert protocols.entry(site) is reach, site


@pytest.mark.parametrize(
    ("name", "use", "expected"),
    [
        ("Both", Use.CALL, {"__init__": True}),
        ("Both", Use.ENTER, {"__init__": True, "__enter__": True}),
        ("Both", Use.EXIT, {"__exit__": True}),
        ("Both", Use.ENTER_ASYNC, {"__init__": True}),
        (
            "Both",
            Use.FORWARD,
            {"__init__": True, "__enter__": False, "__exit__": False},
        ),
        ("Coroutines", Use.ENTER_ASYNC, {"__aenter__": True}),
        ("Plain", Use.ENTER_ASYNC, {"__aenter__": True}),
    ],
)
def test_use_runs_only_its_own_methods(
    tmp_path: Path, name: str, use: Use, expected: dict[str, Certainty]
) -> None:
    """Each use names the methods it runs, and whether that is settled."""
    protocols, site = _protocols(tmp_path, name, use)
    found = {
        function.name.rpartition(".")[2]: effect
        for function, effect in protocols.effects(site)
    }
    assert found == expected, site


@pytest.mark.parametrize(
    ("use", "protocol"),
    [
        (Use.CALL, set()),
        (Use.ENTER, {"__enter__", "__exit__"}),
        (Use.ENTER_ASYNC, {"__aenter__", "__aexit__"}),
        (Use.FORWARD, {"__enter__", "__exit__", "__aenter__", "__aexit__"}),
    ],
)
def test_construction_comes_with_the_protocol(use: Use, protocol: set[str]) -> None:
    """Every use constructs the instance, whatever it does next."""
    assert {*special_methods(use)} == {"__new__", "__init__"} | protocol, use


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("return None", False),
        ("return False", False),
        ("raise ValueError", False),
        ("return True", True),
        ("return self", True),
        ("try: ...\n    except ValueError: ...", True),
    ],
)
def test_only_some_bodies_can_drop_an_exception(
    tmp_path: Path, body: str, *, expected: bool
) -> None:
    """A method drops one by its result, and a generator by catching it."""
    program = analyse(tmp_path, f"def leave(self):\n    {body}\n")
    assert may_drop(program.index.functions["app.leave"]) is expected, body
