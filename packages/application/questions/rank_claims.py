"""An answer's claims of a highest or a lowest, checked against the rows the data engine
returned (2026-12-03: a reply listing 81 traders' averages called TR81713 "highest, 0.6071"
while the rows held TR52729 at 0.6540; the rows were whole, the sentence was wrong).

Checked by code, never by another model: a sentence saying highest (최고, 最高, ...) or
lowest beside a number found in a numeric column of a result is held when that number is
the column's largest (smallest) value, as the sentence rounds it. A number found in no
column, or in several, is no claim this can read and is left alone.
"""

import json
import re
from collections.abc import Iterable
from contextlib import suppress
from decimal import Decimal, InvalidOperation
from typing import Any

_HIGH = re.compile(
    r"최고|최대|가장\s*(높|크|많)|1위|highest|largest|maximum|\bmost\b|\btop\b|最高|最大|最も(高|大|多)",
    re.IGNORECASE,
)
_LOW = re.compile(
    r"최저|최소|가장\s*(낮|작|적)|lowest|smallest|minimum|\bleast\b|最低|最小|最も(低|小|少)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?(?![\w.])")
_SENTENCES = re.compile(r"(?<=[.!?。])\s+|\n+")


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).replace(",", "").strip())
    except InvalidOperation, ValueError:
        return None


def tables(found: Any) -> list[tuple[list[str], list[list[Any]]]]:
    """Every result table (a mapping with `columns` and `rows`) in `found`, however deep:
    the turn's tool results as they came."""
    out: list[tuple[list[str], list[list[Any]]]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            columns, rows = value.get("columns"), value.get("rows")
            if (
                isinstance(columns, list)
                and isinstance(rows, list)
                and rows
                and all(isinstance(r, list) for r in rows)
            ):
                out.append(([str(c) for c in columns], rows))
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str) and value[:1] in "{[":
            with suppress(ValueError):
                walk(json.loads(value))

    walk(found)
    return out


def _columns(
    results: Iterable[tuple[list[str], list[list[Any]]]],
) -> list[tuple[str, list[Decimal], list[list[Any]]]]:
    found = []
    for columns, rows in results:
        for i, name in enumerate(columns):
            values = [_decimal(r[i]) if i < len(r) else None for r in rows]
            if values and all(v is not None for v in values):
                found.append((name, [v for v in values if v is not None], rows))
    return found


def _rounds_to(value: Decimal, said: Decimal) -> bool:
    places = max(-said.as_tuple().exponent, 0) if isinstance(said.as_tuple().exponent, int) else 0
    step = Decimal(1).scaleb(-places)
    return abs(value - said) <= step / 2


def false_claims(
    text: str, results: Iterable[tuple[list[str], list[list[Any]]]]
) -> list[dict[str, str]]:
    """The sentences of `text` calling a number the highest or the lowest of a result
    column that holds a larger (smaller) one: each with the column and its true extreme."""
    numeric = _columns(results)
    wrong = []
    for sentence in _SENTENCES.split(text):
        high, low = bool(_HIGH.search(sentence)), bool(_LOW.search(sentence))
        if high == low:  # neither, or both (a range "from the lowest .. to the highest")
            continue
        for raw in _NUMBER.findall(sentence):
            said = _decimal(raw)
            if said is None:
                continue
            holding = [c for c in numeric if any(_rounds_to(v, said) for v in c[1])]
            if len(holding) != 1:
                continue
            name, values, rows = holding[0]
            extreme = max(values) if high else min(values)
            if not _rounds_to(extreme, said):
                at = values.index(extreme)
                wrong.append(
                    {
                        "sentence": sentence.strip()[:300],
                        "column": name,
                        "said": raw,
                        "highest" if high else "lowest": str(extreme),
                        "row": json.dumps(rows[at], ensure_ascii=False, default=str)[:200],
                    }
                )
    return wrong
