"""Explicit code assignments in source descriptions, never inferred from frequency.

Only delimited ``meaning: value`` / ``value = meaning`` entries are read. Prose,
substrings of another code, and a model's generated description are not definitions.
Unclassified assignments are retained conservatively during candidate discovery.
This parser never confirms a normal code or an execution rule; value_semantics
separates these extracted claims from scoped approvals.
"""

import re
import unicodedata
from collections.abc import Iterator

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


def _word(char: str) -> bool:
    return char == "_" or char.isalnum() or unicodedata.category(char).startswith("M")


def _syntax(text: str) -> Iterator[tuple[int, str]]:
    """Structural characters outside quoted literals (including quoted parentheses)."""
    i = 0
    while i < len(text):
        char = text[i]
        # A possessive/contraction is prose, not the start of a code literal.
        apostrophe = char == "'" and i > 0 and _word(text[i - 1])
        if char in "`'\"" and not apostrophe:
            end = text.find(char, i + 1)
            while end >= 0 and (
                text[end - 1] == "\\"
                or (
                    char == "'"
                    and end + 1 < len(text)
                    and _word(text[end - 1])
                    and _word(text[end + 1])
                )
            ):
                end = text.find(char, end + 1)
            if end >= 0:
                i = end + 1
                continue
        yield i, char
        i += 1


def _definition_texts(text: str) -> list[str]:
    """Unwrap balanced definition groups; retain parentheses belonging to a label/code."""
    endings = {"(": ")", "[": "]", "{": "}", "\uff08": "\uff09"}
    stack: list[tuple[int, str]] = []
    parts, surrounding, at = [], [], 0
    for i, char in _syntax(text):
        if char in endings:
            stack.append((i, char))
        elif stack and char == endings[stack[-1][1]]:
            start, _ = stack.pop()
            inner = text[start + 1 : i]
            if not stack and any(c in ":=\uff1a" for _, c in _syntax(inner)):
                parts.extend(_definition_texts(inner))
                surrounding.append(text[at:start])
                at = i + 1
    surrounding.append(text[at:])
    return [*parts, ",".join(surrounding)]


def assignments(description: str) -> list[tuple[str, str]]:
    """Delimited assignments with explanatory container prefixes kept out of the pair."""
    found = []
    for text in _definition_texts(description):
        # Separators inside a quoted code (such as "N/A" or "a,b") are literal.
        boundaries = {i for i, _ in _syntax(text)}
        start = 0
        clauses = []
        for match in _SEPARATORS.finditer(text):
            if match.start() in boundaries:
                clauses.append(text[start : match.start()])
                start = match.end()
        clauses.append(text[start:])
        for clause in clauses:
            at = next((i for i, c in _syntax(clause) if c in ":=\uff1a"), None)
            if at is None:
                continue
            left, right = clause[:at].strip(), clause[at + 1 :].strip()
            if left and right:
                found.append((_bare(left), _bare(right)))
    return found


def definitions(description: str, value: str) -> tuple[str, ...]:
    """The exact source entries assigning this value, in either direction."""
    found: list[str] = []
    for left, right in assignments(description):
        meaning = left if right == value else right if left == value else ""
        if meaning and meaning not in found:
            found.append(meaning)
    return tuple(found)


def defined_values(description: str) -> frozenset[str]:
    """Potential code literals from either orientation, even if a sample missed them.

    The join measurement retains their actual rows conservatively; these tokens are
    not inserted into the column's observed values.
    """
    values = {value for pair in assignments(description) for value in pair}
    return frozenset(value for value in values if defined_code(description, value))


def defined_code(description: str, value: str) -> bool:
    """A source assignment that does not exclusively say absence.

    Conflicting assignments also block the automatic proposal: the source must be
    reviewed, rather than letting a frequency heuristic choose one meaning.
    """
    meanings = definitions(description, value)
    return bool(meanings) and any(
        re.sub(r"\s+", "", meaning).casefold() not in _ABSENCE for meaning in meanings
    )
