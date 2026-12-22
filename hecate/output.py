"""Text and JSON output rendering."""

from __future__ import annotations

import json
import typing as typ

from .checker import ArchitectureCheckResult
from .obligation_report import obligation_record, render_obligation
from .policy_report import PolicySource, assertion_record, render_assertion

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class _Record(typ.Protocol):
    """A diagnostic with a JSON form."""

    def to_dict(self) -> cabc.Mapping[str, object]:
        """Return the JSON-safe mapping."""
        ...


class RenderOptions(typ.TypedDict, total=False):
    """Keyword options both renderers share.

    The options stay keywords rather than becoming one positional bundle:
    callers already pass them by name, and ``Unpack`` keeps that surface while
    documenting the accepted set in one place. The defaults differ per
    renderer, so each one reads its own option with its own fallback. Options
    that only one renderer understands belong in that renderer's own
    ``TypedDict`` rather than here, so the runtime and static surfaces agree
    about which call is valid.
    """

    show_ignored: bool
    show_coverage: bool
    show_evidence: bool
    passed: bool | None


class JsonRenderOptions(RenderOptions, total=False):
    """Keyword options that only the JSON renderer accepts.

    Text output always shows unclassified-module diagnostics, so a text caller
    has no such control; accepting the keyword there would silently do
    nothing. Splitting the option sets keeps the shared surface honest and
    lets the runtime refusal below name the smaller set each renderer defines.
    """

    include_unclassified: bool


def _reject_unknown_options(
    options: cabc.Mapping[str, object],
    accepted: type[RenderOptions],
) -> None:
    """Refuse a keyword the calling renderer does not define.

    ``**options`` accepts any keyword at runtime, so without this check a
    misspelled option would be silently ignored rather than raising the
    ``TypeError`` the previous named parameters produced. A caller passing
    ``show_coverge=True`` would then get default output and believe it. The
    same refusal covers an option another renderer owns: ``render_text``
    ignores ``include_unclassified``, so accepting it would promise a control
    the text format does not have.
    """
    unknown = sorted(set(options) - set(accepted.__annotations__))
    if unknown:
        msg = f"unexpected keyword argument(s): {', '.join(unknown)}"
        raise TypeError(msg)


def render_text(
    result: ArchitectureCheckResult,
    **options: typ.Unpack[RenderOptions],
) -> str:
    """Render deterministic plain text for CI and snapshots.

    Violations, error-severity coverage findings, failed policy assertions,
    unmet or undecided obligations, and warning-level edges are always shown,
    because each either changes the exit code or is something the policy wants
    kept visible while it migrates.
    Warning coverage findings stay behind ``--show-coverage`` so that
    non-strict runs keep their existing output shape.

    Unclassified-module diagnostics are the exception: a mode that was asked
    for by configuration is always shown. ``warn`` and ``error`` both exist to
    make a policy coverage gap visible, so a mode that reported nothing until a
    flag was passed would defeat the setting. Under ``ignore`` there is nothing
    to show and the default output is unchanged.

    ``passed`` is the command outcome, decided by the caller from the same
    policy that produces the exit code. A caller that supplies it states the
    outcome explicitly; a caller that omits it gets the architecture result's
    own outcome, which is the right answer when no enforcement policy is in
    force. A pass claim the result contradicts raises :class:`ValueError`
    rather than rendering output that disagrees with its own diagnostics.

    ``include_unclassified`` belongs to :func:`render_json`; text output always
    shows unclassified diagnostics, so this function refuses the keyword
    instead of accepting a control it cannot honour.

    Parameters
    ----------
    result : ArchitectureCheckResult
        The check result to render.
    **options : Unpack[RenderOptions]
        Keyword options, each optional. ``show_ignored`` (default ``False``)
        also renders ignored imports; ``show_coverage`` (default ``False``)
        also renders coverage entries that do not already fail the check;
        ``show_evidence`` (default ``False``) also renders the path found for
        each satisfied obligation; and ``passed`` (default ``None``) states
        the command outcome, leaving the architecture result's own outcome to
        govern when omitted.

    Returns
    -------
    str
        The whole text document, newline-terminated.

    Raises
    ------
    TypeError
        If a keyword is not one this renderer accepts.
    ValueError
        If ``passed=True`` contradicts a result that did not pass.
    """
    _reject_unknown_options(options, RenderOptions)
    lines = [*_always_rendered_lines(result)]
    if options.get("show_ignored"):
        lines.extend(ignored.render() for ignored in result.ignored)
    if options.get("show_coverage"):
        lines.extend(_coverage_warning_lines(result))
    if options.get("show_evidence"):
        lines.extend(
            render_obligation(item, _policy_source(result))
            for item in result.obligations
            if item.is_evidenced
        )
    outcome = _resolve_outcome(result, passed=options.get("passed"))
    return "\n".join(_with_pass_notice(lines, ok=outcome)) + "\n"


def _resolve_outcome(result: ArchitectureCheckResult, *, passed: bool | None) -> bool:
    """Return the command outcome, refusing a contradicted pass claim.

    ``None`` means the caller states no command policy, so the architecture
    result's own outcome governs. An explicit ``True`` must agree with it: the
    command outcome can differ from ``ok`` by failing a passing result under
    ``--fail-on-warnings``, never by passing one that has violations or
    error-severity diagnostics.
    """
    if passed is None:
        return result.ok
    if passed and not result.ok:
        msg = (
            "passed=True contradicts an architecture result that did not pass; "
            "render the result's own outcome instead"
        )
        raise ValueError(msg)
    return passed


def _always_rendered_lines(result: ArchitectureCheckResult) -> cabc.Iterator[str]:
    """Yield the diagnostics every text run reports, whatever the flags.

    Each either changes the exit code or is something the policy asked to keep
    visible, so none of them may depend on a display option.
    """
    yield from (violation.render() for violation in result.violations)
    yield from (failure.render() for failure in result.coverage_failures)
    yield from (diagnostic.render() for diagnostic in result.unclassified_modules)
    yield from (
        render_assertion(item, _policy_source(result))
        for item in result.assertions
        if item.is_failure
    )
    yield from (
        render_obligation(item, _policy_source(result))
        for item in result.obligations
        if not item.is_evidenced
    )
    yield from (warning.render() for warning in result.warnings)


def _policy_source(result: ArchitectureCheckResult) -> PolicySource:
    """Return where the checked policy was written."""
    return PolicySource(result.config_path, result.policy_keys)


def _coverage_warning_lines(result: ArchitectureCheckResult) -> cabc.Iterator[str]:
    """Yield rendered coverage entries that do not already fail the check."""
    return (
        diagnostic.render()
        for diagnostic in result.coverage
        if not diagnostic.is_failure
    )


def _with_pass_notice(lines: list[str], *, ok: bool) -> list[str]:
    """Return ``lines`` prefixed with the pass notice when the check passed.

    The notice leads the output so a passing run is the first thing a reader
    or a snapshot sees, rather than trailing a list of diagnostics.
    """
    if not ok:
        return lines
    return ["hecate: architecture check passed", *lines]


def render_json(
    result: ArchitectureCheckResult,
    **options: typ.Unpack[JsonRenderOptions],
) -> str:
    """Render deterministic JSON output.

    The ``warnings`` list is always present, even when empty: warning-level
    edges are visible in every run by design, so a consumer can read the key
    unconditionally rather than inferring its absence from the flags.

    ``include_unclassified`` follows the ``show_ignored`` pattern: the section
    is present, and empty, whenever the mode can produce entries, so a consumer
    reads an empty array as "evaluated and fully classified" rather than as
    "not reported". Under ``ignore`` the section is absent entirely and the
    default payload is unchanged.

    The ``assertions`` section is present whenever the configuration declares
    an assertion, and lists passing and failing results in declared order.
    ``obligations`` follows the same rule and always carries the paths found.

    ``ok`` reports the architecture result and deliberately ignores warnings,
    so it cannot double as the command outcome once ``--fail-on-warnings`` can
    fail a run it calls ``ok``. ``status`` carries the command outcome from
    ``passed`` instead, which keeps the existing ``ok`` meaning intact for
    current consumers. Omitting ``passed`` states no command policy, so
    ``status`` falls back to the architecture outcome; a pass claim the result
    contradicts raises :class:`ValueError`.

    Parameters
    ----------
    result : ArchitectureCheckResult
        The check result to serialize.
    **options : Unpack[JsonRenderOptions]
        Keyword options, each optional. ``show_ignored`` (default ``False``)
        adds the ``ignored`` section; ``show_coverage`` (default ``True``)
        adds the ``coverage`` section; ``include_unclassified`` (default
        ``False``) adds the ``unclassified_modules`` section; and ``passed``
        (default ``None``) states the command outcome recorded in ``status``,
        leaving the architecture outcome to govern when omitted.

    Returns
    -------
    str
        The JSON document, indented, key-sorted, and newline-terminated.

    Raises
    ------
    TypeError
        If a keyword is not one this renderer accepts.
    ValueError
        If ``passed=True`` contradicts a result that did not pass.
    """
    _reject_unknown_options(options, JsonRenderOptions)
    passed = options.get("passed")
    payload: dict[str, object] = {
        "ok": result.ok,
        "status": "passed" if _resolve_outcome(result, passed=passed) else "failed",
        "violations": [violation.to_dict() for violation in result.violations],
        "warnings": [warning.to_dict() for warning in result.warnings],
    }
    payload.update(
        _optional_json_sections(
            result,
            show_ignored=options.get("show_ignored", False),
            show_coverage=options.get("show_coverage", True),
            include_unclassified=options.get("include_unclassified", False),
        )
    )
    return f"{json.dumps(payload, indent=2, sort_keys=True)}\n"


def _optional_json_sections(
    result: ArchitectureCheckResult,
    *,
    show_ignored: bool,
    show_coverage: bool,
    include_unclassified: bool,
) -> dict[str, object]:
    """Return the JSON sections this run was asked to report.

    An omitted key and an empty list make different claims, so a suppressed
    section is left out entirely rather than serialized empty.
    """
    # A project without assertions or obligations keeps its previous payload.
    # With them, passing records show that each was evaluated.
    diagnostics: dict[str, tuple[bool, cabc.Iterable[_Record]]] = {
        "coverage": (show_coverage, result.coverage),
        "ignored": (show_ignored, result.ignored),
        "unclassified_modules": (include_unclassified, result.unclassified_modules),
    }
    sections: dict[str, object] = {
        name: [record.to_dict() for record in records]
        for name, (is_reported, records) in diagnostics.items()
        if is_reported
    }
    if result.assertions:
        sections["assertions"] = [
            assertion_record(item, _policy_source(result)) for item in result.assertions
        ]
    if result.obligations:
        sections["obligations"] = [
            obligation_record(item, _policy_source(result))
            for item in result.obligations
        ]
    return sections
