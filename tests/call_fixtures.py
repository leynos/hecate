"""Analyse one small program, for the tests of the call analysis."""

from __future__ import annotations

import re
import textwrap
import typing as typ

from discovery_fixtures import discover_package_roots

from hecate.call_graph import CallGraph
from hecate.call_index import CallIndex, build_call_index
from hecate.call_resolution import Resolver
from hecate.checker import check_architecture
from hecate.config import HecateConfig, PackageRoot
from hecate.namespaces import analyse_namespaces
from hecate.obligations import Action, Obligation
from hecate.origins import OriginIndex, build_origin_index
from hecate.policy import ArchitecturePolicy

if typ.TYPE_CHECKING:
    from pathlib import Path

    from hecate.imports import Discovery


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
    if not re.search(r"^ *(async )?(def|class) target\b", source, re.MULTILINE):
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


class Program(typ.NamedTuple):
    """One analysed module, before anything asks about its calls.

    Attributes
    ----------
    discoveries : tuple[Discovery, ...]
        The package root that holds it.
    origins : OriginIndex
        Its import provenance.
    index : CallIndex
        Its definitions.
    """

    discoveries: tuple[Discovery, ...]
    origins: OriginIndex
    index: CallIndex

    def graph(self) -> CallGraph:
        """Return the call graph without a mode.

        Returns
        -------
        CallGraph
            A graph that has walked nothing yet.
        """
        return CallGraph(Resolver(self.index, self.origins), None)


def analyse(root: Path, source: str) -> Program:
    """Index one module, ``app``, from its source.

    Parameters
    ----------
    root : Path
        The directory that receives the package.
    source : str
        The module's source.

    Returns
    -------
    Program
        What the later stages of the check need.
    """
    package = root / "app"
    package.mkdir()
    (package / "__init__.py").write_text(source, encoding="utf-8")
    roots = (PackageRoot("app", package),)
    discoveries = discover_package_roots(roots)
    origins = build_origin_index(roots, analyse_namespaces(discoveries))
    return Program(discoveries, origins, build_call_index(discoveries))
