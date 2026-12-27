"""What tells the values of a code apart where nobody said what they mean: which columns the rows
of each leave empty, and which they never do.

A code's values are often names to those who chose them only ("R", "T"), with no code table, no
comment and no document to say which is which. Their rows do say it: those of one always hold a
hall and an auctioneer, those of the other never. A document that says of a sale online that it has
no hall then says which of the two is that, to a reader who is shown both (intent.catalog,
`in_rows_of_each_value`). It stays what was counted of the data, never a meaning of the value.

Counted over the whole pinned partition, in one query a table (`fills_sql`): of its columns of few
values (`code_columns`), against those that hold a value in some of its rows only
(`partly_filled`). A column is told of a code where the code's values differ in it: the rows of one
value never hold it, and nearly all rows of another do. One of a value is said only where it would
hardly come about in as many rows were the two unrelated (`_unlikely`), so that a value of a few
rows says nothing of a column that is mostly empty anyway.
"""

from collections.abc import Mapping, Sequence

from core.analysis.profile import (
    MAX_VALUE_LENGTH,
    TableProfile,
    ValueFill,
    column_text,
    few,
    ident,
    literal,
)
from core.sources.catalog import Table

# A code of more values than these is a list of things (countries, products): its values are
# not told apart by what their rows hold, but by what they name.
MOST_VALUES = 12
# The codes and the partly filled columns of one table read, in the table's order.
MOST_CODES = 20
MOST_COLUMNS = 60
# What is read of a table for it at most: the columns' bytes in the pinned partition where its
# format keeps them apart, the whole partition's where it does not.
MOST_BYTES = 10 * 1024**3
# A value on fewer rows than these is told by none of them.
LEAST_ROWS = 5
# How likely at most, were the code and the column unrelated, that as many rows of one value would
# all hold the column, or none.
BY_CHANCE = 0.0001
# The share of one value's rows that hold the column, where those of another never do, for the
# code's values to differ in it: a few left out by mistake do not make it another's.
NEARLY_ALL = 0.95

# The rows of a value, and how many of them hold each of the columns read.
_Rows = tuple[int, list[int]]

# A day or a moment is no code: what its rows leave empty is what was not yet recorded then.
_CLOCKS = ("date", "time", "timestamp")


def code_columns(profile: TableProfile) -> list[str]:
    """The columns of a few values each (`profile.few`), more than one, that may be codes: no
    clock, no JSON object, and not the partition's own."""
    pinned = set(profile.partition.values) if profile.partition else set()
    found = []
    for column in profile.columns:
        values = column.listed()
        if (
            few(column)
            and 1 < len(values) <= MOST_VALUES
            and column.name not in pinned
            and not column.type.lower().startswith(_CLOCKS)
            and not any(v.value.lstrip()[:1] in ("{", "[") for v in values)
        ):
            found.append(column.name)
    return found[:MOST_CODES]


def partly_filled(profile: TableProfile, codes: Sequence[str]) -> list[str]:
    """The columns that hold a value in some of the sampled rows and not in all, in the table's
    order, as many as may be read with the `codes` (MOST_BYTES)."""
    pinned = set(profile.partition.values) if profile.partition else set()
    found = [
        c.name
        for c in profile.columns
        if 0 < c.non_null < profile.sample_rows and c.name not in pinned
    ][:MOST_COLUMNS]
    sizes = profile.column_bytes
    if not sizes:
        return found if (profile.partition_bytes or 0) <= MOST_BYTES else []
    left = MOST_BYTES - sum(sizes.get(c, 0) for c in codes)
    read = set()
    for name in sorted(found, key=lambda c: sizes.get(c, 0)):
        left -= 0 if name in codes else sizes.get(name, 0)
        if left < 0:
            break
        read.add(name)
    return [name for name in found if name in read]


def fills_sql(table: Table, where: str, codes: Sequence[str], columns: Sequence[str]) -> str:
    """Of each value of each of the `codes`, its rows in the pinned partition and how many of them
    hold each of the `columns` (their counts in that order, one text), one scan for them all. The
    rows are counted by the codes together first, then by each: a partition has far fewer of such
    groups than rows. A code of more than MOST_VALUES values there comes back with none."""
    named = [f"c{i}" for i in range(len(codes))]
    held = [f"h{i}" for i in range(len(columns))]
    texts = ", ".join(f"{column_text(c)} AS {n}" for c, n in zip(codes, named, strict=True))
    counts = ", ".join(
        f"count_if(coalesce(length({column_text(c)}), 0) > 0) AS {h}"
        for c, h in zip(columns, held, strict=True)
    )
    groups = ", ".join(str(i + 1) for i in range(len(codes)))
    keys = ", ".join(literal(c) for c in codes)
    sums = ", ".join(f"CAST(sum({h}) AS VARCHAR)" for h in held)
    return (
        f"WITH g AS (SELECT {texts}, count(*) AS n, {counts} "
        f"FROM {ident(table.database)}.{ident(table.name)}{where} GROUP BY {groups}), "
        f"d AS (SELECT m.k, m.v, sum(n) AS n, array_join(ARRAY[{sums}], ',') AS held FROM g "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{', '.join(named)}])) AS m(k, v) "
        f"WHERE length(m.v) BETWEEN 1 AND {MAX_VALUE_LENGTH} GROUP BY m.k, m.v), "
        "r AS (SELECT k, v, n, held, count(*) OVER (PARTITION BY k) AS of_code FROM d) "
        f"SELECT k, v, CAST(n AS VARCHAR) AS n, held FROM r WHERE of_code <= {MOST_VALUES}"
    )


def with_fills(
    profile: TableProfile, columns: Sequence[str], rows: Sequence[Sequence[str | None]]
) -> TableProfile:
    """The profile, each of its codes knowing what the rows of its values leave empty and hold of
    the `columns`, by `rows` of fills_sql: the values of the most rows first."""
    counted: dict[str, dict[str, _Rows]] = {}
    for code, value, count, held in rows:
        if code is not None and value is not None and count is not None and held is not None:
            of_each = [int(h) for h in held.split(",")]
            counted.setdefault(code, {})[value] = (int(count), of_each)
    told = {
        code: _differ(columns, dict(sorted(values.items(), key=lambda v: (-v[1][0], v[0]))))
        for code, values in counted.items()
    }
    return profile.model_copy(
        update={
            "columns": [
                c.model_copy(update={"value_fills": told[c.name]}) if told.get(c.name) else c
                for c in profile.columns
            ]
        }
    )


def _differ(columns: Sequence[str], values: Mapping[str, _Rows]) -> dict[str, ValueFill]:
    """By value of a code, of its rows and how many of them hold each of the `columns`: those it
    always leaves empty and never does, of the columns the code's values differ in. The code itself,
    where it is one of them, is none: each of these rows holds it."""
    told: dict[str, ValueFill] = {}
    rows = sum(n for n, _ in values.values())
    for at, column in enumerate(columns):
        share = sum(held[at] for _, held in values.values()) / rows
        empty = [v for v, (n, held) in values.items() if not held[at] and _unlikely(1 - share, n)]
        filled = [v for v, (n, held) in values.items() if held[at] == n and _unlikely(share, n)]
        nearly = any(n >= LEAST_ROWS and held[at] >= n * NEARLY_ALL for n, held in values.values())
        if not empty or not nearly:
            continue
        for value in empty:
            told.setdefault(value, ValueFill()).always_empty.append(column)
        for value in filled:
            told.setdefault(value, ValueFill()).never_empty.append(column)
    return {v: told[v] for v in values if v in told}


def _unlikely(share: float, rows: int) -> bool:
    """Whether as many rows would hardly all be as `share` of all rows are."""
    return rows >= LEAST_ROWS and share**rows <= BY_CHANCE
