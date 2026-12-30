"""What may be said of a result beyond its rows, computed from them and never by a model.

A model describing 81 rows called the second highest one the highest, and counted the rows
above the average by itself (2026-12-03). What a description may add to a result is computed
here from every row it holds and handed to the writer beside them: each numeric column's
highest and lowest with the rows that hold it (a tie said as one, the empty cells counted),
and how many rows each value of a short column has. The same facts are what the words written
are held to (said_figures).

A sum or an average of a column is not among them: whether the rows add up is the measure's
to say, not the numbers' (averages do not, nor do distinct counts), so a total asked for is
computed by the engine.
"""

from collections import Counter
from collections.abc import Collection, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from core.query.readings import display_text

# The rows of a tie said by name, and the values a short column may have to be counted by.
NAMED = 5
VALUES = 12
# Between the values that name one row together (a month and a store).
JOINED = " · "


def number(value: Any) -> Decimal | None:
    """The number a cell holds, or None: an empty cell, a truth value or other text."""
    if value is None or isinstance(value, bool):
        return None
    try:
        found = Decimal(str(value).strip())
    except InvalidOperation, ValueError:
        return None
    return found if found.is_finite() else None


def empty(value: Any) -> bool:
    return value is None or not str(value).strip()


def numeric_columns(width: int, rows: Sequence[Sequence[Any]]) -> list[int]:
    """The columns holding numbers: every cell a number or empty, one a number at least."""
    found = []
    for i in range(width):
        cells = [r[i] if i < len(r) else None for r in rows]
        if any(number(c) is not None for c in cells) and all(
            empty(c) or number(c) is not None for c in cells
        ):
            found.append(i)
    return found


def naming_columns(
    width: int, rows: Sequence[Sequence[Any]], numeric: Collection[int]
) -> list[int]:
    """The columns that name a row: the first that hold text, as many as tell the rows
    apart (a month alone names no row of a result by month and store); all of them when
    none do."""
    named: list[int] = []
    for i in (i for i in range(width) if i not in numeric):
        named.append(i)
        if len({tuple(_cell(r, k) for k in named) for r in rows}) == len(rows):
            break
    return named


def _cell(row: Sequence[Any], index: int) -> str:
    value = row[index] if index < len(row) else None
    return "" if value is None else str(value)


def row_name(row: Sequence[Any], named: Sequence[int]) -> str | None:
    said = [_cell(row, i) for i in named]
    return JOINED.join(s for s in said if s)[:200] or None


def column_extremes(
    columns: Sequence[Any],
    rows: Sequence[Sequence[Any]],
    shares: Collection[int] = frozenset(),
    dollars: Collection[int] = frozenset(),
    points: Collection[int] = frozenset(),
) -> list[dict[str, Any]]:
    """Each numeric column's highest and lowest value and the row holding each, a share's
    said as a percentage, as its rows are (`shares`). A value several rows share says how
    many and names them (`highest_tied`); a column with empty cells says how many (`empty`).
    A column every row holds the same value in has no highest row."""

    def shown(value: Any, index: int) -> str:
        if index in points:
            return display_text(str(value), "percentage_points")
        return display_text(
            str(value), "percent" if index in shares else "usd" if index in dollars else ""
        )

    if not rows:
        return []
    numeric = numeric_columns(len(columns), rows)
    named = naming_columns(len(columns), rows, numeric)
    found: list[dict[str, Any]] = []
    for i in numeric[:40]:
        held = {k: n for k, r in enumerate(rows) if i < len(r) and (n := number(r[i])) is not None}
        high, low = max(held.values()), min(held.values())
        if high == low and len(rows) > 1:
            continue
        said: dict[str, Any] = {"column": str(columns[i])[:200]}
        for side, value in (("highest", high), ("lowest", low)):
            holding = [k for k, n in held.items() if n == value]
            said[side] = shown(rows[holding[0]][i], i)
            said[f"{side}_row"] = row_name(rows[holding[0]], named)
            if len(holding) > 1:
                said[f"{side}_tied"] = {
                    "rows": len(holding),
                    "named": [row_name(rows[k], named) for k in holding[:NAMED]],
                }
        said["rows"] = len(rows)
        if len(held) < len(rows):
            said["empty"] = len(rows) - len(held)
        found.append(said)
    return found


def value_counts(columns: Sequence[Any], rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """How many rows each value has, of each column of few values that names no row: what
    "40 above, 41 below" is said from. The cells left empty are counted apart."""
    numeric = numeric_columns(len(columns), rows)
    named = naming_columns(len(columns), rows, numeric)
    found: list[dict[str, Any]] = []
    for i in range(len(columns)):
        if i in numeric or i in named:
            continue
        counts = Counter(_cell(r, i) for r in rows)
        blank = counts.pop("", 0)
        if not 2 <= len(counts) + bool(blank) <= VALUES or len(counts) == len(rows):
            continue
        found.append(
            {
                "column": str(columns[i])[:200],
                "counts": {value[:200]: n for value, n in counts.most_common()},
                **({"empty": blank} if blank else {}),
            }
        )
    return found[:10]
