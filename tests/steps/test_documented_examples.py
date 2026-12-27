"""Keep the literal-import guide's example markers executable and unique."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest

from .documented_examples import (
    LITERAL_IMPORTS,
    OBLIGATIONS,
    POLICY_ASSERTIONS,
    GuideSection,
    literal_examples,
    section_examples,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda text: text.replace(
                "<!-- tested-example: literal-imports-toml -->", ""
            ),
            "Unmarked fence",
        ),
        (
            lambda text: text.replace(
                "<!-- tested-example: literal-imports-python -->", ""
            ),
            "Unmarked fence",
        ),
        (
            lambda text: text.replace(
                "<!-- tested-example: literal-imports-python -->\n```python",
                "<!-- tested-example: literal-imports-toml -->\n```toml",
            ),
            "Duplicate example",
        ),
        (
            lambda text: text.replace(
                "<!-- tested-example: literal-imports-toml -->",
                "<!-- tested-example: ! -->",
            ),
            "Malformed",
        ),
        (lambda text: text.replace("```toml", "```text", 1), "Missing toml fence"),
        (lambda text: text.replace("```python", "```text", 1), "Missing python fence"),
        (
            lambda text: text.replace(
                '    return load("sample.adapters.db")\n```',
                '    return load("sample.adapters.db")',
                1,
            ),
            "Unterminated",
        ),
        (
            lambda text: text.replace(
                '    return load("sample.adapters.db")\n```',
                '    return load("sample.adapters.db")\n\n```text\nprose\n```',
                1,
            ),
            "Unterminated",
        ),
    ],
)
def test_invalid_example_section_fails(
    tmp_path: Path, mutate: cabc.Callable[[str], str], message: str
) -> None:
    """A malformed section must fail before its examples can be used."""
    guide = Path(__file__).resolve().parents[2] / "docs" / "users-guide.md"
    changed = tmp_path / "guide.md"
    changed.write_text(mutate(guide.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        literal_examples(changed)


@pytest.mark.parametrize("fence", ["~~~", "```", "~~~~", "````"])
@pytest.mark.parametrize("spaces", range(4))
@pytest.mark.parametrize(
    "section",
    [
        (LITERAL_IMPORTS, "## Policy assertions"),
        (POLICY_ASSERTIONS, "## Production obligations"),
        (OBLIGATIONS, "## Import outcome states"),
    ],
    ids=["literal-imports", "policy-assertions", "obligations"],
)
def test_unmarked_extra_fence_fails(
    tmp_path: Path,
    section: tuple[GuideSection, str],
    fence: str,
    spaces: int,
) -> None:
    """An extra example at a section's end must not bypass validation."""
    tested, heading = section
    guide = Path(__file__).resolve().parents[2] / "docs" / "users-guide.md"
    changed = tmp_path / "guide.md"
    delimiter = " " * spaces + fence
    block = f"{delimiter}python\nprint(42)\n{delimiter}\n\n"
    text = guide.read_text(encoding="utf-8")
    changed.write_text(text.replace(heading, block + heading, 1), encoding="utf-8")
    with pytest.raises(ValueError, match="Unmarked fence"):
        section_examples(tested, changed)
