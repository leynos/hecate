"""Load the literal-import examples from the published users' guide.

The same strict parser serves CLI integration tests and BDD scenarios. A
missing or malformed fence fails the tests that load the examples.
"""

from __future__ import annotations

import re
from pathlib import Path

_GUIDE = Path(__file__).resolve().parents[2] / "docs" / "users-guide.md"
_MARKER = re.compile(r"<!-- tested-example: ([a-z0-9-]+) -->")
_FENCE = re.compile(r" {0,3}(?:```|~~~)")
_EXPECTED = {
    "literal-imports-toml": "toml",
    "literal-imports-python": "python",
}


def _marker(line: str) -> tuple[str, str]:
    """Validate a marker and return its identifier and fence language."""
    match = _MARKER.fullmatch(line)
    if match is None:
        msg = "Malformed tested-example marker"
        raise ValueError(msg)
    identifier = match.group(1)
    language = _EXPECTED.get(identifier)
    if language is None:
        msg = f"Unexpected example {identifier}"
        raise ValueError(msg)
    return identifier, language


def _closing_fence(lines: list[str], start: int) -> int:
    """Return the line that closes a block whose body begins at ``start``.

    The first fence after the opener must close the block. Skipping an opener
    would absorb a later example when this one has lost its closing fence.
    """
    fences = filter(_FENCE.match, lines[start:])
    if next(fences, None) != "```":
        msg = "Unterminated or empty example"
        raise ValueError(msg)
    return lines.index("```", start)


def _fenced_source(lines: list[str], index: int, language: str) -> tuple[str, int]:
    """Read one immediate fenced block and return its closing line."""
    if index == len(lines) or lines[index] != f"```{language}":
        msg = f"Missing {language} fence"
        raise ValueError(msg)
    end = _closing_fence(lines, index + 1)
    body = "\n".join(lines[index + 1 : end]).strip()
    if not body:
        msg = "Unterminated or empty example"
        raise ValueError(msg)
    return body + "\n", end


def _example_at(lines: list[str], index: int) -> tuple[str, str, int]:
    """Pair one marker with the following fence."""
    identifier, language = _marker(lines[index])
    source, end = _fenced_source(lines, index + 1, language)
    return identifier, source, end


def literal_examples(guide: Path = _GUIDE) -> dict[str, str]:
    """Return both marked examples or raise for any section syntax drift.

    Parameters
    ----------
    guide : Path
        The Markdown guide to read, which is the published users' guide by
        default.

    Returns
    -------
    dict[str, str]
        For example, ``literal-imports-python`` maps to its Python source.

    Raises
    ------
    ValueError
        If the section is missing or repeated, a marker is malformed or names
        an unexpected example, a fence is missing, unmarked, or unterminated,
        an example is empty, or an identifier is missing or duplicated.
    """
    lines = _section_lines(guide)
    examples: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("<!-- tested-example:"):
            identifier, source, index = _example_at(lines, index)
            _record_example(examples, identifier, source)
        elif _FENCE.match(line):
            msg = "Unmarked fence in literal-imports section"
            raise ValueError(msg)
        index += 1
    if examples.keys() != _EXPECTED.keys():
        msg = "Missing tested-example identifier"
        raise ValueError(msg)
    return examples


def _section_lines(guide: Path) -> list[str]:
    """Isolate one literal-import section from the published guide."""
    text = guide.read_text(encoding="utf-8")
    heading = "## Literal dynamic imports\n"
    if text.count(heading) != 1:
        msg = "Expected one literal-imports section"
        raise ValueError(msg)
    return text.split(heading, maxsplit=1)[1].split("\n## ", maxsplit=1)[0].splitlines()


def _record_example(examples: dict[str, str], identifier: str, source: str) -> None:
    """Reject duplicate names before the later block can replace the first."""
    if identifier in examples:
        msg = f"Duplicate example {identifier}"
        raise ValueError(msg)
    examples[identifier] = source
