"""Explicit code assignments in source descriptions, never inferred from frequency.

Only delimited ``meaning: value`` / ``value = meaning`` entries are read. Prose,
substrings of another code, and a model's generated description are not definitions.
Unknown meanings count as defined codes; only explicit absence labels remain eligible
for a no-value proposal. Neither kind is automatically applied as a query rule.
"""

import re

_SEPARATORS = re.compile(r"[,;\n|]|\s+/\s+")
_ABSENCE = frozenset(
    {
        "값없음",
        "값이없음",
        "결측",
        "결측값",
        "미수집",
        "해당없음",
        "미입력",
        "missing",
        "missingvalue",
        "novalue",
        "notcollected",
        "notapplicable",
        "null",
        "欠損",
        "欠損値",
        "値なし",
        "未収集",
        "該当なし",
        "未入力",
    }
)


def _bare(value: str) -> str:
    return value.strip().strip("`'\"").strip()


def definitions(description: str, value: str) -> tuple[str, ...]:
    """The exact source entries assigning this value, in either direction."""
    found: list[str] = []
    for clause in _SEPARATORS.split(description):
        parts = re.split(r"\s*[:=\uFF1A]\s*", clause.strip(), maxsplit=1)
        if len(parts) != 2:
            continue
        left, right = map(_bare, parts)
        meaning = left if right == value else right if left == value else ""
        if meaning and meaning not in found:
            found.append(meaning)
    return tuple(found)


def defined_code(description: str, value: str) -> bool:
    """A source assignment that does not exclusively say absence.

    Conflicting assignments also block the automatic proposal: the source must be
    reviewed, rather than letting a frequency heuristic choose one meaning.
    """
    meanings = definitions(description, value)
    return bool(meanings) and any(
        re.sub(r"\s+", "", meaning).casefold() not in _ABSENCE for meaning in meanings
    )
