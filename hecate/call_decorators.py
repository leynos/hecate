"""Identify decorators and metaclasses, and what they may replace.

Both can bind a name to something other than its definition. The analysis reads
none of them, so it accepts a few that are known to keep a definition in place.
"""

from __future__ import annotations

import ast
import typing as typ
from itertools import starmap

from .call_refs import ExternalRef, Made, Opaque
from .call_supply import is_outside
from .decorator_forms import only_configures

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import FunctionNode
    from .call_refs import Resolve, Scope

#: Decorators after which calling the name still runs the decorated body.
TRANSPARENT = frozenset({
    "abc.abstractmethod",
    "builtins.classmethod",
    "builtins.staticmethod",
    "functools.cache",
    "functools.lru_cache",
    "typing.final",
    "typing.override",
})
#: The one of these that is called with a function other than the definition.
_WRAPS = "functools.wraps"
#: Function decorators that never return another function they receive.
_KEEPING_FUNCTIONS = TRANSPARENT | {_WRAPS}
#: Class decorators that return the class with every method it defines.
_KEEPING_DECORATORS = frozenset({
    "dataclasses.dataclass",
    "enum.unique",
    "functools.total_ordering",
    "typing.final",
    "typing.runtime_checkable",
})
#: What reading a property's attribute gives, as in ``@size.setter``.
_ACCESSORS = frozenset({"getter", "setter", "deleter"})


def decorator_names(
    node: FunctionNode | ast.ClassDef, scope: Scope, resolve: Resolve
) -> cabc.Iterator[str | None]:
    """Yield what each decorator of a definition is.

    Parameters
    ----------
    node : FunctionNode | ast.ClassDef
        The decorated definition.
    scope : Scope
        The scope that evaluates the decorators.
    resolve : Resolve
        Follows an expression to what it names.

    Yields
    ------
    str | None
        The name outside the scan, or ``None`` for any other decorator. A name
        with ``()`` stands for what a call to it made. That includes a call
        which decorates its own argument, as ``cache(other)`` does.
    """
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        match resolve(target, scope):
            case (ExternalRef(name=name, made=None),):
                is_direct = not isinstance(decorator, ast.Call) or only_configures(
                    name, decorator, lambda value: resolve(value, scope)
                )
                yield name if is_direct else f"{name}()"
            case (Opaque(attribute=str() as name, made=None),) if name in _ACCESSORS:
                yield f"builtins.property.{name}"
            case (
                ExternalRef(made=Made(maker=maker)) | Opaque(made=Made(maker=maker)),
            ):
                # A method of what this made, as ``app.command`` is.
                yield f"{maker}()"
            case _:
                yield None


def replaces_function(node: FunctionNode, scope: Scope, resolve: Resolve) -> bool:
    """Return whether a function's name may lead to another scanned function.

    Parameters
    ----------
    node : FunctionNode
        The function's definition.
    scope : Scope
        The scope that evaluates the decorators.
    resolve : Resolve
        Follows an expression to what it names.

    Returns
    -------
    bool
        ``True`` when the scan holds a decorator or does not identify it, and
        when one from outside receives something scanned.
    """

    def is_replacing(decorator: ast.expr, name: str | None) -> bool:
        """Return whether one decorator, of a known name or none, does so."""
        if name == _WRAPS:
            # Without its own call, it takes the definition for the original.
            return not isinstance(decorator, ast.Call)
        refs = resolve(decorator, scope)
        return name not in _KEEPING_FUNCTIONS and not is_outside(refs, resolve)

    names = decorator_names(node, scope, resolve)
    pairs = zip(node.decorator_list, names, strict=True)
    return any(starmap(is_replacing, pairs))


def replaces_class(node: ast.ClassDef, scope: Scope, resolve: Resolve) -> bool:
    """Return whether calling a class may do anything else than its body shows.

    Parameters
    ----------
    node : ast.ClassDef
        The class's definition.
    scope : Scope
        The scope that evaluates the decorators and the metaclass.
    resolve : Resolve
        Follows an expression to what it names.

    Returns
    -------
    bool
        ``True`` when a decorator is not known to keep the class, or the scan
        does not show that its metaclass comes from outside.
    """
    names = {*decorator_names(node, scope, resolve)}
    return not names <= _KEEPING_DECORATORS or any(
        not isinstance(ref, ExternalRef)
        for keyword in node.keywords
        if keyword.arg in {"metaclass", None}
        for ref in resolve(keyword.value, scope)
    )
