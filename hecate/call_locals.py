"""What each local name of a function holds.

A name bound once is followed to its value. A parameter, or a name bound twice,
could hold anything, so :class:`~hecate.call_refs.Opaque` stands for it.
:mod:`hecate.call_resolution` uses this for names inside a function.
"""

from __future__ import annotations

import ast
import itertools
import typing as typ

from .bound_names import bound_name
from .call_index import own_nodes, plain_assignment
from .call_refs import InstanceRef, Opaque, Ref
from .imports import resolve_import_from

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_index import CallIndex, FunctionInfo

type Local = Ref | ast.expr
"""What one local name holds: a known reference, or the expression bound to it."""


class LocalNames:
    """Index the local names of each function on demand.

    Parameters
    ----------
    index : CallIndex
        Every definition in the scanned packages.
    imported : cabc.Callable[[str, str | None], tuple[Ref, ...]]
        Follows an imported module, and the symbol taken from it if any.
    """

    def __init__(
        self,
        index: CallIndex,
        imported: cabc.Callable[[str, str | None], tuple[Ref, ...]],
    ) -> None:
        """Start with no function indexed."""
        self._index = index
        self._imported = imported
        self._known: dict[FunctionInfo, dict[str, Local]] = {}

    def of(self, function: FunctionInfo) -> dict[str, Local]:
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
        if function not in self._known:
            self._known[function] = self._bind(function)
        return self._known[function]

    def _bind(self, function: FunctionInfo) -> dict[str, Local]:
        """Index parameters and every binding in a function's own scope."""
        nodes = list(own_nodes(function.node.body))
        outer = _names_declared(nodes, (ast.Global, ast.Nonlocal))
        # A nested function that declares a name nonlocal can rebind it at any time.
        shared = _names_declared(ast.walk(function.node), (ast.Nonlocal,))
        bound: dict[str, Local] = {}
        for name, value in itertools.chain(
            self._parameters(function), self._bindings(function, nodes)
        ):
            bound[name] = Opaque() if name in bound or name in shared else value
        return {name: value for name, value in bound.items() if name not in outer}

    def _parameters(self, function: FunctionInfo) -> cabc.Iterator[tuple[str, Local]]:
        """Yield each parameter, of which only a method's receiver is known."""
        value = self._receiver(function) or Opaque()
        for node in ast.walk(function.node.args):
            if isinstance(node, ast.arg):
                yield node.arg, value
                value = Opaque()

    def _receiver(self, function: FunctionInfo) -> Ref | None:
        """Return what a method's first parameter holds."""
        if function.owner is None:
            return None
        cls = self._index.classes[function.owner]
        decorators = {
            node.id
            for node in function.node.decorator_list
            if isinstance(node, ast.Name)
        }
        if "staticmethod" in decorators:
            return None
        return cls if "classmethod" in decorators else InstanceRef(cls)

    def _bindings(
        self, function: FunctionInfo, nodes: list[ast.AST]
    ) -> cabc.Iterator[tuple[str, Local]]:
        """Yield each name bound in a function with the value it receives."""
        assignments = [found for node in nodes if (found := plain_assignment(node))]
        for target, value in assignments:
            yield target.id, value
        followed = {id(target) for target, _ in assignments}
        for node in nodes:
            if id(node) not in followed:
                yield from self._binding(node, function)

    def _binding(
        self, node: ast.AST, function: FunctionInfo
    ) -> cabc.Iterator[tuple[str, Local]]:
        """Yield the names bound by one import, definition or other node."""
        if isinstance(node, ast.Import):
            yield from self._plain_imports(node)
        elif isinstance(node, ast.ImportFrom):
            yield from self._from_imports(node, function)
        elif (name := bound_name(node)) is not None:
            yield name, self._defined(f"{function.name}.<locals>.{name}", node)

    def _defined(self, qualified: str, node: ast.AST) -> Ref:
        """Return a nested definition, or Opaque for any other binding."""
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            return self._index.functions[qualified]
        if isinstance(node, ast.ClassDef):
            return self._index.classes[qualified]
        return Opaque()

    def _plain_imports(self, node: ast.Import) -> cabc.Iterator[tuple[str, Local]]:
        """Yield the modules bound by ``import``, or their top-level package."""
        for alias in node.names:
            top_level = alias.name.partition(".")[0]
            bound = alias.name if alias.asname else top_level
            yield alias.asname or top_level, _only(self._imported(bound, None))

    def _from_imports(
        self, node: ast.ImportFrom, function: FunctionInfo
    ) -> cabc.Iterator[tuple[str, Local]]:
        """Yield the symbols bound by a function-level ``from`` import."""
        origin = resolve_import_from(
            function.module,
            is_package_init=function.source_path.name == "__init__.py",
            level=node.level,
            imported_module=node.module,
        )
        for alias in node.names:
            refs = self._imported(origin or "", alias.name)
            yield alias.asname or alias.name, _only(refs)


def _only(refs: tuple[Ref, ...]) -> Ref:
    """Return the sole reference, or Opaque when a branch decides between them."""
    return refs[0] if len(refs) == 1 else Opaque()


def _names_declared(
    nodes: cabc.Iterable[ast.AST], kinds: tuple[type[ast.Global | ast.Nonlocal], ...]
) -> set[str]:
    """Return the names that ``global`` or ``nonlocal`` statements list."""
    return {name for node in nodes if isinstance(node, kinds) for name in node.names}
