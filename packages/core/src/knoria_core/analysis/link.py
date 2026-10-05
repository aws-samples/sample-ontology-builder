"""Discover join relationships from the values themselves, then measure them.

Names follow conventions only some warehouses keep (`country_iso2_cd` joins
`first_login_country_cd`), so relationships come from value containment:

1. candidate columns hold key-like values: text or integers, short, not prose,
   not dates, more than one value;
2. a value that names nothing (profile.names_nothing: no letter or digit, short), one
   out of the column's shape (profile.dominant_shape: a word among numbers), or a
   column's own "no value" marker as known, is no value of it and never compared;
   values held by many columns (`0`, `1`, `Y`) are dropped from comparison;
3. every relationship needs a parent: a side whose values are unique in its
   table. The child's values must be contained in the parent's;
4. small domains are compared exactly. Large domains are compared through a
   hash sketch read over the whole partition: the values whose hash falls below
   a threshold. The threshold is the same in every table, so one domain yields
   the same subset wherever it appears (row samples of different tables would
   not overlap). A small domain beside a far larger key keeps too few values at the
   key's level to tell: where its name points at the key, its own values are looked
   up in the key's column exactly;
5. a composite key is formed only when the single best column is not unique on
   the parent side, and only from columns of the same parent table;
6. every relationship is measured: matched rows and fan-out in both directions.
   N:M results are shared value domains, not joins.
"""

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, TypeGuard

from pydantic import BaseModel

from knoria_core.analysis.athena import QueryFailed, QueryResult, retrying
from knoria_core.analysis.profile import (
    NAMES_NOTHING_PATTERN,
    ColumnProfile,
    Shape,
    TableProfile,
    dominant_shape,
    ident,
    literal,
    names_nothing,
)
from knoria_core.stats import wilson

log = logging.getLogger(__name__)

MIN_CONTAINMENT = 0.5
MIN_SHARED = 3
UNIQUE_SHARE = 0.98
SPREAD_SHARE = 0.03
SPREAD_MIN, SPREAD_MAX = 4, 25
MAX_MEAN_LENGTH = 40
MAX_SPACE_SHARE = 0.5
DATE_SHARE = 0.9
SKETCH_TARGET = 256
MAX_COMPOSITE = 3
INNER_SAFE = 0.95
# A reference table that covers only part of its child (a product master missing some
# products) still joins when many distinct keys match: coincidence does not reach that.
PARTIAL_CONTAINMENT = 0.3
PARTIAL_PARENT_KEYS = 50
CHILD_MEASURE_ROWS = 1_000_000
# Days a date-aligned join is checked over, newest first, and how close its day-by-day
# match must stay to the match on the newest day alone.
ALIGN_DAYS = 3
ALIGN_TOLERANCE = 0.05

# "No value" markers known beyond what a value is made of: table id -> column -> the
# markers a person confirmed or an analysis proposed (ColumnKnowledge.no_value_marker,
# proposed_no_value_marker). A word ("NA" is a code: North America) is one only so.
Markers = dict[str, dict[str, frozenset[str]]]


def _keeps(value: str, marked: frozenset[str], shape: Shape | None) -> bool:
    return not no_value(value, marked) and (shape is None or shape.fits(value))


def no_value(value: str | None, marked: frozenset[str] = frozenset()) -> bool:
    """Whether a column's value stands for none: NULL, a value that names nothing, or
    one of the column's known markers."""
    return value is None or names_nothing(value) or value in marked


_KEY_TYPES = ("string", "varchar", "char", "int", "bigint", "smallint", "tinyint")
_DATE = re.compile(r"^\d{4}-?\d{2}-?\d{2}([ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?)?$")
_MIN64 = -(2**63)


def hash64(value: str) -> int:
    """Signed 64-bit prefix of md5, matching Athena's from_big_endian_64(substr(md5(..),1,8))."""
    return int.from_bytes(hashlib.md5(value.encode()).digest()[:8], "big", signed=True)


def sketch_limit(shift: int) -> int:
    """Values with hash64 <= limit are kept at `shift`; limits nest as shift grows."""
    kept: int = 2 ** (64 - shift)
    return _MIN64 + kept - 1


@dataclass
class Column:
    database: str
    table: str
    name: str
    profile: ColumnProfile
    sample_rows: int
    table_rows: int | None
    complete: bool
    values: set[str]
    shift: int = 0  # sketch level for large domains; 0 = exact values
    distinct: int = 0  # values the column holds, as estimated from its profile
    # The column's known "no value" markers (Markers), beside what names nothing.
    marked: frozenset[str] = frozenset()
    # What its values look like (profile.dominant_shape); a value out of it is no key.
    shape: Shape | None = None

    def keeps(self, value: str | None) -> TypeGuard[str]:
        """Whether `value` is a value of the column's domain, one to compare: not no
        value, and of the column's shape where it has one."""
        return not no_value(value, self.marked) and (
            self.shape is None or value is None or self.shape.fits(value)
        )

    @property
    def table_id(self) -> str:
        return f"{self.database}.{self.table}"

    @property
    def unique(self) -> bool:
        """Every value appears once in the sample: a key of its table (as far as we saw)."""
        return self.profile.non_null > 0 and (
            self.profile.distinct >= UNIQUE_SHARE * self.profile.non_null
        )

    def __str__(self) -> str:
        return f"{self.table_id}.{self.name}"


def dated_share(profile: ColumnProfile, marked: frozenset[str] = frozenset()) -> float:
    values = [v.value for v in profile.values if not no_value(v.value, marked)]
    return sum(bool(_DATE.match(v)) for v in values) / len(values) if values else 0.0


def _key_like(profile: ColumnProfile) -> bool:
    values = [v.value for v in profile.values]
    if not values or not profile.type.lower().startswith(_KEY_TYPES):
        return False
    mean = sum(len(v) for v in values) / len(values)
    spaced = sum(" " in v for v in values) / len(values)
    dated = sum(bool(_DATE.match(v)) for v in values) / len(values)
    return mean <= MAX_MEAN_LENGTH and spaced <= MAX_SPACE_SHARE and dated < DATE_SHARE


def estimated_distinct(profile: ColumnProfile, table: TableProfile) -> int:
    """The values the column holds in its partition, from what its sample saw.

    A sample where no value repeats is a key's: each value stands for as many rows as
    the sample is short of the partition. One where values repeat names fewer of them
    than that, as often as it repeats them (Chao1): the counts of the profile's values
    (drawn at random among the sample's distinct ones) say how often each was seen.
    """
    if profile.values_complete or not table.partition_rows or table.sample_percent >= 100:
        return profile.distinct
    linear = int(profile.distinct * 100 / max(table.sample_percent, 1e-6))
    seen = [v.count for v in profile.values]
    if not seen:
        return linear
    once = sum(c == 1 for c in seen) / len(seen) * profile.distinct
    twice = sum(c == 2 for c in seen) / len(seen) * profile.distinct
    if once >= profile.distinct or twice == 0:
        return min(linear, table.partition_rows)
    chao1 = profile.distinct + once * once / (2 * twice)
    return int(max(profile.distinct, min(chao1, linear, table.partition_rows)))


def sketch_shift(estimated: int) -> int:
    return max(0, math.ceil(math.log2(max(estimated, 1) / SKETCH_TARGET)))


def candidate_columns(
    profiles: Iterable[TableProfile], markers: Markers | None = None
) -> list[Column]:
    columns = []
    for table in profiles:
        if table.status in {"failed", "skipped_budget"}:
            continue
        known = (markers or {}).get(f"{table.database}.{table.table}", {})
        for profile in table.columns:
            if profile.distinct < 2 or not _key_like(profile):
                continue
            complete = profile.values_complete
            marked = known.get(profile.name, frozenset())
            shape = dominant_shape(profile)
            columns.append(
                Column(
                    database=table.database,
                    table=table.table,
                    name=profile.name,
                    profile=profile,
                    sample_rows=table.sample_rows,
                    table_rows=table.partition_rows,
                    complete=complete,
                    values={v.value for v in profile.values if _keeps(v.value, marked, shape)}
                    if complete
                    else set(),
                    shift=0 if complete else sketch_shift(estimated_distinct(profile, table)),
                    distinct=profile.distinct if complete else estimated_distinct(profile, table),
                    marked=marked,
                    shape=shape,
                )
            )
    return columns


# A sketch keeps at most this many values of a column, the lowest hashes: a column whose
# values the sample underestimated (device ids seen twice each) would otherwise return
# thousands and cut the others short at the rows a source query returns (50,000,
# knoria_api.analysis.source_query). SKETCH_COLUMNS: columns per sketch query, so a
# query's rows stay under it.
SKETCH_CAP = 4096
SKETCH_COLUMNS = 11


def sketch_sql(database: str, table: str, where: str, columns: list[Column]) -> str:
    """Per column, the values whose hash falls under its level, over the whole partition:
    the SKETCH_CAP lowest of them."""
    keys = ", ".join(literal(c.name) for c in columns)
    casts = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in columns)
    selected = ", ".join(ident(c.name) for c in columns)
    limits = " ".join(f"WHEN {literal(c.name)} THEN {sketch_limit(c.shift)}" for c in columns)
    return (
        f"WITH s AS (SELECT {selected} FROM {ident(database)}.{ident(table)}{where}), "
        "u AS (SELECT k, v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        "WHERE v IS NOT NULL AND length(v) BETWEEN 1 AND 100), "
        "hashed AS (SELECT DISTINCT k, v, "
        "from_big_endian_64(substr(md5(to_utf8(v)), 1, 8)) AS h FROM u), "
        f"kept AS (SELECT k, v, h FROM hashed WHERE h <= CASE k {limits} END) "
        "SELECT k, v FROM (SELECT k, v, row_number() OVER (PARTITION BY k ORDER BY h) AS n "
        f"FROM kept) WHERE n <= {SKETCH_CAP}"
    )


def _coarsened(column: Column) -> None:
    """A sketch that came back full holds the lowest hashes only: kept at the finest level
    all of whose values it holds (levels nest, so it compares as any other)."""
    highest = max(hash64(v) for v in column.values)
    shift = column.shift + 1
    while sketch_limit(shift) > highest:
        shift += 1
    column.shift = shift
    column.values = {v for v in column.values if hash64(v) <= sketch_limit(shift)}
    column.distinct = max(len(column.values), 1) << shift


def fill_sketches(
    columns: list[Column], filters: dict[str, str], query: Callable[[str], QueryResult]
) -> list[str]:
    """Read the hash sketch of every large column, one query per table, in parallel."""
    errors: list[str] = []
    unread: set[str] = set()  # columns whose sketch query failed: not read again

    def read(group: list[Column]) -> None:
        table_id = group[0].table_id
        database, table = table_id.split(".", 1)
        try:
            result = query(sketch_sql(database, table, filters.get(table_id, ""), group))
        except QueryFailed as error:
            errors.append(f"sketch {table_id}: {error}")
            unread.update(str(c) for c in group)
            return
        found: dict[str, set[str]] = defaultdict(set)
        of = {c.name: c for c in group}
        for name, value in result.rows:
            if name in of and of[name].keeps(value):
                found[name].add(value)
        for column in group:
            column.values = found[column.name]
            if len(column.values) >= SKETCH_CAP:
                _coarsened(column)

    def read_all(chosen: list[Column]) -> None:
        by_table: dict[str, list[Column]] = defaultdict(list)
        for column in chosen:
            by_table[column.table_id].append(column)
        groups = [
            group[start : start + SKETCH_COLUMNS]
            for group in by_table.values()
            for start in range(0, len(group), SKETCH_COLUMNS)
        ]
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(read, groups))

    read_all([c for c in columns if not c.complete])
    # A sample that saw no value twice (a player per row of a table of holdings) estimates
    # as many values as rows, and the sketch then keeps a few of them: the few say how
    # many there are (each kept stands for 2^shift), and are read again at that level.
    thin = []
    for column in columns:
        if column.complete or not column.shift or len(column.values) >= THIN_SKETCH:
            continue
        if str(column) in unread:
            continue
        held = max(len(column.values), 1) << column.shift
        finer = sketch_shift(held)
        if finer < column.shift:
            column.shift, column.distinct = finer, held
            thin.append(column)
    read_all(thin)
    return errors


# Compared at the coarser of two levels, a small domain's sketch keeps few values beside a
# large key's (a few thousand players against millions): fewer than this, and the child's
# own sketch is looked up in the parent exactly, where the child's name points at the
# parent's key (a lookup scans the parent's column again; the values then decide).
# LOOKUP_VALUES: values per lookup query.
THIN_SKETCH = 16
LOOKUP_VALUES = 5000

Lookups = dict[tuple[str, str], tuple[int, float]]


def lookup_sql(
    database: str, table: str, where: str, columns: list[Column], values: list[str]
) -> str:
    """Per column, which of `values` it holds, over the whole partition."""
    keys = ", ".join(literal(c.name) for c in columns)
    casts = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in columns)
    selected = ", ".join(ident(c.name) for c in columns)
    return (
        f"WITH s AS (SELECT {selected} FROM {ident(database)}.{ident(table)}{where}), "
        "u AS (SELECT k, v FROM s "
        f"CROSS JOIN UNNEST(MAP(ARRAY[{keys}], ARRAY[{casts}])) AS m(k, v) "
        "WHERE v IS NOT NULL) "
        f"SELECT DISTINCT k, v FROM u WHERE v IN ({', '.join(literal(v) for v in values)})"
    )


def _thin(child: Column, parent: Column, own: frozenset[str]) -> bool:
    """Whether the child's sketch, compared at the parent's coarser level, keeps too few
    values to tell whether the parent holds them, the child's name pointing at it."""
    if child.table_id == parent.table_id or parent.complete:
        return False
    if not parent.unique or parent.shift <= child.shift or len(child.values) < MIN_SHARED:
        return False
    if child.shape is not None and parent.shape is not None and child.shape != parent.shape:
        return False
    limit = sketch_limit(parent.shift)
    thin = sum(hash64(v) <= limit for v in child.values) < THIN_SKETCH
    return thin and names_agree(child, parent, own)


def look_up_thin(
    columns: list[Column], filters: dict[str, str], query: Callable[[str], QueryResult]
) -> tuple[Lookups, list[str]]:
    """(child, parent) -> (shared, share of the child's sketch the parent holds), for the
    pairs whose sketches are too thin at a common level: the child's own sketch looked up
    in the parent's column, one query per parent table (and per LOOKUP_VALUES values)."""
    wanted: dict[str, dict[str, Column]] = defaultdict(dict)
    asked: dict[str, set[str]] = defaultdict(set)
    pairs: list[tuple[Column, Column]] = []
    own = row_numbers(columns)
    for child in columns:
        for parent in columns:
            if _thin(child, parent, own):
                wanted[parent.table_id][parent.name] = parent
                asked[parent.table_id] |= child.values
                pairs.append((child, parent))
    held: dict[str, set[str]] = defaultdict(set)  # parent column -> values found
    errors: list[str] = []

    def read(table_id: str) -> None:
        database, table = table_id.split(".", 1)
        group = list(wanted[table_id].values())
        values = sorted(asked[table_id])
        for start in range(0, len(values), LOOKUP_VALUES):
            part = values[start : start + LOOKUP_VALUES]
            sql = lookup_sql(database, table, filters.get(table_id, ""), group, part)
            try:
                rows = query(sql).rows
            except QueryFailed as error:
                errors.append(f"lookup {table_id}: {error}")
                return
            for name, value in rows:
                assert value is not None  # the lookup reads no NULL
                held[f"{table_id}.{name}"].add(value)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(read, wanted))
    found: Lookups = {}
    for child, parent in pairs:
        shared = len(child.values & held[str(parent)])
        found[(str(child), str(parent))] = (shared, shared / len(child.values))
    return found, errors


def drop_widespread(columns: list[Column]) -> list[str]:
    holders: dict[str, int] = defaultdict(int)
    for column in columns:
        if column.complete:
            for value in column.values:
                holders[value] += 1
    limit = max(SPREAD_MIN, min(int(len(columns) * SPREAD_SHARE), SPREAD_MAX))
    widespread = {v for v, n in holders.items() if n > limit}
    for column in columns:
        column.values -= widespread
    return sorted(widespread)


def compare(child: Column, parent: Column) -> tuple[int, float]:
    """(shared values, share of the child's values found in the parent), at a common level."""
    shift = max(child.shift, parent.shift)
    limit = sketch_limit(shift)
    a = child.values if shift == 0 else {v for v in child.values if hash64(v) <= limit}
    b = parent.values if shift == 0 else {v for v in parent.values if hash64(v) <= limit}
    if not a:
        return 0, 0.0
    shared = len(a & b)
    return shared, shared / len(a)


class Pair(BaseModel):
    child: str
    parent: str


class Evidence(BaseModel):
    child: str
    parent: str
    shared: int
    containment: float
    sketch_level: int


class Measurement(BaseModel):
    child_rows: int
    parent_rows: int
    child_matched_rows: int
    parent_matched_rows: int
    joined_rows: int
    max_parent_rows_per_child_key: int
    max_child_rows_per_parent_key: int
    child_null_key_rows: int
    # The most rows any key has in the whole parent (read whole), matched or not: a
    # parent is one row per key only if no key repeats anywhere in it. None: measured
    # before this was.
    max_rows_per_parent_key: int | None = None
    # How many keys have more than one row in the whole parent. None: not measured.
    parent_duplicate_keys: int | None = None

    @property
    def child_containment(self) -> float:
        return self.child_matched_rows / self.child_rows if self.child_rows else 0.0

    @property
    def named_containment(self) -> float:
        """The share of the child rows naming a key (not NULL) that find it."""
        named = self.child_rows - self.child_null_key_rows
        return self.child_matched_rows / named if named > 0 else 0.0


class Condition(BaseModel):
    column: str
    value: str


class Relationship(BaseModel):
    child_table: str
    parent_table: str
    pairs: list[Pair]
    evidence: list[Evidence]
    # A dictionary table holding many code groups joins within one group only.
    parent_conditions: list[Condition] = []
    status: Literal["join", "shared_domain", "unmeasured", "failed"] = "unmeasured"
    cardinality: Literal["N:1", "1:1", "N:M", "unknown"] = "unknown"
    inner_safe: bool | None = None
    measurement: Measurement | None = None
    # Both sides are daily (partitioned by date) and the parent holds one row per key a
    # day: a child row joins the parent row of its own day, not the newest one.
    aligned_on: Pair | None = None
    aligned_coverage: float | None = None
    error: str = ""
    # Failed because the engine turned its measuring away (QueryFailed.transient, after
    # the retries): no verdict, and the previous version's join holds for it
    # (verify.carry_unverified). A field beside the status, not a status of its own: a
    # release before it reads the relationship as it always did, failed.
    turned_away: bool = False
    # Why a pair holding the same values is not a join, when a measurement said so.
    why: str = ""


Candidate = tuple[Column, Column, Evidence]


def _singular(name: str) -> str:
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith(("sses", "ches", "shes", "xes")):
        return name[:-2]
    return name[:-1] if name.endswith("s") and not name.endswith("ss") else name


def _stem(name: str, table: str) -> str:
    """The name without a prefix that stands for its table (l_orderkey of lineitem,
    ps_partkey of partsupp: letters of the table's name, in order, from its first)."""
    head, sep, rest = name.partition("_")
    if not sep or not rest or not 1 <= len(head) <= 3 or not table.startswith(head[0]):
        return name
    letters = iter(table)
    return rest if all(ch in letters for ch in head) else name


# How far past a sampled domain's ends its values may be: this many sample spacings.
RANGE_SPACINGS = 3


def _numbers(column: Column) -> list[int]:
    """The column's numbers as read: its profile's, and its sketch's, drawn by hash over
    the whole partition (a profile's sample may stop short of the table's end)."""
    seen = {v.value for v in column.profile.values} | set(getattr(column, "values", ()) or ())
    return [int(v) for v in seen if _INTEGER_TEXT.match(v)]


def _counts_rows(child: Column, parent: Column) -> bool:
    """Whether the child's numbers count something of its own (a line's number within its
    order, 1 to 7) rather than name the parent's keys: they are the first few of the
    parent's numbers, every one from its lowest on, a part of what the parent holds; or
    they fall outside the parent's range. A sample of the parent's keys is neither."""
    if getattr(child, "profile", None) is None or getattr(parent, "profile", None) is None:
        return True
    mine, theirs = sorted(set(_numbers(child))), _numbers(parent)
    if not mine or not theirs:
        return True
    low, high = min(theirs), max(theirs)
    # A reference's numbers are the parent's: within its range, which a sample of its
    # values knows only to about the spacing of the sample (a few of those either side);
    # values read whole know it exactly. 1 to 7 beside keys 0 to 4 or from 100001 on is
    # not within it.
    margin = 0 if parent.complete else RANGE_SPACINGS * (high - low) / max(1, len(theirs))
    if sum(low - margin <= n <= high + margin for n in mine) < 0.9 * len(mine):
        return True
    first = mine == list(range(mine[0], mine[0] + len(mine))) and mine[0] - low <= 1
    return first and len(mine) <= 0.5 * max(parent.profile.distinct, len(set(theirs)))


def row_numbers(columns: Iterable[Column]) -> frozenset[str]:
    """Names each table gives its own row number, read from the schema: a name that is
    the unique, dense, single-column key of two or more tables (id, seq, sn, no), where
    ever its numbering starts, says only which row of its own table it is. A name
    naming a table (user_id) is a reference's. `id` always is. A subject's id a table
    issues and others repeat (a guid) may be learned so too: a column repeating it is
    still judged a reference (names_agree). So is the suffix tables end their own key
    with after their name (no, of customer_no and product_no): a reference ending in it
    names its parent by what comes before it (names_agree), not by the suffix."""
    columns = list(columns)
    stems = set()
    for table in {c.table.lower() for c in columns}:
        stem = _singular(table)
        stems |= {stem, stem.rsplit("_", 1)[-1]}
    tables: dict[str, set[str]] = defaultdict(set)
    # What follows a table's own name in its key (the no of customer_no in customer):
    # held by two or more tables, it is how the warehouse names its keys, not a name.
    suffixes: dict[str, set[str]] = defaultdict(set)
    for column in columns:
        name = column.name.lower()
        key = column.unique and _numeric(column) and _dense(column)
        mine = next((s for s in _stems(column.table) if name.startswith(f"{s}_")), None)
        if mine is not None:
            if key:
                suffixes[name[len(mine) + 1 :]].add(column.table_id)
            continue
        if any(name.startswith(f"{stem}_") for stem in stems):
            continue
        if key:
            tables[name].add(column.table_id)
    learned = [*tables.items(), *suffixes.items()]
    return frozenset({"id", *(name for name, held in learned if len(held) >= 2)})


# A single pair of two dense sequences of keys tied by nothing but their values: two
# tables numbering their own rows hold the same values whether or not they are one
# subject's (a detail table and its entity), so it is neither a join nor an axis. Kept
# with why, unconfirmed (knowledge.unconfirmed_pairs), for the steward to confirm.
# DENSE_KEYS: both are their own table's row number (learned, or named after it);
# DENSE_KEYS_UNNAMED: their names say nothing either way.
DENSE_KEYS = "link.dense_keys"
DENSE_KEYS_UNNAMED = "link.dense_keys_unnamed"
# A column of numbers held alike by two groups of a dictionary (10001 is a code of many):
# which group's codes they are is not measured, so the column takes no domain (scoped_
# candidates), said beside the link stage's result.
DOMAIN_AMBIGUOUS = "link.domain_ambiguous"
UNCONFIRMED = frozenset({DENSE_KEYS, DENSE_KEYS_UNNAMED})


def confirmed(rel: Relationship) -> bool:
    """Whether what the relationship says may be published (as a join, or an axis)."""
    return rel.why not in UNCONFIRMED


def _stems(table: str) -> set[str]:
    stem = _singular(table.lower())
    return {stem, stem.rsplit("_", 1)[-1]}


def _named_after(name: str, table: str) -> bool:
    """Whether a column's name begins with a table's name (a_no of table a): read from
    the schema's table names, as row_numbers reads them."""
    return any(name.lower().startswith(f"{stem}_") for stem in _stems(table))


def unconfirm_dense_keys(
    relationships: list[Relationship], columns: list[Column], own: frozenset[str]
) -> None:
    """Every single pair whose two columns are each their own table's unique, dense,
    numeric key, one row to one as measured, is left unconfirmed (its measurement kept)
    unless something besides its values ties them: a detail named after its entity (keyed
    by its entity's key as the entity names it, or named after the entity itself), both
    joining one parent key, or one reference naming both (events naming a subject by its
    id), by references that name what they join."""
    by = {(c.table_id, c.name): c for c in columns}

    def dense_key(table_id: str, name: str) -> bool:
        column = by.get((table_id, name))
        return column is not None and column.unique and _numeric(column) and _dense(column)

    def table_of(table_id: str) -> str:
        return table_id.split(".", 1)[-1]

    def one_to_one(rel: Relationship) -> bool:
        # Measured over the whole tables, not the sample: a reference a sample saw once
        # per key (a player's holdings) repeats its keys in the data.
        m = rel.measurement
        return (
            m is not None
            and (m.max_child_rows_per_parent_key or 0) <= 1
            and (m.max_parent_rows_per_child_key or 0) <= 1
        )

    dense = [
        r
        for r in relationships
        if len(r.pairs) == 1
        and r.status in ("join", "shared_domain")
        and one_to_one(r)
        and dense_key(r.child_table, r.pairs[0].child)
        and dense_key(r.parent_table, r.pairs[0].parent)
    ]

    def reference(r: Relationship) -> bool:
        """A join whose child refers to its parent by more than values (which would hold
        any row numbers alike): its rows repeat the parent's keys, as measured, and it
        is named as the parent's column or after the parent table (orders.guid ->
        users.guid, members.guild_no -> guilds.guild_no)."""
        m, child, parent = r.measurement, r.pairs[0].child, r.pairs[0].parent
        repeats = m is not None and (m.max_child_rows_per_parent_key or 0) > 1
        return repeats and (
            child.lower() == parent.lower() or _named_after(child, table_of(r.parent_table))
        )

    # What else each column joins, by such references: the parent keys it refers to,
    # and the references naming it (events naming a subject by its id).
    parents: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    children: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for r in relationships:
        if r.status != "join" or len(r.pairs) != 1 or any(r is d for d in dense):
            continue
        if reference(r):
            mine, theirs = (r.child_table, r.pairs[0].child), (r.parent_table, r.pairs[0].parent)
            parents[mine].add(theirs)
            children[theirs].add(mine)
    for rel in dense:
        child, parent = rel.pairs[0].child, rel.pairs[0].parent
        a, b = (rel.child_table, child), (rel.parent_table, parent)
        # A detail named after its entity: its key (b.a_no of a), or itself
        # (customer_detail of customer).
        child_name, parent_name = table_of(rel.child_table), table_of(rel.parent_table)
        named = (
            _named_after(child, parent_name)
            or _named_after(parent, child_name)
            or extends(child_name, parent_name)
        )
        if named or parents[a] & parents[b] or children[a] & children[b]:
            continue

        def own_number(table_id: str, name: str) -> bool:
            return name.lower() in own or _named_after(name, table_of(table_id))

        rel.status = "shared_domain"
        rel.why = (
            DENSE_KEYS
            if own_number(rel.child_table, child) and own_number(rel.parent_table, parent)
            else DENSE_KEYS_UNNAMED
        )


def _names_parent(prefix: str, parent: Column) -> bool:
    """Whether `prefix` names the parent's table, a role perhaps before it (buyer_customer
    of customers, guild_member of guild_members)."""
    stem = _singular(parent.table.lower())
    names = {stem, stem.rsplit("_", 1)[-1], parent.table.lower()}
    return any(prefix == n or prefix.endswith(f"_{n}") for n in names)


def names_agree(child: Column, parent: Column, own: frozenset[str] = frozenset({"id"})) -> bool:
    """Whether the child column's name points at the parent column: the same name
    (player_id -> player_id), a role before it (buyer_player_id -> player_id), the
    same name after each table's own prefix (l_orderkey -> o_orderkey), or, when the
    parent's key is a name tables give their own row number (`own`: id, seq), the
    parent table's name before it (guild_member_id -> guild_members.id,
    buyer_customer_seq -> customer.seq). Two columns of such a name are each their
    own table's row number, not a reference; nor is one merely ending in it (part_seq
    is no customer's seq)."""
    c, p = child.name.lower(), parent.name.lower()
    if p in own:
        if c == p:
            # A column of the parent key's name refers to it unless it counts rows of
            # its own (a line's number within its order). Whether it is a reference or
            # another table's own key of the same name is measured (two_own_keys): a
            # sample reads a key repeated now and then (a user's characters) as unique.
            return not _counts_rows(child, parent)
        for joint in ("_", ""):
            if c != p and c.endswith(f"{joint}{p}"):
                prefix = c[: len(c) - len(joint) - len(p)]
                if prefix and _names_parent(prefix, parent):
                    return True
        return False
    # Two references to one table's row number, whatever role each names it in
    # (sold_part_seq of a line, offered_part_seq of an offer: both a part).
    for number in own:
        tail = f"_{number}"
        referred = [
            name[: -len(tail)].rsplit("_", 1)[-1]
            for name in (c, p)
            if name.endswith(tail) and len(name) > len(tail)
        ]
        if len(referred) == 2 and referred[0] == referred[1]:
            return True
    if c == p or c.endswith(f"_{p}"):
        return True
    cs, ps = _stem(c, child.table.lower()), _stem(p, parent.table.lower())
    return (cs, ps) != (c, p) and ps not in own and (cs == ps or cs.endswith(f"_{ps}"))


_INTEGER_TEXT = re.compile(r"^-?\d{1,18}$")
# A numeric domain holding at least this share of the integers in its range is dense.
DENSE_SHARE = 0.5


def _numeric(column: Column) -> bool:
    """Integers, declared so or written as text: every value the profile saw is one."""
    if _integer(column):
        return True
    values = [v.value for v in column.profile.values if column.keeps(v.value)]
    return bool(values) and all(_INTEGER_TEXT.match(v) for v in values)


def _dense(column: Column) -> bool:
    """A numeric domain filling most of its range, as keys counted from 1 do: every
    small integer of another column falls in it, so holding them says nothing. The
    range is read from the profile's values (a sample of the distinct ones)."""
    numbers = [int(v.value) for v in column.profile.values if _INTEGER_TEXT.match(v.value)]
    if not numbers:
        return False
    span = max(numbers) - min(numbers) + 1
    return max(column.distinct, len(numbers)) >= DENSE_SHARE * span


def _counted(columns: list[Column], pairs: set[tuple[int, int]]) -> set[int]:
    """The numeric columns holding keys counted from 1: filling their range, or held
    within a unique one that does (the players in a guild, a part of every player's
    number). Small integers of any other column fall in either."""
    dense = {i for i, c in enumerate(columns) if _numeric(c) and _dense(c)}
    within = {
        i
        for i, j in pairs
        if i not in dense
        and j in dense
        and columns[j].unique
        and _numeric(columns[i])
        and compare(columns[i], columns[j])[1] >= MIN_CONTAINMENT
    }
    return dense | within


def _by_value_alone(child: Column, parent: Column, own: frozenset[str], counted: bool) -> bool:
    """Whether holding the child's values is evidence of a reference to the parent: not
    between numbers when the parent's are keys counted from 1 (`counted`), unless the
    names agree (and the measurement then decides)."""
    if _numeric(child) and _numeric(parent) and counted:
        return names_agree(child, parent, own)
    return True


def _name_candidates(
    columns: list[Column], known: set[tuple[int, int]], own: frozenset[str]
) -> list[tuple[int, int]]:
    """Integer keys whose names point at a parent key, compared on every value they
    hold: a small key (a game id of 1 to 4) holds values found everywhere, which the
    comparison by value set aside as widespread."""
    found = []
    for i, child in enumerate(columns):
        for j, parent in enumerate(columns):
            if (
                (i, j) not in known
                and child.table_id != parent.table_id
                and _numeric(child)
                and _numeric(parent)
                and parent.unique
                and names_agree(child, parent, own)
            ):
                found.append((i, j))
    return found


def find_candidates(
    columns: list[Column], looked_up: Lookups | None = None
) -> tuple[list[Candidate], list[Candidate]]:
    """Child -> parent pairs across tables whose child values are contained in the parent.
    `looked_up`: pairs compared by the child's own sketch looked up in the parent (sketches
    too thin at a common level), in place of the sketches.

    Returns (keyed, partial): keyed pairs have a unique parent column; partial ones do
    not, and can only join as part of a composite key.
    """
    looked_up = looked_up or {}
    by_value: dict[str, list[int]] = defaultdict(list)
    for index, column in enumerate(columns):
        for value in column.values:
            by_value[value].append(index)
    pairs: set[tuple[int, int]] = set()
    for holders in by_value.values():
        for i in holders:
            for j in holders:
                if i != j and columns[i].table_id != columns[j].table_id:
                    pairs.add((i, j))
    keyed: list[Candidate] = []
    partial: list[Candidate] = []
    position = {str(c): i for i, c in enumerate(columns)}
    pairs |= {(position[c], position[p]) for c, p in looked_up if c in position and p in position}
    own = row_numbers(columns)
    named = set(_name_candidates(columns, pairs, own))
    counted = _counted(columns, pairs)
    for i, j in sorted(pairs | named):
        child, parent = columns[i], columns[j]
        # Keys counted from 1 contain one another by value alone (player 1..4000 within
        # event 1..40000), whether written as integers or as text: in a dense domain only
        # a name pointing at the key is evidence, and the measurement then decides.
        if not _by_value_alone(child, parent, own, j in counted):
            continue
        if (str(child), str(parent)) in looked_up:
            shared, share = looked_up[(str(child), str(parent))]
        elif (i, j) in named:
            shared, share = _compare_all(child, parent)
        else:
            shared, share = compare(child, parent)
        if share < MIN_CONTAINMENT or shared < MIN_SHARED:
            continue
        evidence = Evidence(
            child=str(child),
            parent=str(parent),
            shared=shared,
            containment=round(share, 4),
            sketch_level=child.shift
            if (str(child), str(parent)) in looked_up
            else max(child.shift, parent.shift),
        )
        (keyed if parent.unique else partial).append((child, parent, evidence))
    return keyed, partial


def composites(
    partial: list[Candidate],
    keyed: list[Candidate],
    reference: set[str],
    *,
    with_keys: bool = False,
    own: frozenset[str] = frozenset({"id"}),
) -> list[Relationship]:
    """Two or more columns of one reference table matched by distinct child columns of
    one child table.

    Without `with_keys`: non-unique columns, between tables no single column joins.
    With it: between tables a single column seemed to key, that column included. A
    column can look unique in the parent and still repeat (a product id reused across
    games); only measuring tells, and a composite whose column joins alone is dropped.

    Only reference tables qualify: between two large tables, shared code columns
    (status, OS, country) overlap without identifying a row.
    """
    keyed_tables = {(c.table_id, p.table_id) for c, p, _ in keyed}
    groups: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
    for child, parent, evidence in [*partial, *keyed] if with_keys else partial:
        # A candidate here passed find_candidates (a part of counted keys included).
        if not _by_value_alone(child, parent, own, _dense(parent)):
            continue  # counts and sequence numbers overlap without identifying anything
        tables = (child.table_id, parent.table_id)
        if parent.table_id in reference and (tables in keyed_tables) == with_keys:
            groups[tables].append((child, parent, evidence))
    relationships = []
    for (child_table, parent_table), items in groups.items():
        items.sort(key=lambda x: (-x[2].containment, -x[2].shared))
        chosen: list[Candidate] = []
        for item in items:
            if all(item[0].name != c.name and item[1].name != p.name for c, p, _ in chosen):
                chosen.append(item)
            if len(chosen) == MAX_COMPOSITE:
                break
        if len(chosen) >= 2:
            relationships.append(
                Relationship(
                    child_table=child_table,
                    parent_table=parent_table,
                    pairs=[Pair(child=c.name, parent=p.name) for c, p, _ in chosen],
                    evidence=[e for _, _, e in chosen],
                )
            )
    return relationships


def _compare_all(child: Column, parent: Column) -> tuple[int, float]:
    """compare() over every value the profiles hold, widespread ones included."""
    a = {v.value for v in child.profile.values if child.keeps(v.value)}
    b = {v.value for v in parent.profile.values if parent.keeps(v.value)}
    if not a:
        return 0, 0.0
    shared = len(a & b)
    return shared, shared / len(a)


def _integer(column: Column) -> bool:
    return column.profile.type.lower().startswith(("bigint", "int", "smallint", "tinyint"))


def _without_redundant_composites(relationships: list[Relationship]) -> list[Relationship]:
    """A composite is kept only if none of its child columns joins the parent alone."""
    alone = {
        (r.child_table, r.parent_table, r.pairs[0].child)
        for r in relationships
        if len(r.pairs) == 1 and r.status == "join"
    }
    return [
        r
        for r in relationships
        if len(r.pairs) == 1
        or not any((r.child_table, r.parent_table, p.child) in alone for p in r.pairs)
    ]


def best_per_child(candidates: list[Candidate]) -> list[Relationship]:
    """One relationship per (child column, parent table): the best-contained parent column."""
    best: dict[tuple[str, str], Candidate] = {}
    for child, parent, evidence in candidates:
        key = (str(child), parent.table_id)
        current = best.get(key)
        rank = (evidence.containment, evidence.shared)
        if current is None or rank > (current[2].containment, current[2].shared):
            best[key] = (child, parent, evidence)
    return [
        Relationship(
            child_table=child.table_id,
            parent_table=parent.table_id,
            pairs=[Pair(child=child.name, parent=parent.name)],
            evidence=[evidence],
        )
        for child, parent, evidence in best.values()
    ]


def key_sql(columns: list[str]) -> str:
    if len(columns) == 1:
        return f"CAST({ident(columns[0])} AS VARCHAR)"
    parts = ", ".join(f"COALESCE(CAST({ident(c)} AS VARCHAR), '')" for c in columns)
    return f"concat_ws(chr(31), {parts})"


def _and(where: str, conditions: list[Condition]) -> str:
    clauses = [f"{ident(c.column)} = {literal(c.value)}" for c in conditions]
    if not clauses:
        return where
    joined = " AND ".join(clauses)
    return f"{where} AND {joined}" if where else f" WHERE {joined}"


def _no_key(columns: list[str], marked: list[frozenset[str]], shapes: list[Shape | None]) -> str:
    """A row naming no key: a part NULL, one that names nothing (empty, or a placeholder
    such as "_", by profile.names_nothing: the same rule, in the query), one out of its
    column's shape (profile.Shape.fits, in the query), or one of the pair's known
    markers. A pair's two columns hold one domain: a marker of either is one of both."""
    parts = []
    for c, marks, shape in zip(columns, marked, shapes, strict=True):
        text = f"CAST({ident(c)} AS VARCHAR)"
        part = f"{ident(c)} IS NULL OR regexp_like({text}, {literal(NAMES_NOTHING_PATTERN)})"
        if marks:
            part += f" OR {text} IN ({', '.join(literal(v) for v in sorted(marks))})"
        if shape is not None:
            fits = " AND ".join(f"regexp_like({text}, {literal(p)})" for p in shape.patterns())
            part += f" OR NOT ({fits})"
        parts.append(part)
    return " OR ".join(parts)


def _fanout_parts(
    rel: Relationship,
    where_child: str,
    where_parent: str,
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
    rows: str = "cs",
) -> tuple[str, str, str]:
    """A pair's measurement in its parts: the child's rows read, their keys counted
    (from the rows read, named `rows`), and the parent's keys counted."""
    where_parent = _and(where_parent, rel.parent_conditions)
    child_db, child_table = rel.child_table.split(".", 1)
    parent_db, parent_table = rel.parent_table.split(".", 1)
    child_cols = [p.child for p in rel.pairs]
    parent_cols = [p.parent for p in rel.pairs]
    known = markers or {}
    marked = [
        known.get(rel.child_table, {}).get(p.child, frozenset())
        | known.get(rel.parent_table, {}).get(p.parent, frozenset())
        for p in rel.pairs
    ]
    shaped = shapes or {}
    child_shapes = [shaped.get(f"{rel.child_table}.{c}") for c in child_cols]
    parent_shapes = [shaped.get(f"{rel.parent_table}.{c}") for c in parent_cols]
    nulls = _no_key(child_cols, marked, child_shapes)
    selected = ", ".join(ident(c) for c in child_cols)
    # A parent's rows without a key (the users with no character, "_") are no key of it,
    # however many; a child's are rows naming none.
    keyed = f"NOT ({_no_key(parent_cols, marked, parent_shapes)})"
    where_parent = f"{where_parent} AND {keyed}" if where_parent else f" WHERE {keyed}"
    # The child side only estimates how much of it matches, so a bounded read will do;
    # the parent side is read whole, because a key must be unique across all of it.
    return (
        f"SELECT {selected} FROM {ident(child_db)}.{ident(child_table)}"
        f"{where_child} LIMIT {CHILD_MEASURE_ROWS}",
        f"SELECT CASE WHEN {nulls} THEN NULL ELSE {key_sql(child_cols)} END AS k, "
        f"count(*) AS f, count_if({nulls}) AS nulls FROM {rows} GROUP BY 1",
        f"SELECT {key_sql(parent_cols)} AS k, count(*) AS f "
        f"FROM {ident(parent_db)}.{ident(parent_table)}{where_parent} GROUP BY 1",
    )


def fanout_sql(
    rel: Relationship,
    where_child: str,
    where_parent: str,
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
) -> str:
    """`shapes`: each column's shape ("table.column"), where it has one."""
    child, keys, parent = _fanout_parts(rel, where_child, where_parent, markers, shapes)
    return (
        f"WITH cs AS ({child}), c AS ({keys}), p AS ({parent}) "
        "SELECT coalesce(sum(c.f), 0), coalesce(sum(p.f), 0), "
        "coalesce(sum(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(sum(CASE WHEN c.k IS NOT NULL THEN p.f END), 0), "
        "coalesce(sum(c.f * p.f), 0), "
        "coalesce(max(CASE WHEN c.k IS NOT NULL THEN p.f END), 0), "
        "coalesce(max(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(sum(c.nulls), 0), "
        "coalesce(max(p.f), 0), "
        "coalesce(count_if(p.f > 1), 0) "
        "FROM c FULL OUTER JOIN p ON c.k = p.k"
    )


# How many children of one parent key are measured in one query: each reads as many
# as CHILD_MEASURE_ROWS of its rows, so a batch reads up to FANOUT_BATCH times that.
FANOUT_BATCH = 16
# Athena's longest query, in bytes: a batch longer is measured in halves.
QUERY_BYTES = 262_144


def batch_fanout_sql(
    rels: list[Relationship],
    filters: dict[str, str],
    markers: Markers | None = None,
    shapes: dict[str, Shape | None] | None = None,
) -> str:
    """The measurements of relationships to one parent key (fanout_sql's each), the
    parent read once: Trino plans a CTE where it is referenced, so every relation here
    is referenced once. A row per relationship (`n`, from 0) with its own figures, and
    one (`whole` = 1) with the parent's (batch_measurements reads them)."""
    reads, stacked, parent = [], [], ""
    for n, rel in enumerate(rels):
        child, keys, parent = _fanout_parts(
            rel,
            filters.get(rel.child_table, ""),
            filters.get(rel.parent_table, ""),
            markers,
            shapes,
            rows=f"cs{n}",
        )
        reads.append(f"cs{n} AS ({child}), c{n} AS ({keys})")
        stacked.append(f"SELECT {n} AS n, k, f, nulls FROM c{n}")
    return (
        f"WITH p AS ({parent}), "
        "pg AS (SELECT k, f, sum(f) OVER () AS total, max(f) OVER () AS widest, "
        "count_if(f > 1) OVER () AS repeated FROM p), "
        f"{', '.join(reads)}, c_all AS ({' UNION ALL '.join(stacked)}), "
        "j AS (SELECT c_all.n, c_all.k AS ck, c_all.f AS cf, c_all.nulls, pg.k AS pk, "
        "pg.f AS pf, pg.total, pg.widest, pg.repeated "
        "FROM c_all FULL OUTER JOIN pg ON c_all.k = pg.k) "
        "SELECT grouping(n), n, coalesce(sum(cf), 0), "
        "coalesce(sum(CASE WHEN pk IS NOT NULL THEN cf END), 0), "
        "coalesce(sum(CASE WHEN ck IS NOT NULL THEN pf END), 0), "
        "coalesce(sum(cf * pf), 0), "
        "coalesce(max(CASE WHEN ck IS NOT NULL THEN pf END), 0), "
        "coalesce(max(CASE WHEN pk IS NOT NULL THEN cf END), 0), "
        "coalesce(sum(nulls), 0), "
        "coalesce(max(total), 0), coalesce(max(widest), 0), coalesce(max(repeated), 0) "
        "FROM j GROUP BY GROUPING SETS ((n), ())"
    )


def batch_measurements(rows: list[list[str | None]], count: int) -> list[list[int]]:
    """batch_fanout_sql's rows as fanout_sql's row, one per relationship in its order."""
    whole = [1, 0] + [0] * 10
    by_n: dict[int, list[int]] = {}
    for row in rows:
        values = [int(v or 0) for v in row]
        if values[0] == 1:
            whole = values
        elif row[1] is not None:  # the parent's keys no child names: none of theirs
            by_n[values[1]] = values
    total, widest, repeated = whole[9:12]
    measured = []
    for n in range(count):
        child, matched, parent_matched, joined, most_parent, most_child, nulls = by_n.get(
            n, [0, n] + [0] * 10
        )[2:9]
        measured.append(
            [
                *(child, total, matched, parent_matched, joined),
                *(most_parent, most_child, nulls, widest, repeated),
            ]
        )
    return measured


# Two unique keys of one name are one subject's rows (a user and its 1:1 extension) when
# each holds nearly every key of the other.
MUTUAL = 0.9


def extends(child: str, parent: str) -> bool:
    """Whether one table's name extends the other's: user_detail, user_profile or
    user_ext of user (users), either way round."""

    def stems(name: str) -> set[str]:
        name = name.lower()
        return {name, _singular(name)}

    for a, b in ((child, parent), (parent, child)):
        if any(x.startswith(f"{y}_") for x in stems(a) for y in stems(b)):
            return True
    return False


def witnesses(relationships: list[Relationship]) -> set[frozenset[str]]:
    """Pairs of tables a third names by one column holding the same subject in both: a
    column of the name measured to repeat its keys (each event of a user: N:1) joined
    to both (the user master and its extension). Two lists numbered alike have none."""
    parents: dict[str, set[str]] = defaultdict(set)
    for r in relationships:
        if r.status != "join" or r.cardinality != "N:1" or len(r.pairs) != 1:
            continue
        if r.parent_conditions:
            continue
        [pair] = r.pairs
        if pair.child.lower() != pair.parent.lower():
            continue
        parents[f"{r.child_table}.{pair.child}"].add(r.parent_table)
    return {frozenset((a, b)) for held in parents.values() for a in held for b in held if a != b}


def two_own_keys(
    rel: Relationship,
    own: frozenset[str],
    rows: dict[str, int] | None = None,
    witnessed: set[frozenset[str]] | None = None,
) -> None:
    """A measured 1:1 between two columns of a name tables give their own row number
    (seq, id): a join only if each holds nearly every key of the other (the child's keys
    found in the parent, as many rows on both sides: `rows`, the tables' own counts, as
    the measurement reads a bounded part of the child) and something beside the values
    says they are one subject's rows: one table's name extends the other's (user_detail
    of user), or a third table names both by the column (`witnessed`: a user's events
    joined to the user master and to its extension). Values alone cannot tell such an
    extension from two lists numbered alike (status and grade, both 1 to 5): without
    either it stays a shared domain, for a person to decide."""
    m = rel.measurement
    if rel.status != "join" or rel.cardinality != "1:1" or m is None or len(rel.pairs) != 1:
        return
    [pair] = rel.pairs
    name = pair.child.lower()
    if name != pair.parent.lower() or name not in own:
        return
    child_size, parent_size = ((rows or {}).get(t) for t in (rel.child_table, rel.parent_table))
    if child_size and parent_size:
        alike = min(child_size, parent_size) / max(child_size, parent_size)
    else:
        alike = m.parent_matched_rows / m.parent_rows if m.parent_rows else 0.0
    mutual = m.named_containment >= MUTUAL and alike >= MUTUAL
    child_name, parent_name = rel.child_table.split(".")[-1], rel.parent_table.split(".")[-1]
    said = extends(child_name, parent_name) or (
        frozenset((rel.child_table, rel.parent_table)) in (witnessed or set())
    )
    if mutual and said:
        return
    rel.status = "shared_domain"
    rel.why = (
        f"두 테이블이 각자 행 번호를 같은 이름({pair.child})으로 매깁니다. 한 테이블이 다른 "
        "테이블의 확장(같은 대상의 행)인지 이름으로도 알 수 없어 잇지 않았습니다. 확장이라면 "
        "사람이 정해 주세요."
        if mutual
        else f"두 테이블이 각자 행 번호를 같은 이름({pair.child})으로 매기고, 키가 서로를 거의 "
        "다 덮지 않아 한쪽이 다른 쪽을 가리키지 않습니다."
    )


def judge(rel: Relationship, m: Measurement) -> None:
    rel.measurement = m
    if m.child_matched_rows == 0:
        rel.status, rel.cardinality = "shared_domain", "unknown"
        return
    # One parent row per reference only if no key repeats in the whole parent: a key
    # the sampled child did not name may be named by the rest of it.
    one_parent = m.max_parent_rows_per_child_key <= 1 and (m.max_rows_per_parent_key or 0) <= 1
    one_child = m.max_child_rows_per_parent_key <= 1
    rel.cardinality = "1:1" if one_parent and one_child else "N:1" if one_parent else "N:M"
    # A join must find a parent for most child rows naming one (a row naming none is
    # optional, not missing); a few coincidental hits are not one.
    found = m.named_containment
    covered = found >= MIN_CONTAINMENT or (
        found >= PARTIAL_CONTAINMENT and m.parent_matched_rows >= PARTIAL_PARENT_KEYS
    )
    rel.status = "join" if one_parent and covered else "shared_domain"
    rel.inner_safe = m.child_containment >= INNER_SAFE
    repeated = m.parent_duplicate_keys or 0
    if covered and not one_parent and repeated:
        rel.why = (
            f"{rel.parent_table}의 키 {repeated}개가 두 행 이상이라 한 행에 하나의 부모로 "
            f"잇지 않습니다 (한 키에 최대 {m.max_rows_per_parent_key}행)."
        )
    elif covered and not one_parent:
        rel.why = "자식 행의 키 하나에 부모 행이 여럿이라 한 행에 하나의 부모로 잇지 않습니다."


def _day(value: str) -> date | None:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    if re.fullmatch(r"\d{8}", value):
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    return None


def _as_written(example: str, day: date) -> str:
    return day.isoformat() if "-" in example else day.strftime("%Y%m%d")


def date_key(table: TableProfile) -> tuple[str, str] | None:
    """The table's one date partition key and its newest value, when it has one."""
    pin = table.partition
    if pin is None or len(pin.temporal_keys) != 1:
        return None
    key = pin.temporal_keys[0]
    value = pin.values.get(key, "")
    return (key, value) if _day(value) else None


def alignment_sql(
    rel: Relationship,
    child: tuple[str, str],
    parent: tuple[str, str],
    days: list[str],
    quoted: bool,
) -> str:
    """Over a few recent days: child rows, those whose key finds a parent row of the same
    day, the most parent rows one (key, day) has, and how many days the child holds."""
    child_db, child_table = rel.child_table.split(".", 1)
    parent_db, parent_table = rel.parent_table.split(".", 1)
    listed = ", ".join(literal(d) if quoted else d for d in days)
    child_key, parent_key = (
        key_sql([p.child for p in rel.pairs]),
        key_sql([p.parent for p in rel.pairs]),
    )
    where_parent = _and(f" WHERE {ident(parent[0])} IN ({listed})", rel.parent_conditions)
    return (
        f"WITH c AS (SELECT {child_key} AS k, CAST({ident(child[0])} AS VARCHAR) AS d, "
        f"count(*) AS f FROM {ident(child_db)}.{ident(child_table)} "
        f"WHERE {ident(child[0])} IN ({listed}) GROUP BY 1, 2), "
        f"p AS (SELECT {parent_key} AS k, CAST({ident(parent[0])} AS VARCHAR) AS d, "
        f"count(*) AS f FROM {ident(parent_db)}.{ident(parent_table)}{where_parent} GROUP BY 1, 2) "
        "SELECT coalesce(sum(c.f), 0), "
        "coalesce(sum(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(max(p.f), 0), count(DISTINCT c.d) "
        "FROM c LEFT JOIN p ON c.k = p.k AND c.d = p.d"
    )


def align(
    rel: Relationship,
    profiles: dict[str, TableProfile],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> None:
    """A join between two daily tables is checked day by day: if the parent holds one
    row per key each day and the child still finds it on earlier days, the join pairs
    the days too. Otherwise a question over a period would attach every day of the child
    to the parent's newest day."""
    if rel.status != "join" or rel.measurement is None:
        return
    child_profile, parent_profile = profiles.get(rel.child_table), profiles.get(rel.parent_table)
    child = date_key(child_profile) if child_profile else None
    parent = date_key(parent_profile) if parent_profile else None
    if child is None or parent is None:
        return
    child_day, parent_day = _day(child[1]), _day(parent[1])
    assert child_day is not None and parent_day is not None  # date_key keeps only a day
    newest = min(child_day, parent_day)
    days = [_as_written(child[1], newest - timedelta(days=n)) for n in range(ALIGN_DAYS)]
    # Written the way the table's own filter writes it: quoted, or a number.
    quoted = "'" in filters.get(rel.child_table, "'")
    try:
        values = [
            int(v or 0) for v in query(alignment_sql(rel, child, parent, days, quoted)).rows[0]
        ]
    except QueryFailed as error:
        rel.error = f"날짜 맞춤을 재지 못함: {str(error)[:300]}"
        return
    rows, matched, most, seen = values
    coverage = matched / rows if rows else 0.0
    if seen >= 2 and most <= 1 and coverage >= rel.measurement.child_containment - ALIGN_TOLERANCE:
        rel.aligned_on = Pair(child=child[0], parent=parent[0])
        rel.aligned_coverage = round(coverage, 4)


DICTIONARY_MAX_ROWS = 20_000
DICTIONARY_MAX_SCOPE = 500


def is_reference(table: TableProfile) -> bool:
    """Small tables read whole (no date pinned): code dictionaries and reference masters."""
    return (
        table.status in {"profiled", "partial"}
        and (table.partition is None or not table.partition.temporal_keys)
        and table.partition_rows is not None
        and 0 < table.partition_rows <= DICTIONARY_MAX_ROWS
    )


# A day's copy is loaded within minutes; the rows of a log happened across the day.
LOG_SPAN = timedelta(hours=1)
_STAMP = re.compile(r"^(\d{4})-?(\d{2})-?(\d{2})[ T](\d{2}):(\d{2})")


def _stamp(value: str) -> datetime | None:
    found = _STAMP.match(value)
    if not found:
        return None
    try:
        year, month, day, hour, minute = (int(g) for g in found.groups())
        return datetime(year, month, day, hour, minute)
    except ValueError:
        return None


def logs_its_day(table: TableProfile) -> bool:
    """A dated table whose rows are stamped across the day it holds is a log of that
    day's events. A dimension reloaded daily carries dates from its history, and load
    stamps a few minutes apart."""
    key = date_key(table)
    if key is None:
        return False
    day = _day(key[1])
    assert day is not None
    for column in table.columns:
        if column.name == key[0] or not column.values:
            continue
        stamps = [_stamp(v.value) for v in column.values]
        if None in stamps:
            continue
        times = [t for t in stamps if t is not None]
        on_day = all(abs((t.date() - day).days) <= 1 for t in times)
        if on_day and max(times) - min(times) >= LOG_SPAN:
            return True
    return False


def is_dictionary(table: TableProfile) -> bool:
    """Small enough to read whole for code groups: its newest partition, when it has
    dated partitions (a dimension reloaded every day is a dictionary too; a small log of
    one day's events is not)."""
    return (
        table.status in {"profiled", "partial"}
        and table.partition_rows is not None
        and 0 < table.partition_rows <= DICTIONARY_MAX_ROWS
        and not logs_its_day(table)
    )


def dictionary_tables(profiles: Iterable[TableProfile]) -> list[TableProfile]:
    return [p for p in profiles if is_dictionary(p)]


# Numbers this short fit inside any sequence of numeric codes: sharing them binds nothing.
# Longer ones (2000001) are identifiers like any other.
SHORT_NUMBER_DIGITS = 3


def short_numbers(values: Iterable[str]) -> bool:
    return all(
        v.lstrip("-").isdigit() and len(v.lstrip("-")) <= SHORT_NUMBER_DIGITS for v in values
    )


def dictionary_sql(table: TableProfile, where: str = "") -> str:
    columns = ", ".join(f"CAST({ident(c.name)} AS VARCHAR)" for c in table.columns)
    return (
        f"SELECT {columns} FROM {ident(table.database)}.{ident(table.table)}{where}"
        f" LIMIT {DICTIONARY_MAX_ROWS}"
    )


def _reads_other(group: dict[str, int], picked: dict[str, int], values: set[str]) -> bool:
    """Whether `group` reads another dictionary row than `picked` for one of `values`."""
    return any(v in group and group[v] != picked.get(v) for v in values)


def _ascii_identifier(profile: ColumnProfile) -> bool:
    return all(v.value.isascii() and " " not in v.value for v in profile.values)


def group_of(
    rel: Relationship,
    dictionary: TableProfile,
    rows: list[list[str | None]],
    columns: list[Column],
    markers: Markers | None = None,
) -> Condition | None:
    """The group of a dictionary a key into it belongs to, when the key repeats across
    its groups (a country code of two games' lists) but not within one: a column fixed
    to one value under which the key is unique and which holds the child's values
    best (the least-held of its columns, the most). None: no such group."""
    names = [c.name for c in dictionary.columns]
    position = {name: i for i, name in enumerate(names)}
    if any(p.parent not in position for p in rel.pairs):
        return None
    parents = [position[p.parent] for p in rel.pairs]
    marked = (markers or {}).get(f"{dictionary.database}.{dictionary.table}", {})
    by_name = {str(c): c for c in columns}
    child_ids = [f"{rel.child_table}.{p.child}" for p in rel.pairs]
    if any(c not in by_name or not by_name[c].values for c in child_ids):
        return None
    children = [by_name[c] for c in child_ids]
    partition_keys = set(dictionary.partition.last if dictionary.partition else {})
    found: list[tuple[tuple[float, int, int], Condition]] = []
    for i, column in enumerate(dictionary.columns):
        if (
            i in parents
            or not (2 <= column.distinct <= DICTIONARY_MAX_SCOPE)
            or not _key_like(column)
        ):
            continue
        groups: dict[str, list[list[str | None]]] = defaultdict(list)
        for row in rows:
            held_value = row[i]
            if held_value is not None and not no_value(
                held_value, marked.get(column.name, frozenset())
            ):
                groups[held_value].append(row)
        for value, members in groups.items():
            keys = [tuple(r[j] for j in parents) for r in members]
            if len(set(keys)) != len(keys):
                continue  # the key repeats within the group too
            held = min(
                len(child.values & {r[j] for r in members}) / len(child.values)
                for child, j in zip(children, parents, strict=True)
            )
            if held < PARTIAL_CONTAINMENT:
                continue
            preference = (held, int(column.name in partition_keys), -len(members))
            found.append((preference, Condition(column=column.name, value=value)))
    found.sort(key=lambda f: f[0], reverse=True)
    if not found:
        return None
    # Two groups holding the child's values alike are not chosen between: which the
    # key belongs to is not measured, only guessed (another column naming the same
    # groups, a group id and its name, is the same group: one of them is kept).
    rivals = [f for f in found if f[0][0] == found[0][0][0]]
    kept = {_members(rows, position[c.column], c.value) for _, c in rivals}
    return found[0][1] if len(kept) == 1 else None


def _members(rows: list[list[str | None]], index: int, value: str) -> frozenset[int]:
    return frozenset(n for n, row in enumerate(rows) if row[index] == value)


def scoped_candidates(
    columns: list[Column],
    dictionary: TableProfile,
    rows: list[list[str | None]],
    joined: set[tuple[str, str]],
    markers: Markers | None = None,
    ambiguous: list[str] | None = None,
) -> list[Relationship]:
    """Child domains that are the codes of one group of a dictionary table.

    A group is a scope: one column (or the table's categorical partition keys
    together) fixed to one value. Within the group the codes must be unique. A small
    complete child domain contained in one group joins with that group as a condition.
    `joined` holds (child column, parent table) pairs already related by a plain key.

    A child of numbers takes its group only when the evidence picks it: the Wilson lower
    bound of the group's share of its values above the share of every rival, a group
    that would read another dictionary row (another label) for a value it holds (5 of 5
    against 1 of 5 picks; 3 of 3 against another 3 of 3, or 2 of 3, does not). A group
    holding a code twice is no rival: no value is read through it, its row not one (an
    attribute of every row, a use flag of Y, holds every code twice over; counted, every
    column of numbers would be ambiguous, 324 such groups on one warehouse's dictionary). Numbers
    are codes of many groups alike (10001), so neither the first group nor the smallest
    is taken for it: the column takes none, appended to `ambiguous` (DOMAIN_AMBIGUOUS
    and the column), and stays a plain code.
    """
    names = [c.name for c in dictionary.columns]
    table_id = f"{dictionary.database}.{dictionary.table}"
    known = (markers or {}).get(table_id, {})
    marked = [known.get(name, frozenset()) for name in names]
    position = {name: i for i, name in enumerate(names)}
    single = [
        (i,)
        for i, c in enumerate(dictionary.columns)
        if 2 <= c.distinct <= DICTIONARY_MAX_SCOPE and _key_like(c)
    ]
    partition_keys = tuple(
        position[k]
        for k in (dictionary.partition.last if dictionary.partition else {})
        if k in position
    )
    scopes: list[tuple[int, ...]] = [
        *single,
        *([partition_keys] if len(partition_keys) > 1 else []),
    ]
    codes = [i for i, c in enumerate(dictionary.columns) if _key_like(c) and c.distinct > 1]

    def preference(scope: tuple[int, ...]) -> tuple[int, int]:
        """Partition keys first, then identifier-like columns (ids over display names)."""
        in_partition = all(i in partition_keys for i in scope)
        identifier = all(_ascii_identifier(dictionary.columns[i]) for i in scope)
        return (int(in_partition), int(identifier))

    # Each group: its codes, each with the dictionary row it reads (a code twice in one
    # group reads two: the group is duplicated, and no key into it).
    groups: dict[tuple[tuple[int, ...], tuple[str, ...], int], dict[str, int]] = defaultdict(dict)
    duplicated: set[tuple[tuple[int, ...], tuple[str, ...], int]] = set()
    for at, row in enumerate(rows):
        for scope in scopes:
            scope_values = tuple(
                v for i in scope if (v := row[i]) is not None and not no_value(v, marked[i])
            )
            if len(scope_values) != len(scope):
                continue
            for c_index in codes:
                code = row[c_index]
                if c_index in scope or code is None:
                    continue
                key = (scope, scope_values, c_index)
                if code in groups[key]:
                    duplicated.add(key)
                groups[key][code] = at
    found = []
    for child in columns:
        if child.table_id == table_id or not child.complete or len(child.values) < 2:
            continue
        if (str(child), table_id) in joined:
            continue
        best = None
        shares: list[tuple[float, dict[str, int]]] = []
        for key, group in groups.items():
            if key in duplicated:
                continue
            if short_numbers(child.values) and all(v.lstrip("-").isdigit() for v in group):
                continue
            shared = len(child.values & group.keys())
            share = shared / len(child.values)
            if shared:
                shares.append((share, group))
            if shared >= 2 and share >= 0.9:
                rank = (share, preference(key[0]), -len(group))
                if best is None or rank > best[0]:
                    best = (rank, key, shared, share)
        if best and all(v.lstrip("-").isdigit() for v in child.values):
            # A rival reads another row than the picked group for a value the column holds
            # (another label): a group reading the same rows (the same group named by its
            # id or its name, a level of a hierarchy over or under it) is no rival.
            picked = groups[best[1]]
            low = wilson(best[2], len(child.values))[0]
            if any(
                share >= low and _reads_other(group, picked, child.values)
                for share, group in shares
            ):
                if ambiguous is not None:
                    ambiguous.append(f"{DOMAIN_AMBIGUOUS} {child}")
                best = None
        if best:
            _, (scope, scope_values, c_index), shared, share = best
            found.append(
                Relationship(
                    child_table=child.table_id,
                    parent_table=table_id,
                    pairs=[Pair(child=child.name, parent=names[c_index])],
                    evidence=[
                        Evidence(
                            child=str(child),
                            parent=f"{table_id}.{names[c_index]}",
                            shared=shared,
                            containment=round(share, 4),
                            sketch_level=0,
                        )
                    ],
                    parent_conditions=[
                        Condition(column=names[i], value=v)
                        for i, v in zip(scope, scope_values, strict=True)
                    ],
                )
            )
    return found


# Words that say what kind of column it is, not what it holds: sharing one names nothing.
_KIND_WORDS = frozenset(
    {"id", "cd", "code", "type", "yn", "nm", "name", "dt", "date", "no", "key", "flag", "div"}
)
AXIS_MAX_VALUES = 200
AXIS_OVERLAP = 0.6


class Axis(BaseModel):
    """Two columns of different tables holding the same values with no key between them."""

    table: str
    column: str
    other_table: str
    other_column: str
    shared: int
    overlap: float


def _words(name: str) -> set[str]:
    return {w for w in name.lower().split("_") if w and w not in _KIND_WORDS}


def shared_axes(columns: list[Column], relationships: list[Relationship]) -> list[Axis]:
    """Columns of two tables that hold the same small set of values and whose names
    share a word (channel, acquisition_channel): where figures of the two tables meet, a
    breakdown by one reads as the other. Keys and joined columns are not axes; the
    values are the profile's, so nothing is queried."""
    joined = {
        frozenset({(r.child_table, p.child), (r.parent_table, p.parent)})
        for r in relationships
        for p in r.pairs
    }
    eligible = [
        c
        for c in columns
        if c.complete and 2 <= len(c.values) <= AXIS_MAX_VALUES and not c.unique and _words(c.name)
    ]
    axes = []
    for i, a in enumerate(eligible):
        for b in eligible[i + 1 :]:
            if a.table_id == b.table_id or (_integer(a) and _integer(b)):
                continue
            if not _words(a.name) & _words(b.name):
                continue
            if frozenset({(a.table_id, a.name), (b.table_id, b.name)}) in joined:
                continue
            shared = len(a.values & b.values)
            overlap = shared / min(len(a.values), len(b.values))
            if shared >= 2 and overlap >= AXIS_OVERLAP:
                axes.append(
                    Axis(
                        table=a.table_id,
                        column=a.name,
                        other_table=b.table_id,
                        other_column=b.name,
                        shared=shared,
                        overlap=round(overlap, 4),
                    )
                )
    return axes


@dataclass
class LinkResult:
    relationships: list[Relationship]
    # Columns of different tables that read as one breakdown where their figures meet.
    shared_axes: list[Axis] = field(default_factory=list)
    widespread_values: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # The columns of numbers two groups of a dictionary hold alike, given no domain
    # (DOMAIN_AMBIGUOUS, scoped_candidates).
    ambiguous_domains: list[str] = field(default_factory=list)
    # Every row of each small reference table read for code groups, keyed by table id;
    # columns follow that table's profile.
    dictionary_rows: dict[str, list[list[str | None]]] = field(default_factory=dict)
    # What the stage scanned, by the kind of query: sketch, lookup, dictionary, fanout,
    # align (the cost of each read, to be seen per analysis).
    scanned: dict[str, int] = field(default_factory=dict)


def discover(
    profiles: list[TableProfile],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
    *,
    measure: bool = True,
    markers: Markers | None = None,
) -> LinkResult:
    """`markers`: each column's "no value" markers the knowledge in force knows (confirmed
    or proposed), beside the values that name nothing."""
    scanned: dict[str, int] = defaultdict(int)
    lock = threading.Lock()
    # Each stage's time, and what it worked on: what the stage costs as the tables grow.
    spent: dict[str, int] = defaultdict(int)
    last = time.monotonic()

    def lap(stage: str) -> None:
        nonlocal last
        now = time.monotonic()
        spent[stage] += int((now - last) * 1000)
        last = now

    def reading(kind: str) -> Callable[[str], QueryResult]:
        def run_query(sql: str) -> QueryResult:
            result = query(sql)
            with lock:
                scanned[kind] += result.scanned_bytes
            return result

        return run_query

    columns = candidate_columns(profiles, markers)
    shapes = {
        f"{p.database}.{p.table}.{c.name}": dominant_shape(c) for p in profiles for c in p.columns
    }
    errors = fill_sketches(columns, filters, reading("sketch")) if measure else []
    lap("sketch")
    widespread = drop_widespread(columns)
    looked_up: Lookups = {}
    if measure:
        looked_up, missed = look_up_thin(columns, filters, reading("lookup"))
        errors += missed
    lap("lookup")
    dictionary_rows: dict[str, list[list[str | None]]] = {}
    ambiguous_domains: list[str] = []
    keyed, partial = find_candidates(columns, looked_up)
    reference = {f"{p.database}.{p.table}" for p in profiles if is_reference(p)}
    own = row_numbers(columns)
    relationships = best_per_child(keyed) + composites(partial, keyed, reference, own=own)
    lap("candidates")
    if measure:
        joined = {
            (f"{r.child_table}.{p.child}", r.parent_table) for r in relationships for p in r.pairs
        }
        relationships += composites(partial, keyed, reference, with_keys=True, own=own)
        for dictionary in dictionary_tables(profiles):
            try:
                table_id = f"{dictionary.database}.{dictionary.table}"
                rows = reading("dictionary")(
                    dictionary_sql(dictionary, filters.get(table_id, ""))
                ).rows
            except QueryFailed as error:
                errors.append(f"{dictionary.database}.{dictionary.table}: {error}")
                continue
            dictionary_rows[f"{dictionary.database}.{dictionary.table}"] = rows
            relationships += scoped_candidates(
                columns, dictionary, rows, joined, markers, ambiguous_domains
            )
    lap("dictionary")
    measured = len(relationships)
    regrouped: list[Relationship] = []
    again: list[Relationship] = []
    if measure:

        def measure_one(rel: Relationship, values: list[int]) -> None:
            judge(
                rel,
                Measurement(
                    child_rows=values[0],
                    parent_rows=values[1],
                    child_matched_rows=values[2],
                    parent_matched_rows=values[3],
                    joined_rows=values[4],
                    max_parent_rows_per_child_key=values[5],
                    max_child_rows_per_parent_key=values[6],
                    child_null_key_rows=values[7],
                    max_rows_per_parent_key=values[8],
                    parent_duplicate_keys=values[9],
                ),
            )

        # Asked again after a wait while the source's engine turns it away (transient).
        ask = retrying(reading("fanout"))

        def run(rel: Relationship) -> None:
            sql = fanout_sql(
                rel,
                filters.get(rel.child_table, ""),
                filters.get(rel.parent_table, ""),
                markers,
                shapes,
            )
            try:
                values = [int(v or 0) for v in ask(sql).rows[0]]
            except QueryFailed as error:
                rel.status, rel.error = "failed", str(error)[:500]
                rel.turned_away = bool(error.transient)
                return
            measure_one(rel, values)

        def measure_all(rels: list[Relationship]) -> None:
            """Every relationship measured: those of one parent key together, up to
            FANOUT_BATCH in a query, the parent read once. A batch that fails:
            - transient (the source's quota or capacity): asked again as it was, after a
              wait (ask); still turned away, each of its relationships fails turned away
              with that refusal (no verdict), rather than sending the engine more queries;
            - too long for Athena (QUERY_BYTES), or failed for itself (a type, memory,
              the time it took): measured in halves, each half the same way;
            - one relationship alone: its own query, failing with its own error."""
            by_parent: dict[str, list[Relationship]] = defaultdict(list)
            for rel in rels:
                where = (filters.get(rel.child_table, ""), filters.get(rel.parent_table, ""))
                by_parent[_fanout_parts(rel, *where, markers, shapes)[2]].append(rel)
            batches = [
                group[start : start + FANOUT_BATCH]
                for group in by_parent.values()
                for start in range(0, len(group), FANOUT_BATCH)
            ]

            def halves(batch: list[Relationship]) -> None:
                half = len(batch) // 2
                measure_batch(batch[:half])
                measure_batch(batch[half:])

            def measure_batch(batch: list[Relationship]) -> None:
                if len(batch) == 1:
                    run(batch[0])
                    return
                sql = batch_fanout_sql(batch, filters, markers, shapes)
                if len(sql.encode()) > QUERY_BYTES:
                    halves(batch)
                    return
                try:
                    rows = ask(sql).rows
                except QueryFailed as error:
                    if error.transient:
                        for rel in batch:
                            rel.status, rel.error = "failed", str(error)[:500]
                            rel.turned_away = True
                    else:
                        halves(batch)
                    return
                for rel, values in zip(batch, batch_measurements(rows, len(batch)), strict=True):
                    measure_one(rel, values)

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(measure_batch, batches))

        measure_all(relationships)
        # A key into a dictionary that repeats across its groups: measured again within
        # the group it belongs to.
        profiled = {f"{p.database}.{p.table}": p for p in profiles}
        for rel in relationships:
            m = rel.measurement
            if (
                rel.status == "shared_domain"
                and not rel.parent_conditions
                and rel.parent_table in dictionary_rows
                and m is not None
                and (m.parent_duplicate_keys or 0) > 0
            ):
                group = group_of(
                    rel,
                    profiled[rel.parent_table],
                    dictionary_rows[rel.parent_table],
                    columns,
                    markers,
                )
                if group is not None:
                    rel.parent_conditions = [group]
                    rel.why = ""
                    regrouped.append(rel)
        measure_all(regrouped)
        # A code column kept from a dictionary's groups by a composite that measured no
        # join (formed on a few sketched values) is looked for again among the groups the
        # dictionary is partitioned by: its own split into code groups.
        failed = {
            (f"{r.child_table}.{p.child}", r.parent_table)
            for r in relationships
            if len(r.pairs) > 1 and r.status != "join"
            for p in r.pairs
        }
        for dictionary in dictionary_tables(profiles):
            table_id = f"{dictionary.database}.{dictionary.table}"
            split = set(dictionary.partition.last) if dictionary.partition else set()
            if table_id not in dictionary_rows or not split:
                continue
            again += [
                r
                for r in scoped_candidates(
                    columns,
                    dictionary,
                    dictionary_rows[table_id],
                    joined - failed,
                    markers,
                    ambiguous_domains,
                )
                if (f"{r.child_table}.{r.pairs[0].child}", table_id) in failed
                and {c.column for c in r.parent_conditions} <= split
            ]
        measure_all(again)
        relationships += again
        lap("fanout")
        table_rows = {
            f"{p.database}.{p.table}": p.partition_rows for p in profiles if p.partition_rows
        }
        witnessed = witnesses(relationships)
        for rel in relationships:
            two_own_keys(rel, own, table_rows, witnessed)
        relationships = _without_redundant_composites(relationships)
        unconfirm_dense_keys(relationships, columns, own)
        by_id = {f"{p.database}.{p.table}": p for p in profiles}

        def check(rel: Relationship) -> None:
            align(rel, by_id, filters, reading("align"))

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(check, relationships))
        lap("align")
    line = {
        "tables": len(profiles),
        "columns": len(columns),
        "keyed": len(keyed),
        "partial": len(partial),
        "measured": measured,
        "regrouped": len(regrouped),
        "again": len(again),
        "aligned": len(relationships) if measure else 0,
        "ms": dict(spent),
    }
    log.info("link.candidates %s", json.dumps(line, sort_keys=True))
    relationships.sort(key=lambda r: (r.status != "join", r.child_table, r.parent_table))
    return LinkResult(
        relationships=relationships,
        shared_axes=shared_axes(columns, relationships),
        widespread_values=widespread[:200],
        errors=errors,
        ambiguous_domains=sorted(set(ambiguous_domains)),
        dictionary_rows=dictionary_rows,
        scanned=dict(scanned),
    )
