"""Decide one small program, for the tests of the call analysis."""

from __future__ import annotations

import textwrap
import typing as typ

from hecate.checker import check_architecture
from hecate.config import HecateConfig, PackageRoot
from hecate.obligations import Action, Obligation
from hecate.policy import ArchitecturePolicy

if typ.TYPE_CHECKING:
    from pathlib import Path


def call_outcome(root: Path, source: str, action: Action = Action.CALL) -> str:
    """Return whether ``app.main.run`` is shown to call ``app.main.target``.

    Parameters
    ----------
    root : Path
        The directory that receives the package.
    source : str
        The definitions that follow ``target``, including ``run``. They may
        define ``target`` again.
    action : Action
        How ``run`` must use ``target``.

    Returns
    -------
    str
        The outcome that Hecate reports.
    """
    package = root / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    header = "import functools\nimport sys\nimport typing\n"
    if not {"def target(", "class target:"} & {
        line.removeprefix("async ")[:length]
        for line in source.splitlines()
        for length in (len("def target("), len("class target:"))
    }:
        header += "def target(): ...\n"
    text = header + textwrap.dedent(source)
    (package / "main.py").write_text(text, encoding="utf-8")
    obligation = Obligation("check", "app.main.run", "app.main.target", action)
    config = HecateConfig(
        packages=(PackageRoot("app", package),),
        policy=ArchitecturePolicy(groups=()),
        obligations=(obligation,),
    )
    (result,) = check_architecture(config).obligations
    return result.finding.outcome.value


def body_outcome(root: Path, body: str) -> str:
    """Return the outcome when ``body`` is all that ``run`` contains.

    Parameters
    ----------
    root : Path
        The directory that receives the package.
    body : str
        The statements of ``run``, without indentation.

    Returns
    -------
    str
        The outcome that Hecate reports.
    """
    return call_outcome(root, f"def run(x):\n{textwrap.indent(body, '    ')}\n")
