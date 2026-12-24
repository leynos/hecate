"""Expansion of written imports into the origins policy evaluates.

One import can reach several modules. ``from pkg import name`` depends on
``pkg`` and on whatever supplies ``name``, and a wildcard depends on every
origin it binds. The expansion is separate from the traversal so a policy
assertion can ask which edges an import would contribute if it were written.
"""

from __future__ import annotations

import typing as typ

from .imports import FromImport
from .origins import Resolution

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .imports import ImportStatement
    from .origins import OriginIndex


def expand_statement(
    statement: ImportStatement, *, origins: OriginIndex
) -> cabc.Iterator[str]:
    """Yield every origin one import statement reaches, in evaluation order.

    Every origin receives exactly one decision, so an absent diagnostic always
    means the edge was permitted rather than merely unexamined.

    Parameters
    ----------
    statement : ImportStatement
        The import as written.
    origins : OriginIndex
        Provenance for the scanned packages.

    Returns
    -------
    collections.abc.Iterator[str]
        The dotted names of the origins.
    """
    match statement:
        case FromImport(target=target, names=names):
            return expand_from(target, names, origins=origins)
        case _:
            return iter(origins.origins_for(statement.module))


def expand_from(
    target: str, names: tuple[str, ...], *, origins: OriginIndex
) -> cabc.Iterator[str]:
    """Yield the origins ``from target import names`` reaches.

    The statement yields two kinds of edge: the target module and each symbol
    reached through it. When the target is unresolvable the symbol cannot be
    reached either, so both edges would report one broken import twice. The
    symbol edge is skipped only when it is unresolved for that same reason: a
    symbol that *does* resolve despite its parent is a real dependency, and
    dropping it would hide it from the policy.

    Parameters
    ----------
    target : str
        The absolute name of the module after ``from``.
    names : tuple[str, ...]
        The imported names, or ``("*",)`` for a wildcard.
    origins : OriginIndex
        Provenance for the scanned packages.

    Yields
    ------
    str
        The dotted name of each origin.
    """
    yield from origins.origins_for(target)
    if "*" in names:
        # Python permits no further names beside ``*``.
        yield from _wildcard_origins(target, origins=origins)
        return
    target_unresolved = _unresolved_internal(target, origins=origins)
    for name in names:
        imported = f"{target}.{name}"
        if target_unresolved and _unresolved_internal(imported, origins=origins):
            continue
        yield from origins.origins_for(imported)


def _wildcard_origins(target: str, *, origins: OriginIndex) -> cabc.Iterator[str]:
    """Yield the origins ``from target import *`` binds.

    Statically knowable exports are expanded into concrete symbol edges. The
    package-level edge is yielded by :func:`expand_from`, which is what reports
    an unresolvable export set rather than silently approximating it away. A
    statically empty selection binds nothing; ``__all__ = []`` is a legitimate,
    fully-understood declaration.
    """
    if origins.resolve(target) is not Resolution.RESOLVED:
        return
    for exported in origins.wildcard_exports(target):
        yield from origins.origins_for(exported)


def _unresolved_internal(imported: str, *, origins: OriginIndex) -> bool:
    """Return whether ``imported`` names no known internal module."""
    return origins.resolve(imported) is Resolution.UNRESOLVED_INTERNAL
