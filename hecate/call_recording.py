"""Record what one walk finds at its current position.

The position is the set of undecided branches around the code, and whether
everything that led there is settled. Both apply to every site recorded inside
the block that set them.
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses as dc
import typing as typ

from .call_index import ClassInfo, FunctionInfo
from .call_protocols import special_methods
from .call_refs import InstanceRef, Opaque
from .call_sites import EXIT_USES, LATER_USES, CallSite, Reach, Use

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .call_refs import Ref
    from .call_resolution import Resolver
    from .obligations import Branch


class SiteRecorder:
    """Turn resolved callees into call sites at the current position.

    Parameters
    ----------
    resolver : Resolver
        The resolver that built the references.

    Attributes
    ----------
    sites : list[CallSite]
        The sites recorded so far.
    reach
        How surely control gets to the current position.
    """

    def __init__(self, resolver: Resolver) -> None:
        """Start with no site, outside any branch."""
        self._resolver = resolver
        self._branches: tuple[Branch, ...] = ()
        self._is_certain = True
        self.reach = Reach.YES
        self.sites: list[CallSite] = []
        self._texts: dict[ast.expr, str] = {}

    @contextlib.contextmanager
    def branch(self, branch: Branch) -> cabc.Iterator[None]:
        """Attach a condition to every site inside the block.

        Parameters
        ----------
        branch : Branch
            The condition that encloses the block.

        Yields
        ------
        None
            Nothing. The condition applies until the block ends.
        """
        outer = self._branches
        self._branches = (*outer, branch)
        try:
            yield
        finally:
            self._branches = outer

    @contextlib.contextmanager
    def certainty(self, *, is_settled: bool) -> cabc.Iterator[None]:
        """Lower the certainty of every site inside the block, if unsettled.

        Parameters
        ----------
        is_settled : bool
            Whether control certainly gets to the block.

        Yields
        ------
        None
            Nothing. The certainty applies until the block ends.
        """
        outer = self._is_certain
        self._is_certain = outer and is_settled
        try:
            yield
        finally:
            self._is_certain = outer

    def record(
        self, refs: tuple[Ref, ...], use: Use, node: ast.expr, *, is_settled: bool
    ) -> CallSite | None:
        """Add a site for each definition a callee may be.

        Parameters
        ----------
        refs : tuple[Ref, ...]
            Each definition that the callee may be.
        use : Use
            What the function does with the callee.
        node : ast.expr
            The expression to report.
        is_settled : bool
            Whether the names that identify the callee are settled.

        Returns
        -------
        CallSite | None
            The site, if the callee is a single known definition.
        """
        count = len(self.sites)
        with self.certainty(is_settled=is_settled and len(refs) == 1):
            for ref in refs:
                match ref:
                    case FunctionInfo():
                        self.append(ref, use, node)
                    case ClassInfo():
                        self._append_replaced(ref, special_methods(use), node)
                        self.append(ref, use, node)
                    case InstanceRef(cls=cls):
                        self._append_replaced(cls, ("__call__",), node)
                        method = self._resolver.hierarchy.method(cls, "__call__")
                        if method is not None:
                            with self.certainty(is_settled=method.is_settled):
                                self.append(method.function, use, node)
                    case Opaque(attribute=attribute):
                        self._append_opaque(attribute, use, node)
        is_known = len(refs) == 1 and not isinstance(refs[0], Opaque)
        return self.sites[-1] if is_known and len(self.sites) > count else None

    def _append_replaced(
        self, cls: ClassInfo, names: tuple[str, ...], node: ast.expr
    ) -> None:
        """Add an unidentified callee if a special method may be one."""
        hierarchy = self._resolver.hierarchy
        if any(hierarchy.is_replaced(cls, name) for name in names):
            with self.certainty(is_settled=False):
                self.append(None, Use.CALL, node)

    def _append_opaque(self, attribute: str | None, use: Use, node: ast.expr) -> None:
        """Add every scanned function an unidentified callee could reach."""
        index = self._resolver.index
        with self.certainty(is_settled=False):
            if attribute is None or attribute in index.fields:
                self.append(None, use, node)
                return
            for candidate in index.by_name.get(attribute, ()):
                self.append(candidate, use, node)
            # The method may also be one that a scanned class inherits from a
            # class outside the scan, as when Thread.start() calls run().
            for hook in self._resolver.hierarchy.hooks:
                self.append(hook, Use.REFER, node)

    def mention(
        self, refs: cabc.Iterable[Ref], use: Use, node: ast.Name | ast.Attribute
    ) -> None:
        """Add what a value may be when no single call explains it.

        Parameters
        ----------
        refs : cabc.Iterable[Ref]
            Everything that the value may be.
        use : Use
            What the function does with the value.
        node : ast.Name | ast.Attribute
            The expression to report.
        """
        with self.certainty(is_settled=False):
            for ref in refs:
                if isinstance(ref, FunctionInfo | ClassInfo):
                    self.append(ref, Use.REFER, node)
                elif isinstance(ref, InstanceRef) and use in EXIT_USES:
                    self.append(ref.cls, use, node)

    def append(
        self, callee: FunctionInfo | ClassInfo | None, use: Use, node: ast.expr
    ) -> None:
        """Add one site at the current position, if control can get there.

        Parameters
        ----------
        callee : FunctionInfo | ClassInfo | None
            The definition, or ``None`` when it could be any function.
        use : Use
            What the function does with the callee.
        node : ast.expr
            The expression to report.
        """
        if self.reach is Reach.NO:
            return
        self.sites.append(
            CallSite(
                callee=callee,
                use=use,
                line=node.lineno,
                is_certain=self._is_certain and self.reach is Reach.YES,
                branches=self._branches,
                expression=self._text(node),
            )
        )

    def _text(self, node: ast.expr) -> str:
        """Return the source of a callee, however many sites it adds."""
        if node not in self._texts:
            shown = node.func if isinstance(node, ast.Call) else node
            self._texts[node] = ast.unparse(shown)
        return self._texts[node]

    def leave(self, entered: CallSite, *, is_settled: bool) -> CallSite | None:
        """Add the use that runs the rest of a callee, if control gets there.

        Parameters
        ----------
        entered : CallSite
            The site that entered the context manager or began the iteration.
        is_settled : bool
            Whether the rest of the callee certainly runs.

        Returns
        -------
        CallSite | None
            The later use, or ``None`` when control never gets to it.
        """
        if self.reach is Reach.NO:
            return None
        is_reached = is_settled and self.reach is Reach.YES
        left = dc.replace(
            entered,
            use=LATER_USES[entered.use],
            is_certain=entered.is_certain and is_reached,
        )
        self.sites.append(left)
        return left
