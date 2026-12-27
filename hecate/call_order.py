"""Merge the method resolution orders of several base classes.

:mod:`hecate.call_hierarchy` decides what each base is. This module only puts
them in order, so that a base comes after every class that derives from it.
"""

from __future__ import annotations

import typing as typ

from .call_refs import Opaque

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref


def merged(orders: list[list[Ref]]) -> cabc.Iterator[Ref]:
    """Merge the orders of several bases, as Python's C3 algorithm does.

    Parameters
    ----------
    orders : list[list[Ref]]
        The order of each base, and then the bases as the class lists them.

    Yields
    ------
    Ref
        The next class. ``Opaque`` comes last when the bases contradict each
        other, because Python refuses to create such a class.
    """
    remaining = [order for order in orders if order]
    while remaining:
        behind = {item for order in remaining for item in order[1:]}
        heads = [order[0] for order in remaining if order[0] not in behind]
        if not heads:
            yield Opaque()
            return
        yield heads[0]
        remaining = _without(heads[0], remaining)


def _without(head: Ref, orders: list[list[Ref]]) -> list[list[Ref]]:
    """Return the orders that still hold something once ``head`` is placed."""
    shorter = [[item for item in order if item != head] for order in orders]
    return [order for order in shorter if order]
