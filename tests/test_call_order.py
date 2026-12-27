"""Compare the merged order of base classes with Python's own.

The classes here are real ones, created only for the comparison, so Python
computes the expected order or refuses to.
"""

from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from hecate.call_order import merged
from hecate.call_refs import ExternalRef, Opaque, Ref

#: The bases of each class in turn, chosen from the ones before it.
_BASES = st.lists(st.lists(st.integers(0, 5), unique=True, max_size=3), max_size=6)


@given(hierarchy=_BASES)
@example(hierarchy=[[], [0], [0], [1, 2]])
@example(hierarchy=[[], [0], [0, 1]])
def test_order_matches_python(hierarchy: list[list[int]]) -> None:
    """Every class gets Python's order, or doubt where Python refuses."""
    classes: list[type] = []
    orders: list[list[Ref]] = []
    for position, wanted in enumerate(hierarchy):
        bases = [base for base in wanted if base < len(classes)]
        found = list(
            merged([*(orders[base] for base in bases), [orders[b][0] for b in bases]])
        )
        try:
            cls = type(f"c{position}", tuple(classes[base] for base in bases), {})
        except TypeError:
            assert found[-1] == Opaque(), f"{hierarchy}: Python refuses {bases}"
            return
        names: list[Ref] = [ExternalRef(item.__name__) for item in cls.__mro__[1:-1]]
        assert found == names, f"{hierarchy}: bases {bases}"
        classes.append(cls)
        orders.append([ExternalRef(cls.__name__), *names])
