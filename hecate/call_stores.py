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

from .scope_names import own_nodes, parameters, statement_names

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
        if _is_named(_stored_on(node), first)
    }
    for node in ast.walk(tree):
        name = _stored_name(node)
        if name is not None:
            yield Store(name, *owners.get(node, ()))


def method_sources(tree: ast.Module) -> cabc.Iterator[ast.Attribute]:
    """Yield each attribute that a module reads.

    Parameters
    ----------
    tree : ast.Module
        The module's syntax tree.

    Yields
    ------
    ast.Attribute
        The attribute. Calls such as ``Base.close(self)`` are left out, because
        they pass the method its own instance.
    """
    own_calls = {
        node.func
        for _, method, first in _bound_methods(tree)
        for node in own_nodes(method.body)
        if isinstance(node, ast.Call) and _is_named(next(iter(node.args), None), first)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node not in own_calls:
            yield node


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
    assigned = {name for name, _ in statement_names(cls.body, definitions=False)}
    if method.name in assigned or not _decorators(method) <= _BINDING_DECORATORS:
        return None
    rebound = {name for name, _ in statement_names(method.body)}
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


def _stored_on(node: ast.AST) -> ast.AST | None:
    """Return the object on which a node sets an attribute."""
    match node:
        case ast.Attribute(value=value, ctx=ast.Store() | ast.Del()):
            return value
        case ast.Call(args=[value, *_]):
            return value
        case _:
            return None


def _stored_name(node: ast.AST) -> str | None:
    """Return the name of the attribute that a node sets."""
    match node:
        case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()):
            return name
        case ast.Call(
            func=ast.Name(id="setattr" | "delattr")
            | ast.Attribute(attr="setattr" | "delattr" | "__setattr__" | "__delattr__"),
            args=[_, ast.Constant(value=str() as name), *_],
        ):
            return name
        case _:
            return None
