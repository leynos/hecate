"""Contract: directive forms the suppression reader must recognise.

``test_reading_suppressions`` holds the ordinary shapes. The cases here are
the forms that share one comment token or one spelling with something else,
where a reader that stopped early would clear policy it never read:

- two ``ruff:`` directives in one comment, which the pinned binary applies
  together, so each needs its own codes and rationale;
- a spaced ``ruff :`` prefix, which the pinned binary ignores today but which
  the security-scope rule must still judge rather than skip;
- a ``noqa`` after a rationale, which Ruff reads as a live bare suppression
  whatever else the comment says, so the noqa reader runs first.

The module is separate from ``test_reading_suppressions`` because the two
together exceed the module-length cap; it imports the same reader and
judgement, so the fixtures feed the implementation the repository scan uses.
"""

from __future__ import annotations

from .convention import violations
from .reporting import reported
from .suppressions import NOQA, suppressions_in


class TestDirectivesSharingOneComment:
    """Ruff applies every directive in a token, so every one is read."""

    def test_two_directives_in_one_comment_are_judged_separately(self) -> None:
        """Measured on 0.17.3, both suppress, so both records are judged.

        A reader that stopped at the first would let the second's missing
        rationale ride on the first's reason.
        """
        source = (
            "x = 1  # ruff: ignore[S404]  # Runs a literal command."
            "  # ruff: ignore[F401]\n"
        )
        first, second = suppressions_in(source)
        assert (first.codes, first.reason) == (("S404",), "Runs a literal command."), (
            "the first rationale absorbed the second directive, so the reason "
            "recorded for S404 is the other decision's text"
        )
        assert (second.codes, second.reason) == (("F401",), ""), (
            "the second directive was not read on its own, so its missing "
            "rationale would pass unexamined"
        )
        assert violations((first, second)), (
            "the second directive names no rationale, so the convention must "
            "report it rather than let it ride on the first's reason"
        )

    def test_two_bare_directives_each_report_a_missing_rationale(self) -> None:
        """Both directives are live, so both missing reasons are reported.

        The second can follow the first with no prose between them; the reader
        must not absorb it into the first's rationale.
        """
        source = "x = 1  # ruff: ignore[S404]  # ruff: ignore[F401]\n"
        first, second = suppressions_in(source)
        assert (first.codes, first.reason) == (("S404",), ""), (
            "the first directive's rationale is the second directive's text, "
            "so the reader stopped at the first decision"
        )
        assert (second.codes, second.reason) == (("F401",), ""), (
            "the second bare directive was not read, so its missing rationale "
            "would pass unexamined"
        )
        messages = violations((first, second))
        assert sum("no rationale" in message for message in messages) == 2, (
            "each bare directive needs its own missing-rationale message; "
            f"the convention reported {messages}"
        )

    def test_a_noqa_after_a_rationale_is_still_a_bare_noqa(self) -> None:
        """Ruff reads ``noqa`` after any ``#`` in the comment.

        A token that mentions one therefore carries a live bare suppression
        whatever else it says; reading only the directive would hide it.
        """
        source = "x = 1  # ruff: ignore[S404]  # see # noqa for context\n"
        assert any(record.form == NOQA for record in suppressions_in(source)), (
            "a noqa after a directive and its rationale was not recorded, so "
            "a live bare suppression would go unreported"
        )


class TestPrefixSpelling:
    """A directive that looks like policy is judged, not skipped."""

    def test_a_spaced_prefix_reaches_the_security_scope_rule(self) -> None:
        """Whitespace before the colon must not hide a file-wide suppression.

        The pinned binary does not honour the spaced spelling today, but the
        grammar is Ruff's to change; reading it keeps the directive inside the
        rule either way.
        """
        messages = reported("x = 1  # ruff : file-ignore[S603]  # Whole module.\n")
        assert messages, (
            "a spaced file-wide security suppression was accepted, so a "
            "directive Ruff may one day honour would bypass the scope rule"
        )
