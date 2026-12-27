"""Tests for the names that a function may lose again."""

from __future__ import annotations

import ast
import textwrap
import typing as typ

import pytest
from call_fixtures import call_outcome

from hecate.erased_names import erased_names

if typ.TYPE_CHECKING:
    from pathlib import Path

_FUNCTIONS = {
    "deleted": ("del value", {"value"}),
    "handler": ("try: ...\nexcept OSError as value: ...", {"value"}),
    "in-branch": ("if x:\n    del value", {"value"}),
    "attribute": ("del value.part", set()),
    "nested-local": ("def inner():\n    value = 1\n    del value", set()),
    "nested-deletion-alone": ("def inner():\n    del value", set()),
    "nested-parameter": ("def inner(value):\n    del value", set()),
    "nested-handler": (
        "def inner():\n    try: ...\n    except OSError as value: ...",
        set(),
    ),
    "nested-global": ("def inner():\n    global value\n    del value", set()),
    "nested-nonlocal": ("def inner():\n    nonlocal value\n    del value", {"value"}),
    "nonlocal-handler": (
        (
            "def inner():\n"
            "    nonlocal value\n"
            "    try: ...\n"
            "    except OSError as value: ..."
        ),
        {"value"},
    ),
    "through-function": (
        "def inner():\n    def deep():\n        nonlocal value\n        del value",
        {"value"},
    ),
    "stopped-by-parameter": (
        "def inner(value):\n    def deep():\n        nonlocal value\n        del value",
        set(),
    ),
    "stopped-by-import": (
        (
            "def inner():\n"
            "    import value\n"
            "    def deep():\n        nonlocal value\n        del value"
        ),
        set(),
    ),
    "stopped-by-annotation": (
        (
            "def inner():\n"
            "    value: object\n"
            "    def deep():\n        nonlocal value\n        del value"
        ),
        set(),
    ),
    "class-annotation": (
        (
            "class Inner:\n"
            "    value: object\n"
            "    def deep(self):\n        nonlocal value\n        del value"
        ),
        {"value"},
    ),
    "class-local": ("class Inner:\n    value = 1\n    del value", set()),
    "class-nonlocal": ("class Inner:\n    nonlocal value\n    del value", {"value"}),
    "through-class": (
        (
            "class Inner:\n"
            "    value = 1\n"
            "    def deep(self):\n        nonlocal value\n        del value"
        ),
        {"value"},
    ),
}


@pytest.mark.parametrize("case", _FUNCTIONS.values(), ids=_FUNCTIONS)
def test_only_the_scope_that_owns_a_name_loses_it(case: tuple[str, set[str]]) -> None:
    """A nested scope erases an outer name only if it says so."""
    body, expected = case
    source = f"def run(value):\n{textwrap.indent(body, '    ')}\n"
    compile(source, "example", "exec")
    (function,) = ast.parse(source).body
    assert isinstance(function, ast.FunctionDef), "the example is one function"
    assert erased_names(function) == expected, body


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("def unused():\n        del value", "missing"),
        ("def unused():\n        nonlocal value\n        del value", "evidenced"),
        ("del value", "evidenced"),
    ],
)
def test_handler_runs_only_if_the_name_can_be_gone(
    tmp_path: Path, body: str, expected: str
) -> None:
    """Reading a parameter cannot raise because of an unrelated deletion."""
    source = (
        f"def run(value):\n    {body}\n"
        "    try:\n        value\n    except NameError:\n        target()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source
