"""What a called expression can turn out to name, and where it appears.

These are the answers that :mod:`hecate.call_resolution` gives. A scanned
function or class stands for itself, and the types here cover everything else.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from .call_index import ClassInfo, FunctionInfo

if typ.TYPE_CHECKING:
    import ast
    import collections.abc as cabc


@dc.dataclass(frozen=True, slots=True)
class ModuleRef:
    """A scanned package or module.

    Attributes
    ----------
    name : str
        The dotted module name.
    """

    name: str


@dc.dataclass(frozen=True, slots=True)
class ExternalRef:
    """A definition outside the scanned packages, or a literal.

    Attributes
    ----------
    name : str
        The dotted name, or the type of the literal.
    made : Made | None
        The ``functools.partial`` call that bound some of its arguments.
    """

    name: str
    made: Made | None = None


#: What a name holds if the branch that binds it did not run. Using it raises
#: ``NameError``, so it leads nowhere, unlike an ``Opaque`` value.
UNBOUND = ExternalRef("unbound name")
#: A number, a string or another constant, or what operators make of some.
LITERAL = ExternalRef("literal")
#: A list, tuple, set or dictionary, which can hold something scanned.
DISPLAY = ExternalRef("display")
#: What the name of ``functools.partial`` resolves to.
PARTIAL = (ExternalRef("functools.partial"),)


@dc.dataclass(frozen=True, slots=True)
class InstanceRef:
    """An instance of a scanned class.

    Attributes
    ----------
    cls : ClassInfo
        The class of the instance.
    """

    cls: ClassInfo


@dc.dataclass(frozen=True, slots=True)
class Made:
    """A call to something outside the scan, whose result is not identified.

    Attributes
    ----------
    maker : str
        The dotted name of the first callable outside the scan.
    call : ast.Call
        The call.
    scope : Scope
        The scope that evaluates it.
    inner : Made | None
        The ``functools.partial`` call whose result this one binds more of.
    """

    maker: str
    call: ast.Call
    scope: Scope
    inner: Made | None = None


@dc.dataclass(frozen=True, slots=True)
class Opaque:
    """A value the source does not identify.

    Attributes
    ----------
    attribute : str | None
        The method's name, when the value is a method of an unidentified
        object. It still limits which scanned functions the call could reach.
    made : Made | None
        The call to something outside the scan that gave the value, or gave the
        object that it belongs to, such as ``App()`` for ``app.command``.
    """

    attribute: str | None = None
    made: Made | None = None


#: The references that certainly lead to something in the scan.
SCANNED = (FunctionInfo, ClassInfo, InstanceRef)

type Ref = FunctionInfo | ClassInfo | ModuleRef | ExternalRef | InstanceRef | Opaque


@dc.dataclass(frozen=True, slots=True)
class Scope:
    """The module, and the function if any, in which an expression appears.

    Attributes
    ----------
    module : str
        The dotted module name.
    function : FunctionInfo | None
        The enclosing function, or ``None`` at module level.
    """

    module: str
    function: FunctionInfo | None = None


#: Follows an expression in a scope to everything that it may name.
type Resolve = cabc.Callable[[ast.expr, Scope], tuple[Ref, ...]]
