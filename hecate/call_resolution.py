"""Resolution of a called expression to the definition it names.

A name is followed through local and module bindings, imports, re-exports and
simple aliases to one definition. Anything whose value depends on data flow is
:class:`~hecate.call_refs.Opaque`, so the search can report that it could not
decide rather than guess from a matching name.
"""

from __future__ import annotations

import ast
import builtins
import functools
import typing as typ

from .call_index import (
    CallIndex,
    ClassInfo,
    FunctionInfo,
)
from .call_locals import LocalNames
from .call_refs import (
    ExternalRef,
    InstanceRef,
    ModuleRef,
    Opaque,
    Ref,
    Scope,
)
from .namespaces import Definition

if typ.TYPE_CHECKING:
    from .call_locals import Local
    from .origins import OriginIndex


_LITERALS = (
    ast.Constant,
    ast.JoinedStr,
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
)


#: Bases outside the scan that never call the methods a subclass defines.
_PASSIVE_BASES = frozenset({
    "abc.ABC",
    "builtins.object",
    "typing.Generic",
    "typing.Protocol",
})


class Resolver:
    """Resolve expressions against one index and its import provenance.

    Parameters
    ----------
    index : CallIndex
        Every definition in the scanned packages.
    origins : OriginIndex
        The import provenance of the scanned packages.
    """

    def __init__(self, index: CallIndex, origins: OriginIndex) -> None:
        """Start with no function's local names indexed."""
        self.index = index
        self._origins = origins
        self._local_names = LocalNames(index, self._imported)
        self._active: set[int | tuple[str, str]] = set()

    def lookup(self, qualified: str) -> FunctionInfo | ClassInfo | None:
        """Return the one definition a configured dotted name identifies.

        Parameters
        ----------
        qualified : str
            The dotted name from the configuration.

        Returns
        -------
        FunctionInfo | ClassInfo | None
            The definition, or ``None`` when the name identifies none or
            several.
        """
        parts = qualified.split(".")
        for size in range(len(parts) - 1, 0, -1):
            module = ".".join(parts[:size])
            if module in self._origins.namespaces:
                expression: ast.expr = ast.Name(parts[size], ast.Load())
                for part in parts[size + 1 :]:
                    expression = ast.Attribute(expression, part, ast.Load())
                refs = self.resolve(expression, Scope(module))
                if len(refs) == 1 and isinstance(refs[0], FunctionInfo | ClassInfo):
                    return refs[0]
                return None
        return None

    def resolve(self, expression: ast.expr, scope: Scope) -> tuple[Ref, ...]:
        """Return each definition an expression may name.

        More than one entry means that the binding depends on a branch.

        Parameters
        ----------
        expression : ast.expr
            The expression to follow.
        scope : Scope
            The scope that holds the expression.

        Returns
        -------
        tuple[Ref, ...]
            The definitions, or one ``Opaque`` value for anything unidentified.
        """
        if id(expression) in self._active:
            return (Opaque(),)
        self._active.add(id(expression))
        try:
            return tuple(dict.fromkeys(self._resolve(expression, scope)))
        finally:
            self._active.discard(id(expression))

    def _resolve(self, expression: ast.expr, scope: Scope) -> tuple[Ref, ...]:
        """Dispatch on the form of the expression."""
        if isinstance(expression, _LITERALS):
            return (ExternalRef("literal"),)
        match expression:
            case ast.Name(id=name):
                return self._name(name, scope)
            case ast.Attribute(value=value, attr=attr):
                return tuple(
                    found
                    for base in self.resolve(value, scope)
                    for found in self._attribute(base, attr)
                )
            case ast.Call(func=func, args=[wrapped, *_]) if self.is_partial(
                func, scope
            ):
                return self.resolve(wrapped, scope)
            case ast.Call(func=func):
                return tuple(
                    InstanceRef(ref) if isinstance(ref, ClassInfo) else Opaque()
                    for ref in self.resolve(func, scope)
                )
            case _:
                return (Opaque(),)

    def is_partial(self, func: ast.expr, scope: Scope) -> bool:
        """Return whether a call binds arguments to its first argument.

        Parameters
        ----------
        func : ast.expr
            The callee of the call.
        scope : Scope
            The scope that holds the call.

        Returns
        -------
        bool
            ``True`` for ``functools.partial``.
        """
        return self.resolve(func, scope) == (ExternalRef("functools.partial"),)

    def _name(self, name: str, scope: Scope) -> tuple[Ref, ...]:
        """Resolve a bare name through its enclosing functions, then the module."""
        function = scope.function
        while function is not None:
            bound = self.locals(function).get(name)
            if isinstance(bound, ast.expr):
                return self.resolve(bound, Scope(scope.module, function))
            if bound is not None:
                return (bound,)
            function = function.parent
        found = self._symbol(scope.module, name)
        if found:
            return found
        is_builtin = hasattr(builtins, name)
        return (ExternalRef(f"builtins.{name}") if is_builtin else Opaque(),)

    def _symbol(self, module: str, name: str) -> tuple[Ref, ...]:
        """Resolve an attribute of a scanned module, following re-exports."""
        qualified = f"{module}.{name}"
        key = (module, name)
        if module not in self._origins.namespaces:
            return self._submodule(qualified)
        if qualified in self.index.rebound or key in self._active:
            return (Opaque(),)
        self._active.add(key)
        try:
            refs = tuple(
                ref
                for binding in self._origins.effective_bindings(module, name)
                for ref in (
                    self._definition(module, qualified)
                    if isinstance(binding, Definition)
                    else self._imported(binding.origin, binding.symbol)
                )
            )
        finally:
            self._active.discard(key)
        return refs or self._submodule(qualified)

    def _submodule(self, qualified: str) -> tuple[Ref, ...]:
        """Return a scanned module, or a package with no initializer of its own."""
        is_package = any(
            name == qualified or name.startswith(f"{qualified}.")
            for name in self._origins.namespaces
        )
        return (ModuleRef(qualified),) if is_package else ()

    def _definition(self, module: str, qualified: str) -> tuple[Ref, ...]:
        """Return the function, class or alias a module defines."""
        found = self.index.functions.get(qualified) or self.index.classes.get(qualified)
        if found is not None:
            return (found,)
        alias = self.index.aliases.get(qualified)
        return (Opaque(),) if alias is None else self.resolve(alias, Scope(module))

    def _imported(self, origin: str, symbol: str | None) -> tuple[Ref, ...]:
        """Return what an import statement binds."""
        if not self._origins.is_internal(origin):
            return (ExternalRef(origin if symbol is None else f"{origin}.{symbol}"),)
        if symbol is None:
            return (ModuleRef(origin),)
        return self._symbol(origin, symbol) or (Opaque(),)

    def _attribute(self, base: Ref, attr: str) -> tuple[Ref, ...]:
        """Return an attribute of an already resolved value."""
        match base:
            case ModuleRef(name=module):
                return self._symbol(module, attr) or (Opaque(attr),)
            case ExternalRef(name=name):
                return (ExternalRef(f"{name}.{attr}"),)
            case ClassInfo() | InstanceRef():
                cls = base.cls if isinstance(base, InstanceRef) else base
                return (self.method(cls, attr) or Opaque(attr),)
            case _:
                return (Opaque(attr),)

    def method(
        self, cls: ClassInfo, name: str, seen: frozenset[ClassInfo] = frozenset()
    ) -> FunctionInfo | None:
        """Return a method from a class or the nearest scanned base.

        Parameters
        ----------
        cls : ClassInfo
            The class to start from.
        name : str
            The method's unqualified name.
        seen : frozenset[ClassInfo]
            The classes already searched, which ends a cycle of bases.

        Returns
        -------
        FunctionInfo | None
            The method, or ``None`` when no scanned base certainly supplies it.
        """
        if name in cls.methods:
            return cls.methods[name]
        for expression in cls.node.bases:
            refs = self.resolve(expression, Scope(cls.module))
            if len(refs) == 1 and isinstance(refs[0], ClassInfo):
                base = refs[0]
                found = (
                    None
                    if base in seen
                    else self.method(base, name, seen | {cls, base})
                )
                if found is not None:
                    return found
        return None

    @functools.cached_property
    def hooks(self) -> tuple[FunctionInfo, ...]:
        """Return the methods that a base outside the scan could call.

        Returns
        -------
        tuple[FunctionInfo, ...]
            The methods that override something the scan cannot see.
        """
        return tuple(
            method
            for cls in self.index.classes.values()
            if self._has_active_base(cls, frozenset())
            for name, method in cls.methods.items()
            if name != "__init__"
        )

    def _has_active_base(self, cls: ClassInfo, seen: frozenset[ClassInfo]) -> bool:
        """Return whether a class inherits behaviour the scan does not cover."""
        if cls in seen:
            return False
        return any(
            self._has_active_base(ref, seen | {cls})
            if isinstance(ref, ClassInfo)
            else not (isinstance(ref, ExternalRef) and ref.name in _PASSIVE_BASES)
            for expression in cls.node.bases
            for ref in self.resolve(
                expression.value
                if isinstance(expression, ast.Subscript)
                else expression,
                Scope(cls.module),
            )
        )

    def locals(self, function: FunctionInfo) -> dict[str, Local]:
        """Return what each local name holds, or Opaque when it varies.

        Parameters
        ----------
        function : FunctionInfo
            The function to examine.

        Returns
        -------
        dict[str, Local]
            A reference or a bound expression for each local name.
        """
        return self._local_names.of(function)
