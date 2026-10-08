"""Profile each table from a bounded sample of its newest partition.

One query per table: every column is cast to text and unpivoted, so the table is
scanned once and each column returns one row. Per column it yields the sampled
non-null count, the distinct count in the sample, and up to K values with their
counts, chosen in md5 order. md5 order makes samples of the same value domain
agree across tables, which is what value-based join discovery relies on.

Catalogs drift from files (a column declared string stored as long, reordered
ORC columns). One such column fails the whole query, so on failure the column
set is bisected until the unreadable columns are isolated.
"""

import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

import boto3
from pydantic import BaseModel

from knoria_core.analysis.athena import AthenaTarget, QueryFailed, outside_the_data, run_query
from knoria_core.analysis.size import column_bytes, file_layout, partition_bytes
from knoria_core.sources.catalog import Column, Table

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "glue_partitions": ("api", "customer", "worker"),
}


log = logging.getLogger(__name__)

SAMPLE_ROWS = 5000
# The newest partitions a date's lag behind its partition is measured over.
RECENT_PARTITIONS = 14
VALUES_PER_COLUMN = 250
# A column's most frequent values, beside the sample of its distinct ones: a value most rows
# hold (a placeholder) is in no hash-ordered sample of a column of many values.
FREQUENT_PER_COLUMN = 5
MAX_VALUE_LENGTH = 100
MAX_QUERIES_PER_TABLE = 24
VALUE_SEPARATOR = "\x01"
COUNT_SEPARATOR = "\x02"

# Complex types cannot be cast to text as a whole; they are profiled later if needed.
_COMPLEX = ("array<", "map<", "struct<", "row(")


class PartitionPin(BaseModel):
    """The partition the sample was read from, plus the table's partition range.

    Only temporal keys are pinned (to their newest value). Other keys (a code group,
    a service) split the table into parts that are all needed, so they are read whole.
    """

    values: dict[str, str]
    partition_count: int
    first: dict[str, str]
    last: dict[str, str]
    temporal_keys: list[str] = []
    # The newest values of the first temporal key, newest last (at most RECENT_PARTITIONS):
    # the window a date's distance from its partition is measured over (analysis/lag.py).
    recent: list[str] = []


class ValueCount(BaseModel):
    value: str
    count: int


class ColumnProfile(BaseModel):
    name: str
    type: str
    non_null: int
    distinct: int
    # True when every distinct value in the sample is listed.
    values_complete: bool
    # Distinct values of the sample, at most VALUES_PER_COLUMN, chosen by hash (unbiased:
    # what a shared-values measure reads).
    values: list[ValueCount]
    # Its most frequent values (FREQUENT_PER_COLUMN), most first, whether listed in
    # `values` or not: what a no-value marker is found among.
    frequent: list[ValueCount] = []


class TableProfile(BaseModel):
    database: str
    table: str
    # skipped_budget: only in runs from before the budget stopped nothing.
    status: Literal["profiled", "partial", "skipped_budget", "failed"]
    # Rows in the pinned partition (or the table, when unpartitioned).
    partition_rows: int | None = None
    # The bytes of one partition, from metadata (analysis/size.py); None: not measured.
    partition_bytes: int | None = None
    # How its files are written, and each column's compressed bytes in one partition of a
    # columnar one: its share of sampled footers' chunks times partition_bytes, summing
    # to them (analysis/size.column_bytes).
    storage_format: str | None = None
    column_bytes: dict[str, int] = {}
    # Why they are not measured, coded ("" when measured): column_bytes.not_columnar,
    # column_bytes.no_partition_bytes, column_bytes.AccessDenied (the customer's role
    # refused the read), ...
    column_bytes_unmeasured: str = ""
    # Its files' layout (format and stripe or row group size bucket: size.file_layout).
    file_layout: str | None = None
    sample_percent: float = 100.0
    sample_rows: int = 0
    partition: PartitionPin | None = None
    columns: list[ColumnProfile] = []
    unreadable_columns: list[str] = []
    scanned_bytes: int = 0
    queries: int = 0
    error: str = ""
    # Why a read of it failed when the cause is outside the data, coded (athena.
    # outside_the_data: access.denied, engine.busy); "" when none did, or the data's own.
    # A run with one fails, rather than publish what was not read (2026-10-06: 11 of 17
    # tables refused a grant, and the version was published active).
    cause: str = ""


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _profiled(column: Column) -> bool:
    return not column.type.lower().startswith(_COMPLEX)


# A partition value that names a time (2026-09-26, 20260926, 202609, 2026-09-26 10).
TEMPORAL_PARTITION = re.compile(r"^\d{4}-?\d{2}(-?\d{2})?([ T]?\d{2}(:?\d{2})?)?$")


def glue_partitions(session: boto3.Session, table: Table) -> list[dict[str, Any]]:
    """Every partition of the table as Glue declares it (its values, its location and the
    parameters the catalog holds), read without scanning data."""
    if not table.partition_keys:
        return []
    pages = (
        session.client("glue")
        .get_paginator("get_partitions")
        .paginate(DatabaseName=table.database, TableName=table.name, ExcludeColumnSchema=True)
    )
    return [p for page in pages for p in page["Partitions"]]


def pin_partition(session: boto3.Session, table: Table) -> PartitionPin | None:
    """The newest temporal partition, read from Glue without scanning data."""
    return pin_of(table, glue_partitions(session, table))


def pin_of(table: Table, glue: list[dict[str, Any]]) -> PartitionPin | None:
    """The newest temporal partition of the table's Glue partitions."""
    keys = [k.name for k in table.partition_keys]
    partitions = [tuple(p["Values"]) for p in glue]
    if not partitions:
        return None
    partitions.sort()
    temporal = [
        index
        for index, _ in enumerate(keys)
        if all(TEMPORAL_PARTITION.match(p[index]) for p in partitions)
    ]
    as_map = lambda values: dict(zip(keys, values, strict=True))  # noqa: E731
    newest = max(partitions, key=lambda p: tuple(p[i] for i in temporal)) if temporal else ()
    return PartitionPin(
        values={keys[i]: newest[i] for i in temporal},
        partition_count=len(partitions),
        first=as_map(min(partitions, key=lambda p: tuple(p[i] for i in temporal)))
        if temporal
        else as_map(partitions[0]),
        last=as_map(newest) if temporal else as_map(partitions[-1]),
        temporal_keys=[keys[i] for i in temporal],
        recent=sorted({p[temporal[0]] for p in partitions})[-RECENT_PARTITIONS:]
        if temporal
        else [],
    )


def partition_filter(table: Table, pin: PartitionPin | None) -> str:
    if pin is None or not pin.values:
        return ""
    types = {k.name: k.type.lower() for k in table.partition_keys}
    clauses = []
    for key, value in pin.values.items():
        numeric = types[key] in {"int", "integer", "bigint", "smallint", "tinyint"}
        clauses.append(
            f"{ident(key)} = {value if numeric and value.lstrip('-').isdigit() else literal(value)}"
        )
    return " WHERE " + " AND ".join(clauses)


# A key no Glue column can have: it is present on every sampled row, so its count
# is the sample size, and the table is still scanned once.
ROWS_KEY = "\x00rows"


def count_sql(table: Table, where: str) -> str:
    # Parquet and ORC answer count(*) from file metadata, so this scans next to nothing.
    return f"SELECT count(*) FROM {ident(table.database)}.{ident(table.name)}{where}"


def sample_percent(rows: int | None, sample_rows: int) -> float:
    """Bernoulli percentage that yields about `sample_rows` rows spread over the whole
    partition. Reading the first N rows instead would sample one file's ordering."""
    if not rows or rows <= sample_rows:
        return 100.0
    return max(round(100.0 * sample_rows * 1.2 / rows, 6), 0.000001)


def profile_sql(
    table: Table,
    where: str,
    columns: list[str],
    *,
    sample_rows: int,
    per_column: int,
    percent: float = 100.0,
) -> str:
    keys = ", ".join(literal(c) for c in [ROWS_KEY, *columns])
    casts = ", ".join(["'1'", *(f"CAST({ident(c)} AS VARCHAR)" for c in columns)])
    selected = ", ".join(ident(c) for c in columns)
    source = f"{ident(table.database)}.{ident(table.name)}"
    sampling = f" TABLESAMPLE BERNOULLI ({percent:g})" if percent < 100 else ""
    return (
        f"WITH s AS (SELECT {selected} FROM {source}{sampling}{where} LIMIT {sample_rows}), "
        "u AS (SELECT k, v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        f"WHERE v IS NOT NULL AND length(v) BETWEEN 1 AND {MAX_VALUE_LENGTH}), "
        "d AS (SELECT k, v, count(*) AS c FROM u GROUP BY k, v), "
        "r AS (SELECT k, v, c, "
        "row_number() OVER (PARTITION BY k ORDER BY md5(to_utf8(v))) AS rn, "
        "row_number() OVER (PARTITION BY k ORDER BY c DESC, md5(to_utf8(v))) AS rf, "
        "count(*) OVER (PARTITION BY k) AS n, sum(c) OVER (PARTITION BY k) AS nn FROM d) "
        "SELECT k, CAST(max(n) AS VARCHAR) AS distinct_count, "
        "CAST(max(nn) AS VARCHAR) AS non_null, "
        "array_join(array_agg(v || chr(2) || CAST(c AS VARCHAR)) "
        f"FILTER (WHERE rn <= {per_column}), chr(1)) AS vals, "
        "array_join(array_agg(v || chr(2) || CAST(c AS VARCHAR)) "
        f"FILTER (WHERE rf <= {FREQUENT_PER_COLUMN}), chr(1)) AS frequent "
        f"FROM r WHERE rn <= {per_column} OR rf <= {FREQUENT_PER_COLUMN} GROUP BY k"
    )


def _unpacked(packed: str | None) -> list[ValueCount]:
    values = []
    for item in (packed or "").split(VALUE_SEPARATOR):
        if item:
            value, _, count = item.rpartition(COUNT_SEPARATOR)
            values.append(ValueCount(value=value, count=int(count)))
    return sorted(values, key=lambda v: (-v.count, v.value))


def _parse(row: list[str | None], types: dict[str, str], per_column: int) -> ColumnProfile:
    # A row of four fields: an answer from before `frequent` was asked for.
    name, distinct, non_null, packed, *rest = row
    values = _unpacked(packed)
    distinct_count = int(distinct or 0)
    return ColumnProfile(
        name=name or "",
        type=types.get(name or "", ""),
        non_null=int(non_null or 0),
        distinct=distinct_count,
        values_complete=distinct_count <= per_column,
        values=values,
        frequent=_unpacked(rest[0]) if rest else [],
    )


# A placeholder for "no value" is typed as a short token; a longer run of symbols is
# more likely content (a separator line, an emoticon) of a free-text column.
NO_VALUE_MAX_LENGTH = 3
# Written on more than one sampled row: a convention of the column, not a stray.
NO_VALUE_MIN_ROWS = 2


def _content(value: str) -> bool:
    return any(ch.isalnum() for ch in value)


def names_nothing(value: str) -> bool:
    """A value that can name nothing: no letter or digit of any script, and short
    (NO_VALUE_MAX_LENGTH): what a column writes for "no value", never a key or a code
    two columns could share. The character class of no_value_marker, value by value."""
    return len(value) <= NO_VALUE_MAX_LENGTH and not _content(value)


# names_nothing as a regular expression both Athena (Trino) and DuckDB read.
NAMES_NOTHING_PATTERN = f"^[^\\p{{L}}\\p{{N}}]{{0,{NO_VALUE_MAX_LENGTH}}}$"


# A column has a shape when the values holding a digit are at least DOMINANT_SHARE of
# its sample. Of the large column's listed values, each
# once: they are a sample of its distinct values, where one frequent value would weigh
# as much as the rows of hundreds. Of a column whose every value is listed, of its
# distinct values or of its rows, the other at least HALF_SHARE: a few codes and one
# placeholder among them, or many codes and one written on many rows, are not both a
# rare value's share and a common value's.
DOMINANT_SHARE = 0.9
HALF_SHARE = 0.5


def _kind(ch: str) -> str | None:
    """A character's kind of content: "a" a letter, "9" a digit (of any script), None
    for anything else (punctuation, symbols, spaces: how a value is written, not what)."""
    category = unicodedata.category(ch)
    return "a" if category[0] == "L" else "9" if category[0] == "N" else None


def kinds(value: str) -> frozenset[str]:
    """The kinds of content a value is made of: letters, digits, or both."""
    return frozenset(k for k in map(_kind, value) if k is not None)


@dataclass(frozen=True)
class Shape:
    """What a column's values hold, as its sample measures it: a digit, when nearly every
    one of them contains one (numbers, and ids like U12345 or A-0012). A value with no
    digit (a word among them) does not fit. Letters are not part of it: codes and names
    of letters are also written as numbers (a numbered category, a server called 1),
    measured on stored profiles; nor are punctuation and length: codes of one list are
    written with and without a separator, ids of one kind with and without dashes."""

    kinds: frozenset[str]

    def fits(self, value: str) -> bool:
        return self.kinds <= kinds(value)

    def patterns(self) -> list[str]:
        """`fits` as regular expressions Athena (Trino) and DuckDB read, all to match."""
        return ["\\p{L}" if k == "a" else "\\p{N}" for k in sorted(self.kinds)]


def dominant_shape(column: ColumnProfile) -> Shape | None:
    """The column's shape: a digit, when values holding one are DOMINANT_SHARE of its
    sample. None otherwise (words, free text, a mixture): then no value is out of shape."""
    values, rows = len(column.values), sum(v.count for v in column.values)
    if not values or not rows:
        return None

    def dominant(kind: str) -> bool:
        holding = [v for v in column.values if kind in kinds(v.value)]
        by_value = len(holding) / values
        if not column.values_complete:
            return by_value >= DOMINANT_SHARE
        by_row = sum(v.count for v in holding) / rows
        return max(by_value, by_row) >= DOMINANT_SHARE and min(by_value, by_row) >= HALF_SHARE

    return Shape(frozenset({"9"})) if dominant("9") else None


def out_of_shape(column: ColumnProfile, shape: Shape | None = None) -> list[ValueCount]:
    """The sampled values that do not look like the column's others: of other kinds of
    characters, or another length. None where the column has no shape."""
    shape = shape or dominant_shape(column)
    if shape is None:
        return []
    return [v for v in column.values if _content(v.value) and not shape.fits(v.value)]


def no_value_marker(column: ColumnProfile) -> ValueCount | None:
    """The value the column writes instead of NULL, as its sample measures it, or None.

    Decided from what the value is made of and how the column uses it, never from a
    list of known placeholders. Either:

    - it can name nothing: no letter or digit of any script (only punctuation, symbols,
      or spaces), and it is short (NO_VALUE_MAX_LENGTH); and it is the only such value
      the column holds: where several symbols appear (a sign, a direction), they are the
      column's codes, not the absence of one;
    - or it is out of the column's shape (dominant_shape: nearly all its other values
      hold a digit, and this one none), the most frequent such value.

    Either way it is repeated (NO_VALUE_MIN_ROWS sampled rows). A word in a column of
    words is never one: its counts cannot tell a code from a placeholder. Read among the
    sampled values and the most frequent ones: a placeholder most rows hold may be in no
    hash-ordered sample. What is found is a proposal, applied once a person confirms it."""
    seen = {v.value: v for v in column.values} | {v.value: v for v in column.frequent}
    blank = [v for v in seen.values() if not _content(v.value)]
    if len(blank) == 1:
        [found] = blank
        if len(found.value) <= NO_VALUE_MAX_LENGTH and found.count >= NO_VALUE_MIN_ROWS:
            return found
    alien = sorted(out_of_shape(column), key=lambda v: (-v.count, v.value))
    if not alien or alien[0].count < NO_VALUE_MIN_ROWS:
        return None
    if len(alien) > 1 and alien[1].count == alien[0].count:
        return None  # two alike: which one stands for none is not measured
    return alien[0]


@dataclass
class ScanMeter:
    """Where the bytes a table's queries scan are counted, across parallel workers.

    Counted, never a stop: an analysis reads every table whole. The run's budget is the
    line it reports going past, so a cut-short analysis never publishes less knowledge.
    """

    consume: Callable[[int], None]


def profile_table(
    session: boto3.Session,
    target: AthenaTarget,
    table: Table,
    meter: ScanMeter,
    *,
    sample_rows: int = SAMPLE_ROWS,
    per_column: int = VALUES_PER_COLUMN,
    query: Callable[..., Any] | None = None,
) -> TableProfile:
    # Every row of a profile's result is a column's value: a cut one fails (and is halved).
    query = query or partial(run_query, whole=True)
    result = TableProfile(database=table.database, table=table.name, status="profiled")
    try:
        partitions = glue_partitions(session, table)
        result.partition = pin_of(table, partitions)
    except Exception as error:
        log.exception("profile_table failed")
        return result.model_copy(
            update={
                "status": "failed",
                "error": f"partitions: {error}",
                "cause": outside_the_data(error),
            }
        )
    result.partition_bytes = partition_bytes(session, table, partitions, result.partition)
    result.storage_format = table.storage_format or None
    groups: list[int] = []
    result.column_bytes, result.column_bytes_unmeasured = column_bytes(
        session, table, partitions, result.partition, result.partition_bytes, groups
    )
    result.file_layout = file_layout(table.storage_format, groups)
    where = partition_filter(table, result.partition)
    # Each read lost, its cause outside the data ("" for the data's own): the count, and
    # each column left unreadable. A query asked again in halves that answered lost nothing.
    lost: list[str] = []
    try:
        counted = query(session, target, count_sql(table, where))
        meter.consume(counted.scanned_bytes)
        result.scanned_bytes += counted.scanned_bytes
        result.queries += 1
        result.partition_rows = int(counted.rows[0][0] or 0)
    except QueryFailed as error:
        meter.consume(error.scanned_bytes)  # billed though it answered nothing
        result.scanned_bytes += error.scanned_bytes
        result.partition_rows = None  # sample without a percentage; LIMIT still bounds it
        lost.append(outside_the_data(error))
    result.sample_percent = sample_percent(result.partition_rows, sample_rows)
    all_columns = [*table.columns, *table.partition_keys]
    types = {c.name: c.type for c in all_columns}
    profiled: dict[str, ColumnProfile] = {}
    unreadable: list[str] = []
    last_error = ""

    def attempt(names: list[str]) -> None:
        """Profile `names`, halving on a failed query; past the query allowance, the
        rest are unreadable."""
        nonlocal last_error
        if not names:
            return
        if result.queries >= MAX_QUERIES_PER_TABLE:
            unreadable.extend(names)
            return
        result.queries += 1
        sql = profile_sql(
            table,
            where,
            names,
            sample_rows=sample_rows,
            per_column=per_column,
            percent=result.sample_percent,
        )
        try:
            answer = query(session, target, sql)
        except QueryFailed as error:
            meter.consume(error.scanned_bytes)  # billed though it answered nothing
            result.scanned_bytes += error.scanned_bytes
            last_error = str(error)
            if len(names) == 1:
                unreadable.append(names[0])
                lost.append(outside_the_data(error))
                return
            middle = len(names) // 2
            attempt(names[:middle])
            attempt(names[middle:])
            return
        result.scanned_bytes += answer.scanned_bytes
        meter.consume(answer.scanned_bytes)
        for row in answer.rows:
            if row[0] == ROWS_KEY:
                result.sample_rows = max(result.sample_rows, int(row[2] or 0))
                continue
            column = _parse(row, types, per_column)
            profiled[column.name] = column

    names = [c.name for c in all_columns if _profiled(c)]
    attempt(names)
    # Columns with no non-null value in the sample return no row; record them as empty.
    for name in names:
        if name not in profiled and name not in unreadable:
            profiled[name] = ColumnProfile(
                name=name, type=types[name], non_null=0, distinct=0, values_complete=True, values=[]
            )
    result.columns = [profiled[n] for n in names if n in profiled]
    result.unreadable_columns = unreadable
    if unreadable:
        result.status = "partial" if profiled else "failed"
        result.error = last_error
    result.cause = next((c for c in lost if c), "")
    return result
