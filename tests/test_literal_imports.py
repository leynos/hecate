"""Check statically knowable importlib edges and ambiguous lexical scopes."""

import ast
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from hecate.config import ConfigError, ConfigOverrides, load_config
from hecate.imports import DirectImport, collect_import_statements
from hecate.literal_imports import LiteralImport, collect_literal_imports


@pytest.mark.parametrize(
    ("source", "targets"),
    [
        ('import importlib\nimportlib.import_module("pkg.adapter")', ("pkg.adapter",)),
        (
            'import importlib as loader\nloader.import_module("pkg.adapter")',
            ("pkg.adapter",),
        ),
        (
            'from importlib import import_module as load\nload("pkg.adapter")',
            ("pkg.adapter",),
        ),
        (
            (
                "import importlib\n"
                "def later():\n"
                '    importlib.import_module("pkg.adapter")'
            ),
            ("pkg.adapter",),
        ),
        (
            (
                "import importlib\n"
                "importlib = object()\n"
                'importlib.import_module("pkg.adapter")'
            ),
            (),
        ),
        (
            (
                "import importlib\n"
                "def later():\n"
                '    importlib.import_module("pkg.adapter")\n'
                "    importlib = object()"
            ),
            (),
        ),
        (
            (
                "import importlib\n"
                "class X:\n"
                "    importlib = object()\n"
                "    def later(self):\n"
                '        importlib.import_module("pkg.adapter")'
            ),
            ("pkg.adapter",),
        ),
        (
            (
                "import importlib\n"
                '[(lambda importlib: importlib.import_module("pkg.adapter"))(1)]'
            ),
            (),
        ),
        ("import importlib\nimportlib.import_module(name)", ()),
        (
            (
                "import importlib; "
                'importlib.import_module(name="pkg.adapter"); import pkg.last'
            ),
            ("pkg.adapter", "pkg.last"),
        ),
        ('import importlib\nimportlib.import_module("pkg.adapter", name="other")', ()),
        ('import importlib\nimportlib.import_module("pkg.adapter", **kwargs)', ()),
        (
            (
                "if condition:\n"
                '    import importlib\nimportlib.import_module("pkg.adapter")'
            ),
            (),
        ),
        (
            (
                "import importlib\n"
                'importlib.import_module = fake\nimportlib.import_module("pkg.adapter")'
            ),
            (),
        ),
        (
            (
                "import importlib\n"
                '[importlib.import_module("pkg.adapter") for importlib in loaders]'
            ),
            (),
        ),
        (
            (
                "def f():\n"
                "    from importlib import import_module\n"
                '    return import_module("pkg.adapter")'
            ),
            ("pkg.adapter",),
        ),
        (
            (
                "import importlib\n"
                'async def f(importlib):\n    importlib.import_module("pkg.adapter")'
            ),
            (),
        ),
        ('import importlib\nimportlib.import_module(".relative")', ()),
        (
            (
                "import importlib\n"
                "from unknown import *\n"
                'importlib.import_module("pkg.adapter")'
            ),
            (),
        ),
        (
            (
                "import importlib\n"
                "match value:\n"
                '    case {"x": importlib}:\n'
                '        importlib.import_module("pkg.adapter")'
            ),
            (),
        ),
    ],
)
def test_literal_binding_evidence(
    tmp_path: Path, source: str, targets: tuple[str, ...]
) -> None:
    """Only unambiguous absolute literals become dependency edges."""
    source_path = tmp_path / "literal_fixture.py"
    source_path.write_text(source, encoding="utf-8")
    calls = collect_import_statements(
        source_path, module="pkg.policy", check_literal_imports=True
    )
    assert (
        tuple(
            item.module
            for item in calls
            if isinstance(item, DirectImport) and item.module.startswith("pkg.")
        )
        == targets
    ), source


def test_invalid_literal_switch_rejected_with_cli_override(tmp_path: Path) -> None:
    """An override cannot conceal a malformed TOML switch."""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    config = tmp_path / "architecture.toml"
    config.write_text(
        '[tool.hecate]\nroot_packages = ["pkg"]\ncheck_literal_imports = "yes"\n'
        "[[tool.hecate.groups]]\n"
        'name = "policy"\nprefixes = ["pkg"]\nallowed = ["policy"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="check_literal_imports"):
        load_config(config, ConfigOverrides(check_literal_imports=True))


@given(
    suffix=st.text(alphabet="abcdef0123456789_", min_size=1, max_size=12),
    parts=st.lists(
        st.sampled_from(["adapter", "data", "io", "_local"]), min_size=1, max_size=4
    ),
)
def test_loader_alias_is_local_to_its_scope(suffix: str, parts: list[str]) -> None:
    """An argument shadows the loader only inside the function declaring it."""
    alias = f"load_{suffix}"
    target = ".".join(parts)
    tree = ast.parse(
        f"from importlib import import_module as {alias}\n"
        f"def shadowed({alias}):\n"
        f"    return {alias}({target!r})\n"
        "def visible():\n"
        f"    return {alias}({target!r})\n"
    )
    assert collect_literal_imports(tree) == [LiteralImport(target, 5, 11)], (
        "Only the call inside visible resolves to the loader."
    )


@pytest.mark.parametrize(
    "mutation",
    ["other.import_module = fake", "del other.import_module"],
)
def test_mutation_affects_all_importlib_aliases(mutation: str) -> None:
    """An attribute write changes the shared module even through another alias."""
    tree = ast.parse(
        "import importlib as loader\n"
        "import importlib as other\n"
        f"{mutation}\n"
        "from importlib import import_module as load\n"
        'loader.import_module("pkg.adapter")\n'
        'load("pkg.adapter")\n'
    )
    assert not collect_literal_imports(tree), "Neither loader is reliable."


def test_function_annotations_are_outside_the_scan() -> None:
    """Deferred annotation scopes remain separate from defaults and bodies."""
    tree = ast.parse(
        "import importlib as lib\n"
        'def f(arg: lib.import_module("pkg.arg") = lib.import_module("pkg.default"))'
        ' -> lib.import_module("pkg.result"):\n'
        '    return lib.import_module("pkg.body")\n'
    )
    assert {edge.target for edge in collect_literal_imports(tree)} == {
        "pkg.default",
        "pkg.body",
    }, "Scan only the default and body."


def test_generic_class_parameter_shadows_loader() -> None:
    """Class parameters reach bases and methods, while attributes stay local."""
    tree = ast.parse(
        "from importlib import import_module as load\n"
        '@load("pkg.decorator")\n'
        'class Box[load](load("pkg.base")):\n'
        "    def run(self):\n"
        '        return load("pkg.method")\n'
        'class Other[T](load("pkg.other_base")):\n'
        "    load = unrelated\n"
        "    def run(self):\n"
        '        return load("pkg.other_method")\n'
    )
    assert {edge.target for edge in collect_literal_imports(tree)} == {
        "pkg.decorator",
        "pkg.other_base",
        "pkg.other_method",
    }, "Only the type parameter shadows the loader in bases and methods."


def test_alias_parameter_stays_in_type_alias() -> None:
    """A deferred type alias cannot hide an enclosing loader."""
    tree = ast.parse(
        "from importlib import import_module as load\n"
        "type Alias[load] = list[load]\n"
        'load("pkg.real")\n'
    )
    assert collect_literal_imports(tree) == [LiteralImport("pkg.real", 3, 0)], (
        "The type parameter is local to the alias."
    )


@pytest.mark.parametrize(
    "source",
    [
        'importlib.import_module("pkg.adapter"); import importlib',
        'def f():\n    importlib.import_module("pkg.adapter")\nimport importlib',
        'import importlib as m\nm("pkg.adapter")',
        (
            "from importlib import import_module as load\n"
            'load.import_module("pkg.adapter")'
        ),
        (
            "import importlib\n"
            "def replace():\n"
            "    global importlib\n"
            "    importlib = other\n"
            'importlib.import_module("pkg.adapter")'
        ),
        (
            "def outer():\n"
            "    from importlib import import_module as load\n"
            "    def replace():\n"
            "        nonlocal load\n"
            "        load = other\n"
            '    load("pkg.adapter")'
        ),
        (
            "from importlib import import_module as load\n"
            "(load := other)\n"
            'load("pkg.adapter")'
        ),
        (
            "from importlib import import_module as load\n"
            "[(load := item) for item in items]\n"
            'load("pkg.adapter")'
        ),
        (
            "from importlib import import_module as load\n"
            "def handle():\n"
            "    try:\n"
            "        work()\n"
            "    except Error as load:\n"
            '        load("pkg.adapter")'
        ),
    ],
)
def test_unproven_loader_is_ignored(source: str) -> None:
    """Require a matching earlier import even when a function might run later."""
    assert not collect_literal_imports(ast.parse(source)), source


def test_star_import_preserves_independent_local_loader() -> None:
    """A wildcard can replace a module loader but cannot reach a local import."""
    tree = ast.parse(
        "import importlib\n"
        "from plugins import *\n"
        "def uncertain():\n"
        '    return importlib.import_module("pkg.uncertain")\n'
        "def local():\n"
        "    from importlib import import_module as load\n"
        '    return load("pkg.local")\n'
    )
    assert collect_literal_imports(tree) == [LiteralImport("pkg.local", 7, 11)], (
        "Only the independently imported loader has a known binding."
    )


@pytest.mark.parametrize(
    ("declaration", "target"),
    [
        ("load: object", "pkg.adapter"),
        ("load: object = replacement", None),
        ("lib.import_module: object", "pkg.adapter"),
        ("lib.import_module: object = replacement", None),
    ],
)
def test_only_value_assignments_replace_loaders(
    declaration: str, target: str | None
) -> None:
    """An annotation alone leaves the stored module or function unchanged."""
    tree = ast.parse(
        "import importlib as lib\n"
        "from importlib import import_module as load\n"
        f"{declaration}\n"
        'load("pkg.adapter")\n'
    )
    expected = [] if target is None else [LiteralImport(target, 4, 0)]
    assert collect_literal_imports(tree) == expected, declaration


def test_function_annotation_declares_a_local_name() -> None:
    """An unassigned local is distinct from a loader in the enclosing scope."""
    tree = ast.parse(
        "from importlib import import_module as load\n"
        "def f():\n"
        "    load: object\n"
        '    load("pkg.local")\n'
        "def g():\n"
        "    from importlib import import_module as load\n"
        "    load: object\n"
        '    load("pkg.imported")\n'
    )
    assert collect_literal_imports(tree) == [LiteralImport("pkg.imported", 8, 4)], (
        "Only the second function has a value bound to its local name."
    )


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('"pkg.adapter", package="pkg"', True),
        ('"pkg.adapter", "pkg"', True),
        ('name="pkg.adapter", package="pkg"', True),
        ('package="pkg", name="pkg.adapter"', True),
        ('"pkg.adapter", package=context', True),
        ('"pkg.adapter", *parts', False),
        ('".adapter", package="pkg"', False),
        ('name=".adapter", package="pkg"', False),
        ('"pkg.adapter", "pkg", package="pkg"', False),
        ('"pkg.adapter", unknown="pkg"', False),
    ],
)
def test_optional_package_argument(arguments: str, *, expected: bool) -> None:
    """Only explicit argument forms with an absolute literal yield an edge."""
    tree = ast.parse(f"import importlib\nimportlib.import_module({arguments})")
    edges = [LiteralImport("pkg.adapter", 2, 0)] if expected else []
    assert collect_literal_imports(tree) == edges, arguments
