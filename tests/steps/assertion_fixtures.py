"""Build a small layered package and policy for assertion tests.

The package contains no import statement at all, so any verdict a test sees
comes from the configured policy and never from an edge in the source. The
three prohibitions reproduce the Ishiban review: each of those trial imports
passed the checker because a broad group permitted it.
"""

from __future__ import annotations

import json
import typing as typ

from hecate.cli import main

if typ.TYPE_CHECKING:
    from pathlib import Path

    from _pytest.capture import CaptureFixture

_MODULES = (
    "prompt",
    "render",
    "events",
    "storage/store",
    "lody/decoders",
    "bootstrap",
    "orphan",
)

NARROW_GROUPS: dict[str, str] = {
    "root": 'prefixes = ["app.bootstrap"]\nallowed = ["root", "storage", "lody"]',
    "prompt": 'prefixes = ["app.prompt"]\nallowed = ["prompt"]',
    "render": 'prefixes = ["app.render"]\nallowed = ["render"]',
    "events": 'prefixes = ["app.events"]\nallowed = ["events"]',
    "storage": 'prefixes = ["app.storage"]\nallowed = ["storage"]',
    "lody": 'prefixes = ["app.lody"]\nallowed = ["lody"]',
    "web": 'prefixes = ["falcon"]\nallowed = ["web"]',
}

CONTROLS: tuple[tuple[str, str, str, str], ...] = (
    ("Prompts stay independent of HTTP", "app.prompt", "falcon", "forbidden"),
    (
        "Rendering stays independent of storage",
        "app.render",
        "app.storage.store",
        "forbidden",
    ),
    ("Events stay independent of Lody", "app.events", "app.lody.decoders", "forbidden"),
    ("Bootstrap wires storage", "app.bootstrap", "app.storage.store", "allowed"),
)


def write_package(root: Path) -> None:
    """Write the import-free package beneath ``root``.

    Parameters
    ----------
    root : Path
        The directory that receives the ``app`` package.
    """
    for name in _MODULES:
        source = root / "app" / f"{name}.py"
        source.parent.mkdir(parents=True, exist_ok=True)
        (source.parent / "__init__.py").touch()
        source.touch()
    # An empty initializer still describes a package, and nothing here imports.
    (root / "app" / "__init__.py").touch()


def policy(
    groups: dict[str, str] | None = None,
    *,
    controls: tuple[tuple[str, str, str, str], ...] = CONTROLS,
    settings: str = "include_external_packages = true",
    extra: str = "",
) -> str:
    """Return policy TOML whose assertions are independent of its groups.

    Parameters
    ----------
    groups : dict[str, str] | None
        Each group's name and TOML body, or ``None`` for ``NARROW_GROUPS``.
    controls : tuple[tuple[str, str, str, str], ...]
        The name, source, target, and expectation of each assertion.
    settings : str
        TOML for the ``tool.hecate`` table itself.
    extra : str
        TOML appended after the assertions.

    Returns
    -------
    str
        The whole configuration document.
    """
    tables = [
        f'[[tool.hecate.groups]]\nname = "{name}"\n{body}\n'
        for name, body in (NARROW_GROUPS if groups is None else groups).items()
    ]
    assertions = [
        "[[tool.hecate.assertions]]\n"
        f'name = "{name}"\nsource = "{source}"\n'
        f'target = "{target}"\nexpect = "{expect}"\n'
        for name, source, target, expect in controls
    ]
    header = f'[tool.hecate]\nroot_packages = ["app"]\n{settings}\n'
    return "\n".join([header, *tables, *assertions, extra])


def run_check(
    root: Path, capsys: CaptureFixture[str], toml: str, *flags: str
) -> tuple[int, str]:
    """Run the CLI over the package under ``toml``.

    Parameters
    ----------
    root : Path
        The directory that receives the package and the configuration.
    capsys : CaptureFixture[str]
        The capture that collects the report.
    toml : str
        The configuration document, usually from ``policy``.
    *flags : str
        Further command-line arguments.

    Returns
    -------
    tuple[int, str]
        The exit status, and standard output followed by standard error.
    """
    write_package(root)
    config = root / "architecture.toml"
    config.write_text(toml, encoding="utf-8")
    status = main(["check", "--config", str(config), *flags])
    captured = capsys.readouterr()
    return status, captured.out + captured.err


def assertion_payload(
    root: Path, capsys: CaptureFixture[str], toml: str, *flags: str
) -> tuple[int, list[dict[str, typ.Any]]]:
    """Run the CLI with JSON output.

    Parameters
    ----------
    root : Path
        The directory that receives the package and the configuration.
    capsys : CaptureFixture[str]
        The capture that collects the report.
    toml : str
        The configuration document, usually from ``policy``.
    *flags : str
        Further command-line arguments.

    Returns
    -------
    tuple[int, list[dict[str, typing.Any]]]
        The exit status and the ``assertions`` section.
    """
    status, report = run_check(root, capsys, toml, "--format", "json", *flags)
    return status, json.loads(report)["assertions"]
