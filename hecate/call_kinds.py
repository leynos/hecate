"""Classify a function by how Python runs its body.

Calling a coroutine function or a generator function runs nothing yet, so a
use counts only if it is the one that runs that kind of body. A decorator the
analysis does not know may replace the function, which leaves doubt.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import enum
import typing as typ

from .call_decorators import decorator_names
from .call_index import ClassInfo, FunctionInfo
from .call_refs import Scope
from .call_sites import Use
from .scope_names import own_nodes

if typ.TYPE_CHECKING:
    from .call_refs import Ref
    from .call_resolution import Resolver
    from .call_sites import Certainty


class Kind(enum.Enum):
    """How a function's body comes to run.

    Attributes
    ----------
    FUNCTION
        A call runs it.
    COROUTINE
        Awaiting the result runs it.
    GENERATOR
        Iterating over the result runs it.
    CONTEXT
        Entering the result with ``with`` runs it.
    ASYNC_CONTEXT
        Entering the result with ``async with`` runs it.
    """

    FUNCTION = enum.auto()
    COROUTINE = enum.auto()
    GENERATOR = enum.auto()
    CONTEXT = enum.auto()
    ASYNC_CONTEXT = enum.auto()


#: How a function runs when one of these decorates it.
_CONTEXT_DECORATORS = {
    "contextlib.asynccontextmanager": Kind.ASYNC_CONTEXT,
    "contextlib.contextmanager": Kind.CONTEXT,
}
#: Decorators after which calling the name still runs the decorated body.
_TRANSPARENT_DECORATORS = frozenset({
    "abc.abstractmethod",
    "builtins.classmethod",
    "builtins.staticmethod",
    "functools.cache",
    "functools.lru_cache",
    "typing.final",
    "typing.override",
})
#: The use that runs a body which a plain call only prepares.
_RUNNING_USES = {
    Kind.COROUTINE: frozenset({Use.AWAIT, Use.SCHEDULE}),
    Kind.CONTEXT: frozenset({Use.ENTER, Use.EXIT}),
    Kind.ASYNC_CONTEXT: frozenset({Use.ENTER_ASYNC, Use.EXIT_ASYNC}),
    Kind.GENERATOR: frozenset({Use.ITERATE, Use.EXHAUST}),
}


@dc.dataclass(frozen=True, slots=True)
class FunctionKind:
    """A function's kind, and whether its decorators keep it.

    Attributes
    ----------
    kind : Kind
        How the body comes to run.
    is_transparent : bool
        Whether every decorator is known to run the decorated body.
    """

    kind: Kind
    is_transparent: bool

    @property
    def is_suspending(self) -> bool:
        """Whether the body stops at a ``yield``.

        Returns
        -------
        bool
            ``True`` for a generator and for both kinds of context manager.
        """
        return self.kind not in {Kind.FUNCTION, Kind.COROUTINE}

    def runs(self, use: Use) -> Certainty:
        """Return whether a use of the function's result runs its body.

        Parameters
        ----------
        use : Use
            What the code does with the function or its result.

        Returns
        -------
        Certainty
            Whether the body runs for certain, or ``None`` if it does not run.
        """
        running = _RUNNING_USES.get(self.kind)
        if use is Use.REFER:
            return False
        if running is None or use in running:
            return self.is_transparent
        return False if use is Use.FORWARD else None


def kind_of(function: FunctionInfo, resolver: Resolver) -> FunctionKind:
    """Classify how a function runs.

    Parameters
    ----------
    function : FunctionInfo
        The function to classify.
    resolver : Resolver
        The resolver that identifies its decorators.

    Returns
    -------
    FunctionKind
        The kind, and whether the decorators keep it.
    """
    scope = Scope(function.module, function.parent)
    names = {*decorator_names(function.node, scope, resolver.resolve)}
    is_transparent = names <= _CONTEXT_DECORATORS.keys() | _TRANSPARENT_DECORATORS
    for name, kind in _CONTEXT_DECORATORS.items():
        if name in names:
            return FunctionKind(kind, is_transparent)
    nodes = own_nodes(function.node.body)
    if any(isinstance(node, ast.Yield | ast.YieldFrom) for node in nodes):
        return FunctionKind(Kind.GENERATOR, is_transparent)
    is_coroutine = isinstance(function.node, ast.AsyncFunctionDef)
    kind = Kind.COROUTINE if is_coroutine else Kind.FUNCTION
    return FunctionKind(kind, is_transparent)


def is_always_true(refs: tuple[Ref, ...], resolver: Resolver) -> bool:
    """Return whether what a call gives certainly counts as true.

    Parameters
    ----------
    refs : tuple[Ref, ...]
        Each definition that the callee may be.
    resolver : Resolver
        The resolver that identifies decorators and methods.

    Returns
    -------
    bool
        ``True`` for a coroutine or a generator, and for an instance of a class
        that defines no truth value of its own.
    """
    match refs:
        case (FunctionInfo(owner=None) as function,):
            found = kind_of(function, resolver)
            return found.is_transparent and found.kind is not Kind.FUNCTION
        case (ClassInfo() as cls,):
            hierarchy = resolver.hierarchy
            return hierarchy.keeps_instance(cls) and all(
                hierarchy.supports(cls, name) is None
                for name in ("__bool__", "__len__")
            )
        case _:
            # A subclass can override a method with one of another kind.
            return False
