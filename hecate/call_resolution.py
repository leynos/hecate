"""Resolution of a called expression to the definition it names.

A name is followed through local and module bindings, imports, re-exports and
simple aliases to one definition. Anything whose value depends on data flow is
:class:`~hecate.call_refs.Opaque`, so the search can report that it could not
decide rather than guess from a matching name.
"""

from __future__ import annotations

import ast
import builtins
import typing as typ

from .call_decorators import replaces_function
from .call_hierarchy import ClassHierarchy
from .call_index import (
    CallIndex,
    ClassInfo,
    FunctionInfo,
    is_inner,
)
from .call_locals import LocalNames
from .call_refs import (
    DISPLAY,
    LITERAL,
    PARTIAL,
    UNBOUND,
    ExternalRef,
    InstanceRef,
    Made,
    ModuleRef,
    Opaque,
    Ref,
    Scope,
)
from .namespaces import Definition

if typ.TYPE_CHECKING:
    from .call_locals import Local
    from .namespaces import Binding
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
        self.hierarchy = ClassHierarchy(index, self.resolve)
        self._local_names = LocalNames(index, self._imported, self.resolve)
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
        # A definition inside a branch is still the only one.
        refs = [ref for ref in self._named(qualified) if ref != UNBOUND]
        found = [ref for ref in refs if not isinstance(ref, Opaque)]
        if len(found) == 1 and isinstance(found[0], FunctionInfo | ClassInfo):
            return found[0]
        return None

    def is_replaceable(self, qualified: str) -> bool:
        """Return whether a configured name may lead to something else or nowhere.

        Parameters
        ----------
        qualified : str
            The dotted name from the configuration.

        Returns
        -------
        bool
            ``True`` when a decorator, an assignment or a metaclass may put
            something else in the place of the definition, or a branch may
            leave the name without one.
        """
        refs = self._named(qualified)
        return UNBOUND in refs or any(isinstance(ref, Opaque) for ref in refs)

    def _named(self, qualified: str) -> list[Ref]:
        """Return everything that a configured dotted name may identify."""
        parts = qualified.split(".")
        for size in range(len(parts) - 1, 0, -1):
            module = ".".join(parts[:size])
            if module in self._origins.namespaces:
                expression: ast.expr = ast.Name(parts[size], ast.Load())
                for part in parts[size + 1 :]:
                    expression = ast.Attribute(expression, part, ast.Load())
                return [*self.resolve(expression, Scope(module))]
        return []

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
            is_plain = isinstance(expression, ast.Constant | ast.JoinedStr)
            return (LITERAL if is_plain else DISPLAY,)
        match expression:
            case ast.Name(id=name):
                is_own = is_inner(self.index, expression)
                return (Opaque(),) if is_own else self._name(name, scope)
            case ast.Attribute(value=value, attr=attr):
                return tuple(
                    found
                    for base in self.resolve(value, scope)
                    for found in self._attribute(base, attr)
                )
            case ast.Call():
                return self._called(expression, scope)
            case ast.BinOp(left=left, right=right):
                refs = {*self.resolve(left, scope), *self.resolve(right, scope)}
                return (LITERAL if refs == {LITERAL} else Opaque(),)
            case _:
                return (Opaque(),)

    def _called(self, call: ast.Call, scope: Scope) -> tuple[Ref, ...]:
        """Return everything that a call may give."""
        refs = self.resolve(call.func, scope)
        if call.args and refs == PARTIAL:
            inner = self.resolve(call.args[0], scope)
            return tuple(_bound(ref, call, scope) for ref in inner)
        return tuple(self._result(ref, call, scope) for ref in refs)

    def _result(self, callee: Ref, call: ast.Call, scope: Scope) -> Ref:
        """Return what calling something gives, if that is surely an instance."""
        match callee:
            case ClassInfo() if self.hierarchy.keeps_instance(callee):
                return InstanceRef(callee)
            case ExternalRef(name=maker) | Opaque(made=Made(maker=maker)):
                return Opaque(made=Made(maker, call, scope))
            case _:
                return Opaque()

    def _name(self, name: str, scope: Scope) -> tuple[Ref, ...]:
        """Resolve a bare name through its enclosing functions, then the module."""
        found = self.binding(name, scope.function)
        if found is not None:
            function, bound = found
            if isinstance(bound, ast.expr):
                return self.resolve(bound, Scope(scope.module, function))
            return (bound,)
        refs = self._symbol(scope.module, name)
        if refs:
            return refs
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
            refs = [
                ref
                for binding in self._origins.effective_bindings(module, name)
                for ref in self._bound(module, qualified, binding)
            ]
        finally:
            self._active.discard(key)
        if not refs:
            return self._submodule(qualified)
        doubt = [UNBOUND] if qualified in self.index.conditional else []
        return (*refs, *doubt)

    def _bound(self, module: str, qualified: str, binding: Binding) -> tuple[Ref, ...]:
        """Resolve one binding of a module name."""
        if isinstance(binding, Definition):
            return self._definition(module, qualified)
        return self._imported(binding.origin, binding.symbol)

    def _submodule(self, qualified: str) -> tuple[Ref, ...]:
        """Return a scanned module, or a package with no initializer of its own."""
        is_package = any(
            name == qualified or name.startswith(f"{qualified}.")
            for name in self._origins.namespaces
        )
        return (ModuleRef(qualified),) if is_package else ()

    def _definition(self, module: str, qualified: str) -> tuple[Ref, ...]:
        """Return the function, class or alias a module defines."""
        function = self.index.functions.get(qualified)
        if function is not None:
            return (function, *self._substitute(function))
        cls = self.index.classes.get(qualified)
        if cls is not None:
            return (cls,)
        alias = self.index.aliases.get(qualified)
        return (Opaque(),) if alias is None else self.resolve(alias, Scope(module))

    def _substitute(self, function: FunctionInfo) -> tuple[Ref, ...]:
        """Return what a decorator may have put in a function's place."""
        scope = Scope(function.module, function.parent)
        is_replaced = replaces_function(function.node, scope, self.resolve)
        return (Opaque(),) if is_replaced else ()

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
                # Without the object there is no attribute either.
                is_absent = base == UNBOUND
                return (base if is_absent else ExternalRef(f"{name}.{attr}"),)
            case ClassInfo() | InstanceRef():
                cls = base.cls if isinstance(base, InstanceRef) else base
                method = self.hierarchy.method(cls, attr)
                if method is None:
                    return (Opaque(attr),)
                doubt = () if method.is_settled else (Opaque(attr),)
                return (method.function, *(self._substitute(method.function) or doubt))
            case Opaque(made=made):
                return (Opaque(attr, made),)
            case _:
                return (Opaque(attr),)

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

    def binding(
        self, name: str, function: FunctionInfo | None
    ) -> tuple[FunctionInfo, Local] | None:
        """Return the enclosing function that binds a name, and its value.

        Parameters
        ----------
        name : str
            The name to look up.
        function : FunctionInfo | None
            The innermost function that uses the name.

        Returns
        -------
        tuple[FunctionInfo, Local] | None
            The function and what the name holds there, or ``None`` when the
            name belongs to the module.
        """
        while function is not None and not self._local_names.is_global(name, function):
            value = self.locals(function).get(name)
            if value is not None:
                return function, value
            function = function.parent
        return None


def _bound(ref: Ref, partial: ast.Call, scope: Scope) -> Ref:
    """Return a callable with the arguments that ``functools.partial`` binds."""
    if len(partial.args) + len(partial.keywords) == 1:
        return ref
    match ref:
        case ExternalRef(name=name, made=made):
            return ExternalRef(name, Made(name, partial, scope, inner=made))
        case Opaque(attribute=attribute):
            # What its maker received no longer tells what it could return.
            return Opaque(attribute)
        case _:
            return ref
