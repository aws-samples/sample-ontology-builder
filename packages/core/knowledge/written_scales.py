"""Find a permutation of the scores in an explicitly written scale.

Only compare a complete assignment for the named field with the same labels
and same numbers. An unsupported expression, a different scale or a partial
list supplies no proof here. Never fill in a missing value from prose.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal

_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_LABEL = r"[\w-]+(?:[ \t]+[\w-]+)*"
_ASSIGN = re.compile(rf"({_LABEL})\s*=\s*({_NUMBER})")
_CASES = re.compile(r"\\begin\{cases\}(.*?)\\end\{cases\}", re.S)
_BRANCH = re.compile(rf"({_NUMBER})\s*&\s*\\text\{{\s*if\s*\}}\s*([\w.]+)\s*=\s*({_LABEL})")
_TERNARY = re.compile(rf"""([\w.]+)\s*==\s*(['"])({_LABEL})\2\s*\?\s*({_NUMBER})""")
_GROUP = re.compile(r"\(([^()]*)\)")
_SCALE = re.compile(r"[:(]([^\n{}:();]+)")
_PUNCTUATION = str.maketrans("\uff1a\uff08\uff09\uff1b\uff0c\uff1d\u2212", ":();,=-")


def _assignments(text: str, field: str) -> Iterator[list[tuple[str, str]]]:
    """Assignments in one list headed by the field, e.g. grade (A=3, B=2)."""
    for m in _SCALE.finditer(text):
        start = max(text.rfind(c, max(0, m.start() - 256), m.start()) for c in "\n;:(),")
        heading = text[max(start + 1, m.start() - 256) : m.start()]
        if field not in (n.casefold() for n in re.findall(r"[\w.]+", heading)):
            continue
        pairs = []
        for part in m[1].strip().removesuffix(".").removesuffix("。").split(","):
            pair = _ASSIGN.fullmatch(part.strip())
            if not pair:
                break
            pairs.append((pair[1], pair[2]))
        else:
            yield pairs


def _cases(text: str, field: str) -> Iterator[list[tuple[str, str]]]:
    """A whole piecewise table of numeric branches testing one field by equality."""
    for block in _CASES.finditer(text):
        pairs = []
        for branch in block[1].strip().removesuffix(r"\\").split(r"\\"):
            row = _BRANCH.fullmatch(branch.strip())
            if not row or row[2].casefold() != field:
                break
            pairs.append((row[3], row[1]))
        else:
            yield pairs


def _choices(text: str, field: str, labels: set[str]) -> Iterator[list[tuple[str, str]]]:
    """A parenthesized chain of equality choices ending in a numeric default."""
    for group in _GROUP.finditer(text):
        *arms, default = re.split(r"\s*:\s*", group[1].strip())
        if not arms or not re.fullmatch(_NUMBER, default):
            continue
        pairs = []
        for arm in arms:
            row = _TERNARY.fullmatch(arm)
            if not row or row[1].casefold() != field:
                break
            pairs.append((row[3], row[4]))
        else:
            yield pairs + [(label, default) for label in labels.difference(dict(pairs))]


def swapped(column: str, scores: Mapping[str, float], evidence: Sequence[str]) -> bool:
    """True only for a unique, explicit permutation of a field's scores."""
    if len(set(scores.values())) < 2:
        return False
    field = column.rpartition(".")[2].casefold()
    labels = set(scores)
    expected: dict[str, Decimal] | None = None
    for words in evidence:
        text = words.replace(r"\_", "_").translate(_PUNCTUATION)
        for blocks in (
            _assignments(text, field),
            _cases(text, field),
            _choices(text, field, labels),
        ):
            for pairs in blocks:
                if len(pairs) != len(labels) or set(dict(pairs)) != labels:
                    continue
                scale = {label: Decimal(value) for label, value in pairs}
                if expected is not None and expected != scale:
                    return False
                expected = scale
    if not expected:
        return False
    actual = {label: Decimal(str(number)) for label, number in scores.items()}
    return sorted(expected.values()) == sorted(actual.values()) and expected != actual
