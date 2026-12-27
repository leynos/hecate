"""Find the attributes that a module assigns, and on what.

An assignment such as ``self.start = callback`` hides a method called ``start``,
but only on instances of the class whose method makes it. An assignment on any
other object could hide a method of any class. Python binds the first parameter
only when the method is looked up on an instance, so this module also finds the
places that take a method from something else.
"""

from __future__ import annotations

import ast
import typing as typ

from .inner_names import shadowed_names
from .scope_names import own_nodes, parameters, scope_bindings

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import FunctionNode

#: Decorators that leave Python to bind a method's first parameter.
_BINDING_DECORATORS = frozenset({
    "abstractmethod",
    "asynccontextmanager",
    "cached_property",
    "classmethod",
    "contextmanager",
    "deleter",
    "getter",
    "override",
    "property",
    "setter",
})


class Store(typ.NamedTuple):
    """An assignment to an attribute.

    Attributes
    ----------
    name : str
        The attribute's name.
    owner : ast.ClassDef | None
        The class whose method makes the assignment on its first parameter, or
        ``None`` for any other object.
    method : str
        The name of that method, or an empty string when a class can supply the
        first parameter too, as for a class method.
    """

    name: str
    owner: ast.ClassDef | None = None
    method: str = ""


class Source(typ.NamedTuple):
    """A place that reads an attribute.

    Attributes
    ----------
    name : str
        The attribute's name.
    value : ast.expr
        The object that supplies the attribute.
    module : str
        The module that reads it.
    receiver : ast.ClassDef | None
        For a call such as ``Base.close(self)``, the class whose instance the
        method receives.
    caller : str
        The name of the method that makes such a call.
    is_shadowed : bool
        Whether a lambda, a comprehension or a class body may give the object's
        name another meaning than the enclosing function does.
    """

    name: str
    value: ast.expr
    module: str
    receiver: ast.ClassDef | None = None
    caller: str = ""
    is_shadowed: bool = False


def attribute_stores(tree: ast.Module) -> cabc.Iterator[Store]:
    """Yield each attribute that a module assigns or deletes.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Yields
    ------
    Store
        The attribute, and the class that it belongs to if that is known.
    """
    owners = {
        node: (cls, "" if "classmethod" in _decorators(method) else method.name)
        for cls, method, first in _bound_methods(tree)
        for node in own_nodes(method.body)
        if (stored := _assignment(node)) and _is_named(stored[0], first)
    }
    for node in ast.walk(tree):
        stored = _assignment(node)
        if stored is not None:
            yield Store(stored[1], *owners.get(node, ()))


def method_sources(tree: ast.Module, module: str) -> cabc.Iterator[Source]:
    """Yield each attribute that a module reads.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.
    module : str
        The module's dotted name.

    Yields
    ------
    Source
        The attribute, and where it is read.
    """
    receivers = {
        node.func: (cls, method.name)
        for cls, method, first in _bound_methods(tree)
        for node in own_nodes(method.body)
        if isinstance(node, ast.Call) and _is_named(next(iter(node.args), None), first)
    }
    shadowed = set(shadowed_names(tree))
    for node in ast.walk(tree):
        match node:
            case (
                ast.Attribute(value=value, attr=name, ctx=ast.Load())
                | ast.Call(
                    func=ast.Name(id="getattr"),
                    args=[value, ast.Constant(value=str() as name), *_],
                )
            ):
                receiver, caller = receivers.get(node, (None, ""))
                is_shadowed = not shadowed.isdisjoint(ast.walk(value))
                yield Source(name, value, module, receiver, caller, is_shadowed)


def _bound_methods(
    tree: ast.Module,
) -> cabc.Iterator[tuple[ast.ClassDef, FunctionNode, str]]:
    """Yield each method whose first parameter Python binds, with its name."""
    methods = (
        (cls, method)
        for cls in ast.walk(tree)
        if isinstance(cls, ast.ClassDef)
        for method in own_nodes(cls.body)
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
    )
    for cls, method in methods:
        first = _bound_parameter(cls, method)
        if first is not None:
            yield cls, method, first


def _bound_parameter(cls: ast.ClassDef, method: FunctionNode) -> str | None:
    """Return the parameter that holds the instance throughout a method."""
    assigned = {name for name, _ in scope_bindings(cls.body, functions=False)}
    if method.name in assigned or not _decorators(method) <= _BINDING_DECORATORS:
        return None
    rebound = {name for name, _ in scope_bindings(method.body)}
    first = next((item.arg for item in parameters(method.args)), None)
    return None if first in rebound else first


def _decorators(method: FunctionNode) -> set[str]:
    """Return the unqualified names of a method's decorators."""
    return {
        ast.unparse(item).rsplit(".", maxsplit=1)[-1] for item in method.decorator_list
    }


def _is_named(node: ast.AST | None, name: str) -> bool:
    """Return whether an expression is one plain name."""
    return isinstance(node, ast.Name) and node.id == name


def _assignment(node: ast.AST) -> tuple[ast.expr, str] | None:
    """Return the object on which a node sets an attribute, and the name."""
    match node:
        case ast.Attribute(value=value, attr=name, ctx=ast.Store() | ast.Del()):
            return value, name
        case ast.Subscript(
            value=ast.Attribute(value=value, attr="__dict__")
            | ast.Call(func=ast.Name(id="vars"), args=[value]),
            slice=ast.Constant(value=str() as name),
            ctx=ast.Store() | ast.Del(),
        ):
            return value, name
        case ast.Call(
            func=ast.Attribute(value=value, attr="__setattr__" | "__delattr__"),
            args=[ast.Constant(value=str() as name), *_],
        ):
            return value, name
        case ast.Call(
            func=ast.Name(id="setattr" | "delattr")
            | ast.Attribute(attr="setattr" | "delattr" | "__setattr__" | "__delattr__"),
            args=[value, ast.Constant(value=str() as name), *_],
        ):
            return value, name
        case _:
            return None
