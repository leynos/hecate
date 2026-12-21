"""Exercise loader availability across generated source orders and scopes."""

import ast

from hypothesis import given
from hypothesis import strategies as st

from hecate.literal_imports import LiteralImport, collect_literal_imports

_LOADERS = (
    ("import importlib", "importlib", "importlib.import_module"),
    ("import importlib as lib", "lib", "lib.import_module"),
    ("from importlib import import_module", "import_module", "import_module"),
    ("from importlib import import_module as load", "load", "load"),
)


@given(
    loader=st.sampled_from(_LOADERS),
    header=st.sampled_from(["", "class Policy:", "def policy():"]),
    order=st.permutations(("bind", "call", "change")),
    change=st.sampled_from([
        "pass",
        "{name} = other",
        "del {name}",
        "({name} := other)",
    ]),
)
def test_only_unique_earlier_import_resolves(
    loader: tuple[str, str, str], header: str, order: list[str], change: str
) -> None:
    """A competing definition anywhere in a scope invalidates the loader."""
    binding, name, callee = loader
    lines = {
        "bind": binding,
        "change": change.format(name=name),
        "call": f'{callee}("pkg.adapter")',
    }
    indent = "    " if header else ""
    source = ([header] if header else []) + [indent + lines[key] for key in order]
    call = order.index("call")
    expected = []
    if change == "pass" and order.index("bind") < call:
        expected.append(
            LiteralImport("pkg.adapter", call + 1 + bool(header), len(indent))
        )
    assert collect_literal_imports(ast.parse("\n".join(source))) == expected, source


@given(
    writes=st.lists(
        st.sampled_from([
            "del first.import_module",
            "del second.import_module",
            "first.import_module = other",
            "second.import_module = other",
        ]),
        max_size=6,
    )
)
def test_alias_mutation_sequence(writes: list[str]) -> None:
    """One mutation through either module alias makes all loaders uncertain."""
    lines = [
        "import importlib as first",
        "import importlib as second",
        "from importlib import import_module as load",
        *writes,
        'first.import_module("pkg.first")',
        'second.import_module("pkg.second")',
        'load("pkg.function")',
    ]
    expected = (
        []
        if writes
        else [
            LiteralImport("pkg.first", 4, 0),
            LiteralImport("pkg.second", 5, 0),
            LiteralImport("pkg.function", 6, 0),
        ]
    )
    assert set(collect_literal_imports(ast.parse("\n".join(lines)))) == set(expected), (
        lines
    )


@given(
    loader=st.sampled_from(_LOADERS),
    nested=st.booleans(),
    order=st.permutations(("bind", "call", "writer")),
    has_writer=st.booleans(),
)
def test_cross_scope_write_invalidates_binding(
    *, loader: tuple[str, str, str], nested: bool, order: list[str], has_writer: bool
) -> None:
    """A nested writer makes even a textually earlier read uncertain."""
    binding, name, callee = loader
    declaration = "nonlocal" if nested else "global"
    lines = {
        "bind": [binding],
        "call": [f'{callee}("pkg.adapter")'],
        "writer": (
            ["def replace():", f"    {declaration} {name}", f"    {name} = other"]
            if has_writer
            else ["pass"]
        ),
    }
    source = [line for key in order for line in lines[key]]
    if nested:
        source = ["def outer():", *("    " + line for line in source)]
    expected = []
    if not has_writer and order.index("bind") < order.index("call"):
        expected.append(
            LiteralImport(
                "pkg.adapter", order.index("call") + 1 + nested, 4 if nested else 0
            )
        )
    assert collect_literal_imports(ast.parse("\n".join(source))) == expected, source
