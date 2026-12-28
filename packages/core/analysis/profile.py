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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import (
    BaseModel,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from core.analysis.json_text import (
    JSON_OBJECT_SHARE,
    JSON_RARE_VALUES,
    JSON_SAMPLE_ROWS,
    JSON_VALUES_PER_COLUMN,
    MAX_FIELDS,
    MAX_JSON_LENGTH,
    JsonField,
    Step,
    read_apart,
    written_apart,
)
from core.sources.catalog import Column, Table

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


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

# Complex types cannot be cast to text as a whole; they are profiled later if needed. A
# text column holding JSON objects is read for their fields (json_sample_sql).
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


class JsonSample(BaseModel):
    """Counts from the separate JSON sample before and after limiting full values."""

    nonempty_text_rows: int
    rows_starting_with_object_brace: int
    full_values_examined: int

    @classmethod
    def from_read(cls, found: tuple[int, int, list[str]]) -> JsonSample:
        nonempty, opening, values = found
        return cls(
            nonempty_text_rows=nonempty,
            rows_starting_with_object_brace=opening,
            full_values_examined=len(values),
        )


class ValueFill(BaseModel):
    """What the rows holding one value of a code leave empty, of the columns its values differ
    in (analysis/value_fills.py): `always_empty`, those none of these rows holds a value of;
    `never_empty`, those each of them does."""

    always_empty: list[str] = []
    never_empty: list[str] = []

    def of(self, shown: Callable[[str], bool]) -> ValueFill | None:
        """It of the columns `shown` alone; None where it says nothing of them."""
        empty = [c for c in self.always_empty if shown(c)]
        filled = [c for c in self.never_empty if shown(c)]
        return ValueFill(always_empty=empty, never_empty=filled) if empty or filled else None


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
    # The values the whole pinned partition holds that the sample did not show (a flag's
    # rare Y), most first, with their counts in the partition: read for a column of few
    # values (few_valued). Empty when it was not read, or the sample missed none.
    rare: list[ValueCount] = []
    # A code's: what the rows of each of its values leave empty and hold, by value, read over
    # the whole pinned partition (analysis/value_fills.py). Empty: its values differ in none.
    value_fills: dict[str, ValueFill] = Field(default_factory=dict, exclude_if=lambda v: not v)
    # The fields of the JSON objects it holds, when most of its sampled values are ones
    # (core.analysis.json_text); empty for any other column. Those whose path steps beyond
    # keys are written apart (json_text.written_apart).
    json_fields: list[JsonField] = []
    json_sample: JsonSample | None = Field(default=None, exclude_if=lambda value: value is None)
    # Whether its objects were read for fields beyond keys too (a list's positions, a text
    # read as JSON): every JSON column's, since they are (False: a profile from before).
    json_beyond_keys_read: bool = False

    @model_validator(mode="before")
    @classmethod
    def _fields_read_apart(cls, data: Any) -> Any:
        return read_apart(data, "json_fields")

    # No return type: the schema stays the model's own.
    @model_serializer(mode="wrap")
    def _fields_written_apart(self, handler: SerializerFunctionWrapHandler):
        return written_apart(handler(self), "json_fields")

    def listed(self) -> list[ValueCount]:
        """Every value known of it: the sample's, then those only the partition showed."""
        return [*self.values, *self.rare]


class FieldProfile(ColumnProfile):
    """A field of the JSON objects a text column holds (`name`), its values profiled as a
    column's are: over the table's sample (reads_profile_sql of json_values.field_reads),
    and over the pinned partition when it holds few (rare). `type` is the text the field
    is read as (json_extract_scalar's); `json_fields` is never one's."""

    path: list[Step]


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
    # to them (adapters/warehouse/size.column_bytes).
    storage_format: str | None = None
    column_bytes: dict[str, int] = {}
    # Why they are not measured, coded ("" when measured): column_bytes.not_columnar,
    # column_bytes.no_partition_bytes, column_bytes.AccessDenied (the customer's role
    # refused the read), ...
    column_bytes_unmeasured: str = ""
    # Its files' layout (format and stripe or row group size bucket: size.file_layout).
    file_layout: str | None = None
    # Its files' names and contents as one digest, a table of no partitions' (adapters/
    # warehouse/size.files_digest); "": not known.
    files_digest: str = ""
    sample_percent: float = 100.0
    sample_rows: int = 0
    partition: PartitionPin | None = None
    columns: list[ColumnProfile] = []
    # The fields of its JSON columns (ColumnProfile.json_fields), each profiled as a column
    # is (core.analysis.json_values); a field not here was not profiled. Those whose path
    # steps beyond keys are written apart (json_text.written_apart).
    json_field_profiles: list[FieldProfile] = []
    unreadable_columns: list[str] = []
    scanned_bytes: int = 0
    queries: int = 0
    error: str = ""
    # Why a read of it failed when the cause is outside the data, coded (athena.
    # outside_the_data: access.denied, engine.busy); "" when none did, or the data's own.
    # A run with one fails, rather than publish what was not read (a version whose tables
    # mostly refused a grant would be published active).
    cause: str = ""

    @model_validator(mode="before")
    @classmethod
    def _fields_read_apart(cls, data: Any) -> Any:
        return read_apart(data, "json_field_profiles")

    # No return type: the schema stays the model's own.
    @model_serializer(mode="wrap")
    def _fields_written_apart(self, handler: SerializerFunctionWrapHandler):
        return written_apart(handler(self), "json_field_profiles")


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def profiled_column(column: Column) -> bool:
    return not column.type.lower().startswith(_COMPLEX)


# A partition value that names a time (2026-09-26, 20260926, 202609, 2026-09-26 10).
TEMPORAL_PARTITION = re.compile(r"^\d{4}-?\d{2}(-?\d{2})?([ T]?\d{2}(:?\d{2})?)?$")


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


def column_text(column: str) -> str:
    return f"CAST({ident(column)} AS VARCHAR)"


def profile_sql(
    table: Table,
    where: str,
    columns: list[str],
    *,
    sample_rows: int,
    per_column: int,
    percent: float = 100.0,
) -> str:
    """Per column of `columns`, its sampled values (reads_profile_sql) read as text."""
    return reads_profile_sql(
        table,
        where,
        columns,
        [(c, column_text(c)) for c in columns],
        sample_rows=sample_rows,
        per_column=per_column,
        percent=percent,
    )


def reads_profile_sql(
    table: Table,
    where: str,
    selected: Sequence[str],
    reads: Sequence[tuple[str, str]],
    *,
    sample_rows: int,
    per_column: int,
    percent: float = 100.0,
) -> str:
    """profile_sql of what each of `reads` (its key, and the SQL reading a text from the
    columns `selected`) reads: a column's text, or a JSON field's (json_values)."""
    keys = ", ".join(literal(k) for k in [ROWS_KEY, *(k for k, _ in reads)])
    casts = ", ".join(["'1'", *(sql for _, sql in reads)])
    columns = ", ".join(ident(c) for c in selected)
    source = f"{ident(table.database)}.{ident(table.name)}"
    sampling = f" TABLESAMPLE BERNOULLI ({percent:g})" if percent < 100 else ""
    return (
        f"WITH s AS (SELECT {columns} FROM {source}{sampling}{where} LIMIT {sample_rows}), "
        "u AS (SELECT m.k, m.v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        f"WHERE m.v IS NOT NULL AND length(m.v) BETWEEN 1 AND {MAX_VALUE_LENGTH}), "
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


# The keys of a JSON object's text, wherever in it they are: a quoted text with a colon after it.
# Any other quoted text is matched as well, with no key (its group is unset): the search goes on
# after it, never from a quote it holds escaped, as each of a JSON text held as a value would be.
_KEYS = r'"((?:[^"\\]|\\.)*)"\s*:|"(?:[^"\\]|\\.)*"'


def json_sample_sql(table: Table, where: str, columns: list[str], percent: float) -> str:
    """Per column, its sampled non-null values counted (n), those opening an object (o),
    and up to JSON_VALUES_PER_COLUMN of these whole, chosen by hash, then one for each key
    the sample holds and none of these does, at most JSON_RARE_VALUES: only of a column at
    least JSON_OBJECT_SHARE of whose values open one (core.analysis.json_text).

    The sample is read once: a query that names it twice reads it twice, and the rows of a
    LIMIT or a TABLESAMPLE are other rows each time. So a value chosen by hash is grouped as a
    key is, by a name of its own no key can be. A column holding more keys than it may keep
    fields of (MAX_FIELDS) names its keys by its data, and is read for none of the rare ones."""
    keys = ", ".join(literal(c) for c in columns)
    casts = ", ".join(f"CAST({ident(c)} AS VARCHAR)" for c in columns)
    selected = ", ".join(ident(c) for c in columns)
    source = f"{ident(table.database)}.{ident(table.name)}"
    sampling = f" TABLESAMPLE BERNOULLI ({percent:g})" if percent < 100 else ""
    opens = "substr(ltrim(v), 1, 1) = '{'"
    whole = f"{opens} AND length(v) <= {MAX_JSON_LENGTH}"
    first = JSON_VALUES_PER_COLUMN
    return (
        f"WITH s AS (SELECT {selected} FROM {source}{sampling}{where} "
        f"LIMIT {JSON_SAMPLE_ROWS}), "
        "u AS (SELECT m.k, m.v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        "WHERE m.v IS NOT NULL AND length(m.v) > 0), "
        f"r AS (SELECT k, v, {whole} AS whole, count(*) OVER (PARTITION BY k) AS n, "
        f"count_if({opens}) OVER (PARTITION BY k) AS o, "
        f"row_number() OVER (PARTITION BY k, {whole} ORDER BY md5(to_utf8(v))) AS rn FROM u), "
        "h AS (SELECT r.k, y.name, max(r.n) AS n, max(r.o) AS o, min(r.rn) AS rn, "
        "min_by(r.v, r.rn) AS v, count(*) AS held FROM r CROSS JOIN UNNEST("
        f"array_distinct(regexp_extract_all(r.v, {literal(_KEYS)}, 1)) || "
        f"CASE WHEN r.rn <= {first} THEN ARRAY[chr(1) || CAST(r.rn AS VARCHAR)] ELSE ARRAY[] END"
        f") AS y(name) WHERE r.whole AND r.o >= r.n * {JSON_OBJECT_SHARE} AND y.name <> '' "
        "GROUP BY r.k, y.name), "
        f"w AS (SELECT k, n, o, rn, v, count(*) OVER (PARTITION BY k) - {first} AS names, "
        f"row_number() OVER (PARTITION BY k, rn <= {first} ORDER BY held DESC, rn, name) AS nth "
        "FROM h) "
        "SELECT k, CAST(max(n) AS VARCHAR) AS n, CAST(max(o) AS VARCHAR) AS o, min(v) AS v "
        f"FROM w WHERE rn <= {first} OR (names <= {MAX_FIELDS} AND nth <= {JSON_RARE_VALUES}) "
        "GROUP BY k, rn ORDER BY k, rn"
    )


# A column whose sample shows at most this many distinct values is a code or a flag:
# its values are read over the whole pinned partition, for those the sample missed. A
# sample of 5,000 rows misses a value a few rows hold: measured on a warehouse copy,
# 6 of 188,786 rows held a new-user flag's 1, 37 a status code's other
# value, and 26 code columns knew one value only.
FEW_VALUES = 40


def sample_read_whole(profile: TableProfile) -> bool:
    """Whether the sample read every row of the pinned partition: it missed no value."""
    return profile.partition_rows is not None and profile.sample_rows >= profile.partition_rows


def empty_share(column: ColumnProfile, rows: int) -> float | None:
    """The share of the sample's `rows` that hold no value of the column; None where the
    sample read none. An empty text is no value, and a text too long to be read as one
    (MAX_VALUE_LENGTH) counts with those: 0 is said only of a column every sampled row holds a
    value of, and one row without it is never rounded away."""
    if rows <= 0:
        return None
    empty = max(rows - column.non_null, 0)
    return max(round(empty / rows, 4), 0.0001) if empty else 0.0


def few(column: ColumnProfile) -> bool:
    """Whether every value of the column's sample is listed, and at most FEW_VALUES."""
    return column.values_complete and 1 <= column.distinct <= FEW_VALUES


def few_valued(profile: TableProfile) -> list[str]:
    """The columns read whole for their rare values: few ones (`few`), where the sample did
    not read the whole partition. A pinned partition key holds its one value."""
    if sample_read_whole(profile):
        return []
    pinned = set(profile.partition.values) if profile.partition else set()
    return [c.name for c in profile.columns if few(c) and c.name not in pinned]


def rare_values_sql(table: Table, where: str, columns: list[str]) -> str:
    """Each column's values over the whole pinned partition with their rows, one scan for
    them all (unpivoted as profile_sql is): rare_reads_sql of the columns' text."""
    return rare_reads_sql(table, where, columns, [(c, column_text(c)) for c in columns])


def rare_reads_sql(
    table: Table, where: str, selected: Sequence[str], reads: Sequence[tuple[str, str]]
) -> str:
    """Each of `reads`' values (reads_profile_sql's) over the whole pinned partition with
    their rows, one scan for them all: only of one that holds at most FEW_VALUES there,
    so what comes back is bounded by the reads asked."""
    keys = ", ".join(literal(k) for k, _ in reads)
    casts = ", ".join(sql for _, sql in reads)
    columns = ", ".join(ident(c) for c in selected)
    source = f"{ident(table.database)}.{ident(table.name)}"
    return (
        f"WITH s AS (SELECT {columns} FROM {source}{where}), "
        "u AS (SELECT m.k, m.v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        f"WHERE m.v IS NOT NULL AND length(m.v) BETWEEN 1 AND {MAX_VALUE_LENGTH}), "
        "d AS (SELECT k, v, count(*) AS c FROM u GROUP BY k, v), "
        "r AS (SELECT k, v, c, count(*) OVER (PARTITION BY k) AS n FROM d) "
        f"SELECT k, v, CAST(c AS VARCHAR) AS c FROM r WHERE n <= {FEW_VALUES}"
    )


def rare_by_key(rows: list[list[str | None]]) -> dict[str, list[ValueCount]]:
    """rare_reads_sql's rows by key: each value the partition holds, with its rows."""
    whole: dict[str, list[ValueCount]] = {}
    for name, value, count in rows:
        if name is not None and value is not None:
            whole.setdefault(name, []).append(ValueCount(value=value, count=int(count or 0)))
    return whole


def with_rare_values[P: ColumnProfile](column: P, whole: list[ValueCount]) -> P:
    """The profile knowing the values of `whole` (the partition's) its sample did not show,
    most first."""
    seen = {v.value for v in column.values}
    rare = [v for v in whole if v.value not in seen]
    rare.sort(key=lambda v: (-v.count, v.value))
    return column.model_copy(update={"rare": rare}) if rare else column


def with_rare(profile: TableProfile, rows: list[list[str | None]]) -> TableProfile:
    """The profile, each column read whole (rare_values_sql's rows) knowing the values
    the partition holds and its sample did not show, most first."""
    whole = rare_by_key(rows)
    columns = [with_rare_values(c, whole.get(c.name, [])) for c in profile.columns]
    return profile.model_copy(update={"columns": columns})


def _unpacked(packed: str | None) -> list[ValueCount]:
    values = []
    for item in (packed or "").split(VALUE_SEPARATOR):
        if item:
            value, _, count = item.rpartition(COUNT_SEPARATOR)
            values.append(ValueCount(value=value, count=int(count)))
    return sorted(values, key=lambda v: (-v.count, v.value))


def column_profile_of(
    row: list[str | None], types: dict[str, str], per_column: int
) -> ColumnProfile:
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


def dominant(column: ColumnProfile, holds: Callable[[str], bool]) -> bool:
    """Whether the values that `holds` are DOMINANT_SHARE of the column's sample: of its
    listed values, each once, where they are a sample of its distinct ones; where every
    one is listed, of its distinct values or of its rows, the other at least HALF_SHARE."""
    values, rows = len(column.values), sum(v.count for v in column.values)
    if not values or not rows:
        return False
    holding = [v for v in column.values if holds(v.value)]
    by_value = len(holding) / values
    if not column.values_complete:
        return by_value >= DOMINANT_SHARE
    by_row = sum(v.count for v in holding) / rows
    return max(by_value, by_row) >= DOMINANT_SHARE and min(by_value, by_row) >= HALF_SHARE


def dominant_shape(column: ColumnProfile) -> Shape | None:
    """The column's shape: a digit, when values holding one are DOMINANT_SHARE of its
    sample. None otherwise (words, free text, a mixture): then no value is out of shape."""
    return Shape(frozenset({"9"})) if dominant(column, lambda v: "9" in kinds(v)) else None


def out_of_shape(column: ColumnProfile, shape: Shape | None = None) -> list[ValueCount]:
    """The sampled values that do not look like the column's others: of other kinds of
    characters, or another length. None where the column has no shape."""
    shape = shape or dominant_shape(column)
    if shape is None:
        return []
    return [v for v in column.values if _content(v.value) and not shape.fits(v.value)]


def no_value_marker(column: ColumnProfile) -> ValueCount | None:
    """A repeated unusual value to record as an observation, or None.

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
    hash-ordered sample. This is a candidate meaning, never a confirmed absence or an
    execution policy. Frequency and shape alone cannot establish what a code means."""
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
