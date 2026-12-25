"""Check which methods an attribute assignment may hide.

Python binds a method's first parameter only when the method is looked up on an
instance, so ``self.start = quiet`` does not always change the enclosing class.
"""

from __future__ import annotations

import textwrap
import typing as typ

import pytest
from call_fixtures import call_outcome

if typ.TYPE_CHECKING:
    from pathlib import Path

_PATCHES = {
    "static-method": ("@staticmethod\ndef patch(worker): {}", "Other.patch(Child)"),
    "unknown-decorator": ("@sys.wrap\ndef patch(worker): {}", "Other().patch(Child)"),
    "wrapped-later": (
        "def patch(worker): {}\npatch = staticmethod(patch)",
        "Other().patch(Child)",
    ),
    "rebound-parameter": (
        "def patch(worker, other):\n    worker = other\n    {}",
        "Other().patch(Child)",
    ),
    "imported-parameter": (
        "def patch(worker):\n    from app.main import Child as worker\n    {}",
        "Other().patch()",
    ),
    "imported-later": (
        "def patch(worker): {}\nfrom app.main import patch",
        "Other().patch(Child)",
    ),
    "called-through-class": ("def patch(worker): {}", "Other.patch(Child)"),
    "called-through-alias": ("def patch(worker): {}", "Alias.patch(Child)"),
    "passed-through-class": ("def patch(worker): {}", "x(Other.patch, Child)"),
}


@pytest.mark.parametrize(
    "store",
    [
        "worker.start = quiet",
        "setattr(worker, 'start', quiet)",
        "object.__setattr__(worker, 'start', quiet)",
        "worker.__setattr__('start', quiet)",
        "worker.__dict__['start'] = quiet",
        "vars(worker)['start'] = quiet",
    ],
    ids=["assignment", "setattr", "dunder", "bound-dunder", "dict", "vars"],
)
@pytest.mark.parametrize(("method", "call"), _PATCHES.values(), ids=_PATCHES)
def test_method_can_patch_another_object(
    tmp_path: Path, method: str, call: str, store: str
) -> None:
    """A method's first parameter is its own instance only if Python binds it."""
    body = textwrap.indent(method.format(store), "    ")
    source = (
        "def quiet(*_): ...\nclass Root:\n    def start(self): target()\n"
        f"class Child(Root): ...\nclass Other:\n{body}\nAlias = Other\n"
        f"def run(x):\n    {call}\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("class Other:\n    def fit(self): self.start = print", "evidenced"),
        (
            (
                "class Other:\n    def fit(self): self.start = print\n"
                "class More(Other):\n    def fit(self): Other.fit(self)"
            ),
            "evidenced",
        ),
        (
            (
                "class Other:\n    @classmethod\n    def fit(cls): cls.start = print\n"
                "Other.fit()"
            ),
            "evidenced",
        ),
        (
            (
                "class Other:\n    @property\n    def fit(self): ...\n"
                "    @fit.setter\n    def fit(self, x): self.start = x"
            ),
            "evidenced",
        ),
        (
            "class Other:\n    def fit(self): setattr(self, 'start', print)",
            "evidenced",
        ),
        ("setattr(sys, 'start', print)", "unknown"),
        ("setattr(sys, 'stop', print)", "evidenced"),
        ("del Root.start", "unknown"),
        ("delattr(Root, 'start')", "unknown"),
        ("sys.x.__delattr__('start')", "unknown"),
        ("sys.x.__delattr__('stop')", "evidenced"),
        ("print(vars(sys)['start'])", "evidenced"),
        ("sys.x['start'] = print", "evidenced"),
    ],
    ids=[
        "instance",
        "explicit-base-call",
        "class-method",
        "setter",
        "setattr-instance",
        "setattr",
        "setattr-other-name",
        "deleted",
        "delattr",
        "bound-delattr",
        "bound-delattr-other-name",
        "read",
        "plain-item",
    ],
)
def test_assigned_attribute_hides_only_what_it_can(
    tmp_path: Path, other: str, expected: str
) -> None:
    """An attribute set on a class's own instances leaves other classes alone."""
    source = (
        "class Root:\n    def start(self): target()\n"
        f"class Child(Root): ...\n{other}\ndef run(x):\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


@pytest.mark.parametrize(
    ("bases", "expected"),
    [("", "unknown"), ("(Other)", "evidenced")],
    ids=["unrelated", "base"],
)
def test_passing_self_is_a_base_call_only_for_a_base(
    tmp_path: Path, bases: str, expected: str
) -> None:
    """``Other.patch(self)`` can assign to an instance of any class."""
    source = (
        "class Root:\n    def start(self): target()\n"
        "class Other:\n    def patch(self): self.start = print\n"
        f"class Relay{bases}:\n    def prepare(self): Other.patch(self)\n"
        "class Child(Root): ...\ndef run(x):\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


_CHAINS = {
    "bound": ("Third().third()", "evidenced"),
    "unbound-base": ("Base.patch(Worker)", "unknown"),
    "unbound-caller": ("Second.second(Worker)", "unknown"),
    "unbound-callers-caller": ("Third.third(Worker)", "unknown"),
}


@pytest.mark.parametrize(("call", "expected"), _CHAINS.values(), ids=_CHAINS)
def test_explicit_base_call_is_as_bound_as_its_caller(
    tmp_path: Path, call: str, expected: str
) -> None:
    """A method passes on whatever object it received, through any callers."""
    source = (
        "class Worker:\n    def start(self): target()\n"
        "class Base:\n    def patch(self):\n        self.start = print\n"
        "class Second(Base):\n    def second(self): Base.patch(self)\n"
        "class Third(Second):\n    def third(self): Second.second(self)\n"
        f"def run(x):\n    {call}\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


def test_explicit_base_calls_can_form_a_cycle(tmp_path: Path) -> None:
    """Two methods that call each other on ``self`` do not hang the search."""
    source = (
        "class Worker:\n    def start(self): target()\n"
        "class Base:\n    def patch(self):\n        self.start = print\n"
        "        Base.again(self)\n    def again(self): Base.patch(self)\n"
        "def run(x):\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


_USES = {
    "instance": ("Other().patch()", "evidenced"),
    "local-instance": ("made = Other()\n    made.patch()", "evidenced"),
    "outside-module": ("sys.patch(Worker)", "evidenced"),
    "scanned-module": ("from app import main\n    main.patch(Worker)", "evidenced"),
    "local-alias": ("alias = Other\n    alias.patch(Worker)", "unknown"),
    "parameter": ("x.patch(Worker)", "unknown"),
    "item": ("[Other][0].patch(Worker)", "unknown"),
    "getattr": ("getattr(Other, 'patch')(Worker)", "unknown"),
    "getattr-instance": ("getattr(Other(), 'patch')()", "evidenced"),
    "lambda": ("(lambda y: y.patch(Worker))(Other)", "unknown"),
}


@pytest.mark.parametrize(("use", "expected"), _USES.values(), ids=_USES)
def test_method_is_bound_only_on_a_known_instance(
    tmp_path: Path, use: str, expected: str
) -> None:
    """An object that Hecate cannot identify may be the class itself."""
    source = (
        "class Worker:\n    def start(self): target()\n"
        "class Other:\n    def patch(self): self.start = print\n"
        f"def patch(worker): ...\ndef run(x):\n    {use}\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == expected, source


_INNER_SCOPES = {
    "default": "alias = Other\ndef unused(y=alias.patch(Worker)): ...",
    "keyword-default": "alias = Other\ndef unused(*, y=alias.patch(Worker)): ...",
    "decorator": "alias = Other\n@alias.patch(Worker)\ndef unused(): ...",
    "class-decorator": "alias = Other\n@alias.patch(Worker)\nclass Unused: ...",
    "nested-closure": "alias = Other\ndef used(): alias.patch(Worker)\nused()",
    "lambda": "(lambda alias: alias.patch(Worker))(Other)",
    "lambda-attribute": "(lambda alias: alias.inner.patch(Worker))(x)",
    "lambda-default": "alias = Other\nlambda y=alias.patch(Worker): y",
    "comprehension": "[alias.patch(Worker) for alias in [Other]]",
    "class-body": "class Unused:\n    alias = Other\n    alias.patch(Worker)",
    "class-body-import": (
        "class Unused:\n    from app.main import Other as alias\n"
        "    alias.patch(Worker)"
    ),
    "class-body-module": (
        "class Unused:\n    import app.main as alias\n    alias.Other.patch(Worker)"
    ),
    "function-import": "from app.main import Other as alias\nalias.patch(Worker)",
    "class-body-default": (
        "class Unused:\n    alias = Other\n    def f(self, y=alias.patch(Worker)): ..."
    ),
}


@pytest.mark.parametrize("use", _INNER_SCOPES.values(), ids=_INNER_SCOPES)
def test_inner_scope_can_shadow_an_outside_name(tmp_path: Path, use: str) -> None:
    """A name keeps the meaning that it has where Python evaluates it."""
    source = (
        "import sys as alias\n"
        "class Worker:\n    def start(self): target()\n"
        "class Other:\n    def patch(self): self.start = print\n"
        f"def run(x):\n{textwrap.indent(use, '    ')}\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    "use",
    ["[alias.patch(Worker) for alias in [Other]]", _INNER_SCOPES["class-body"]],
    ids=["comprehension", "class-body"],
)
def test_module_code_can_shadow_an_import(tmp_path: Path, use: str) -> None:
    """An inner scope at module level can rebind an imported name too."""
    source = (
        "import sys as alias\n"
        "class Worker:\n    def start(self): target()\n"
        "class Other:\n    def patch(self): self.start = print\n"
        f"{use}\ndef run(x):\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source


@pytest.mark.parametrize(
    "use",
    [
        "def unused(y=alias.patch(Worker)): ...",
        "@alias.patch(Worker)\ndef unused(): ...",
        "lambda y: alias.patch(Worker)",
        "[alias.patch(Worker) for y in [Other]]",
        "class Unused:\n    y = Other\n    alias.patch(Worker)",
        "class Unused:\n    from app.main import Other\n    alias.patch(Worker)",
    ],
    ids=[
        "default",
        "decorator",
        "lambda",
        "comprehension",
        "class-body",
        "class-body-import",
    ],
)
def test_inner_scope_leaves_other_names_alone(tmp_path: Path, use: str) -> None:
    """A name that the inner scope does not bind still comes from outside."""
    source = (
        "import sys as alias\n"
        "class Worker:\n    def start(self): target()\n"
        "class Other:\n    def patch(self): self.start = print\n"
        f"def run(x):\n{textwrap.indent(use, '    ')}\n    Worker().start()\n"
    )
    assert call_outcome(tmp_path, source) == "evidenced", source


def test_metaclass_can_patch_its_classes(tmp_path: Path) -> None:
    """A metaclass's first parameter is the class that it creates."""
    source = (
        "class Meta(type):\n    def __init__(cls, *_): cls.start = print\n"
        "class Root(metaclass=Meta):\n    def start(self): target()\n"
        "class Child(Root): ...\ndef run(x):\n    Child().start()\n"
    )
    assert call_outcome(tmp_path, source) == "unknown", source
