"""Decide whether a scanned ``__new__`` returns an instance of its class.

Python runs ``__init__`` only if it does. :mod:`hecate.call_hierarchy` asks this
of each allocator that a class can reach through ``super()``.
"""

from __future__ import annotations

import ast
import collections
import typing as typ

from .call_refs import ExternalRef, Ref, Scope
from .scope_names import (
    branch_names,
    declared_names,
    own_nodes,
    parameters,
    rebound_names,
    returned_values,
    scope_bindings,
)

if typ.TYPE_CHECKING:
    from .call_index import FunctionInfo
    from .call_refs import Resolve

_SUPER = (ExternalRef("builtins.super"),)


def makes_instance(allocator: FunctionInfo, resolve: Resolve) -> bool:
    """Return whether every result of an allocator is visibly a new instance.

    Parameters
    ----------
    allocator : FunctionInfo
        The ``__new__`` method.
    resolve : Resolve
        Follows an expression to what it names.

    Returns
    -------
    bool
        ``False`` when any ``return`` may give something else.
    """
    # Falling off the end returns ``None``, an ``async def`` a coroutine, and a
    # decorator or a ``yield`` can make the call return anything.
    body = allocator.node.body
    if not isinstance(allocator.node, ast.FunctionDef):
        return False
    if allocator.node.decorator_list or not isinstance(body[-1], ast.Return):
        return False
    if any(isinstance(node, ast.Yield | ast.YieldFrom) for node in own_nodes(body)):
        return False
    made = _names_of_new_instances(allocator, resolve)
    return all(
        result.id in made
        if isinstance(result, ast.Name)
        else _is_new(result, allocator, resolve)
        for result in returned_values(body)
    )


def _names_of_new_instances(allocator: FunctionInfo, resolve: Resolve) -> set[str]:
    """Return the local names that hold a new instance and nothing else."""
    bindings = list(scope_bindings(allocator.node.body))
    count = collections.Counter(name for name, _ in bindings)
    # Before its assignment runs, a parameter holds an argument.
    others = {node.arg for node in parameters(allocator.node.args)}
    others |= {*branch_names(allocator.node.body), *_shared_names(allocator)}
    return {
        name
        for name, value in bindings
        if count[name] == 1
        and name not in others
        and _is_new(value, allocator, resolve)
    }


def _is_new(value: ast.expr | None, allocator: FunctionInfo, resolve: Resolve) -> bool:
    """Return whether a value is what another ``__new__`` made for this class."""
    match value:
        case ast.Call(
            func=ast.Attribute(value=maker, attr="__new__"),
            args=[ast.Name(id=name), *_],
        ) if name == _class_name(allocator):
            scope = Scope(allocator.module, allocator)
            if isinstance(maker, ast.Call):
                # With arguments, ``super`` can start from an unrelated class.
                is_plain = not (maker.args or maker.keywords)
                return is_plain and resolve(maker.func, scope) == _SUPER
            return all(_is_builtin(ref) for ref in resolve(maker, scope))
        case _:
            return False


def _class_name(allocator: FunctionInfo) -> str | None:
    """Return the parameter that holds the class, if nothing rebinds it."""
    first = next(iter(parameters(allocator.node.args)), None)
    bound = {name for name, _ in scope_bindings(allocator.node.body)}
    bound |= _shared_names(allocator)
    return None if first is None or first.arg in bound else first.arg


def _shared_names(allocator: FunctionInfo) -> set[str]:
    """Return the names that code outside the allocator's own body can rebind."""
    own = own_nodes(allocator.node.body)
    return declared_names(own, (ast.Global,)) | rebound_names(allocator.node)


def _is_builtin(ref: Ref) -> bool:
    """Return whether a reference is certain to be a built-in type."""
    return isinstance(ref, ExternalRef) and ref.name.startswith("builtins.")
