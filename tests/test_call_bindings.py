"""Check that a name bound only inside a branch is not taken for granted.

Each case binds what ``run`` calls in a different place. A name whose binding
may not have run gives ``unknown``, as a local name does.
"""

from __future__ import annotations

import textwrap
import typing as typ

import pytest
from call_fixtures import body_outcome, call_outcome

from hecate.obligations import Action

if typ.TYPE_CHECKING:
    from pathlib import Path

_BINDINGS = {
    "alias": "start = target",
    "function": "def start(): target()",
    "class": "class start:\n    def __init__(self): target()",
    "import": "from app.main import target as start",
}
_PLACES = {
    "plain": ("{}", "evidenced"),
    "with": ("with functools.cache(None):\n{}", "evidenced"),
    "false": ("if False:\n{}", "unknown"),
    "undecided": ("if sys.argv:\n{}", "unknown"),
    "typing": ("if typing.TYPE_CHECKING:\n{}", "unknown"),
    "else": ("if sys.argv:\n    pass\nelse:\n{}", "unknown"),
    "loop": ("for _ in sys.argv:\n{}", "unknown"),
    "handler": ("try:\n    pass\nexcept ValueError:\n{}", "unknown"),
}


@pytest.mark.parametrize("place", _PLACES)
@pytest.mark.parametrize("binding", _BINDINGS)
def test_module_binding_depends_on_its_branch(
    tmp_path: Path, binding: str, place: str
) -> None:
    """A call through a module name relies on the statement that binds it."""
    template, expected = _PLACES[place]
    text = _BINDINGS[binding]
    text = text if place == "plain" else textwrap.indent(text, "    ")
    source = f"{template.format(text)}\ndef run(x):\n    start()\n"
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    "use", ["Service().start()", "Service()", "with Service(): ..."]
)
@pytest.mark.parametrize("test", ["False", "sys.argv"])
def test_method_depends_on_its_branch(tmp_path: Path, test: str, use: str) -> None:
    """A method defined inside a branch of the class body may be absent."""
    name = {"Service().start()": "start", "Service()": "__init__"}.get(use, "__enter__")
    source = (
        f"class Service:\n    if {test}:\n        def {name}(self): target()\n"
        f"    def __exit__(self, *args): ...\ndef run(x):\n    {use}\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


def test_configured_name_may_be_defined_in_a_branch(tmp_path: Path) -> None:
    """A target that one platform defines still identifies one function."""
    source = "if sys.argv:\n    def target(): ...\ndef run(x):\n    target()\n"
    assert call_outcome(tmp_path, source) == "unknown", source


def test_unrelated_optional_import_is_no_obstacle(tmp_path: Path) -> None:
    """An optional library cannot lead back to the target."""
    source = "try:\n    import orjson\nexcept ImportError:\n    pass\n"
    source += "def run(x):\n    orjson.dumps(x)\n"
    assert call_outcome(tmp_path, source) == "missing", source


@pytest.mark.parametrize(
    "rebinding",
    [
        "start = other = quiet",
        "start, other = quiet, quiet",
        "[start, *others] = [quiet, quiet]",
        "for start in [quiet]: ...",
        "with functools.cache(None) as start: ...",
        "del start",
    ],
)
def test_any_statement_can_replace_a_definition(tmp_path: Path, rebinding: str) -> None:
    """A second binding of any form leaves the first in doubt."""
    source = (
        "def quiet(): ...\ndef start(): target()\n"
        f"{rebinding}\ndef run(x):\n    start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    "statement",
    ["start: object", "[start for start in sys.argv]"],
    ids=["annotation", "comprehension"],
)
def test_statement_that_binds_nothing_changes_nothing(
    tmp_path: Path, statement: str
) -> None:
    """A bare annotation and a comprehension leave the module name alone."""
    source = f"def start(): target()\n{statement}\ndef run(x):\n    start()\n"
    assert call_outcome(tmp_path, source) == "evidenced", source


def test_class_attribute_can_replace_a_method(tmp_path: Path) -> None:
    """An assignment in the class body leaves the method in doubt."""
    source = (
        "def quiet(self): ...\nclass Service:\n"
        "    def start(self): target()\n    start = quiet\n"
        "def run(x):\n    Service().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize("declaration", ["global", "nonlocal"])
def test_global_name_skips_the_enclosing_function(
    tmp_path: Path, declaration: str
) -> None:
    """``global`` refers to the module, whatever an outer function binds."""
    # Either declaration also means that the function may bind the name again,
    # so neither lookup is evidence. The outer binding alone would look like it.
    source = (
        "def start(): ...\ndef run(x):\n    start = target\n    def helper():\n"
        f"        {declaration} start\n        start()\n    helper()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


def test_default_lambda_keeps_its_parameters(tmp_path: Path) -> None:
    """A parameter of a lambda in a default is not one of the function's."""
    source = "def run(x, key=lambda target: None):\n    target()\n"
    assert call_outcome(tmp_path, source) == "evidenced", source


@pytest.mark.parametrize("parameters", ["*args", "*, args", "**args"])
def test_only_a_positional_parameter_is_the_receiver(
    tmp_path: Path, parameters: str
) -> None:
    """``*args`` holds a tuple, not the instance."""
    source = (
        "class Service:\n    def work(self): target()\n"
        f"    def start({parameters}): args.work()\n"
        "def run(x):\n    Service().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("target", "missing"),
        ("sys.modules['app.main'].target", "missing"),
        ("print(target)", "unknown"),
        ("kept = [target]", "unknown"),
        ("Service().prop", "unknown"),
        ("Service().plain", "missing"),
    ],
)
def test_discarded_reference_calls_nothing(
    tmp_path: Path, statement: str, expected: str
) -> None:
    """A name on its own line cannot lead to a later call."""
    source = (
        "class Service:\n    @property\n    def prop(self): target()\n"
        f"    def plain(self): target()\ndef run(x):\n    {statement}\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("method", "use"),
    [
        ("__call__", "Service()()"),
        ("__init__", "Service()"),
        ("start", "Service().start()"),
        ("__enter__", "with Service(): ..."),
    ],
)
def test_conditional_method_is_never_evidence(
    tmp_path: Path, method: str, use: str
) -> None:
    """Every way to reach a method shares the doubt about its definition."""
    source = (
        f"class Service:\n    if False:\n        def {method}(self): target()\n"
        "    def __exit__(self, *_): ...\n"
        f"def run(x):\n    {use}\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


def test_conditional_entry_is_not_a_settled_entry(tmp_path: Path) -> None:
    """An ``enter`` obligation needs the protocol to be defined for certain."""
    source = (
        "class target:\n    if sys.argv:\n        def __enter__(self): ...\n"
        "    def __exit__(self, *_): ...\n"
        "def run(x):\n    with target(): ...\n"
    )
    assert call_outcome(tmp_path, source, Action.ENTER) == "unknown", source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # Python raises ``UnboundLocalError``, whatever the module holds.
        ("target: object\ntarget()", "unknown"),
        ("if x:\n    target: object\ntarget()", "unknown"),
        ("target: object\ndef go():\n    target()\ngo()", "unknown"),
        ("start: object = target\nstart()", "evidenced"),
        ("def go():\n    target: object\ntarget()", "evidenced"),
    ],
)
def test_annotation_makes_a_name_local(
    tmp_path: Path, body: str, expected: str
) -> None:
    """An annotation alone gives a name no value, but hides the outer one."""
    assert body_outcome(tmp_path, body) == expected, body


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        ("lambda held: held or target()", "unknown"),
        ("lambda *held: held or target()", "unknown"),
        ("lambda: (held := x) or held or target()", "unknown"),
        ("lambda other: held or target()", "missing"),
        ("lambda other=(held or target()): other", "missing"),
        ("lambda held=(held or target()): held", "missing"),
    ],
)
def test_lambda_reads_its_own_names(
    tmp_path: Path, function: str, expected: str
) -> None:
    """A name that the lambda binds is not the function's generator."""
    source = (
        "def values(): yield 1\n"
        f"def run(x):\n    held = values()\n    list(map({function}, [x]))\n"
    )
    assert call_outcome(tmp_path, source) == expected, function


def test_lambda_calls_its_parameter(tmp_path: Path) -> None:
    """The parameter hides the definition with the same name."""
    source = "def run(x):\n    return (lambda target: target())(x)\n"
    assert call_outcome(tmp_path, source) == "unknown", source
