"""What a query will scan, estimated from the SQL a compiler wrote and the knowledge's sizes,
before it runs (e5, 2026-10-03; customer-017). Each table
the SQL reads, the partitions its own select keeps of it (the key bounded by `=`, `in`,
`between`, `>=`/`>` or `<=`/`<`; else every partition the knowledge holds), times its
bytes per partition: the columns the query reads of it where the analysis measured them
(column_bytes, a columnar table), else the whole partition (partition_bytes).

Neither is a lower bound: a columnar format's row-group statistics let Athena skip what a
pushed-down condition rules out, so even the columns' bytes may be more than it scans. A
question is refused before it runs only by a measured read times its table's validated
floor (TableKnowledge.scan_floor: the least ratio of Athena's DataScannedInBytes to this
estimate over the table's logged answers, the analysis's validation; e5's ruling of
2026-10-03, BRIEF §3.5). An unvalidated or unmeasured read refuses nothing, and a read
whose key bounds cannot be read (a function on the key, an OR of ranges, SQL that does not
parse) counts every partition and refuses nothing, never dropped from the sum.
"""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

import sqlglot
from pydantic import BaseModel
from sqlglot import exp

from knoria_core.knowledge.days import day_of, earliest_day, newest_day
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.sqltree import DIALECT

# The bytes a question's query may scan: the answer path refuses a query whose estimate is
# surely more before it runs, and Athena stops one scanning more while it runs
# (knoria_api.settings.question_scan_limit_bytes, the same default).
QUESTION_SCAN_BUDGET_BYTES = 20 * 1024**3


@dataclass(frozen=True)
class TableRead:
    table: str
    partitions: int | None  # None: not known how many
    bytes: int | None  # None: no size known
    measured: bool  # by the columns read (column_bytes), its key's bounds read
    start: date | None = None
    end: date | None = None
    floor: float | None = None  # the table's validated scan_floor, when measured
    # Its partitions kept by the query's days (its key's bounds, or a counted row's day):
    # a narrower period reads fewer. False: every partition, whatever the period.
    by_days: bool = False

    @property
    def refusing(self) -> float:
        """The bytes this read is sure to scan: measured, times its validated floor."""
        if not self.measured or self.floor is None or self.bytes is None:
            return 0.0
        return self.bytes * self.floor


@dataclass(frozen=True)
class Estimate:
    reads: tuple[TableRead, ...]
    # The SQL did not parse: nothing is known of it, and nothing refuses.
    unparsed: bool = False

    @property
    def bytes(self) -> int:
        return sum(r.bytes or 0 for r in self.reads)

    @property
    def refusing_bytes(self) -> float:
        """What the query is sure to scan: its measured, validated reads (the others only
        add). The only bytes a question is refused by."""
        return 0.0 if self.unparsed else sum(r.refusing for r in self.reads)


def _conjuncts(e: exp.Expression | None) -> Iterator[exp.Expression]:
    while isinstance(e, exp.Paren):
        e = e.this
    if e is None:
        return
    if isinstance(e, exp.And):
        yield from _conjuncts(e.left)
        yield from _conjuncts(e.right)
        return
    yield e


def _day(e: exp.Expression) -> date | None:
    while isinstance(e, exp.Cast | exp.Paren):
        e = e.this
    return day_of(str(e.this)) if isinstance(e, exp.Literal) else None


def _key_days(select: exp.Select, alias: str, key: str) -> tuple[date | None, date | None]:
    low, high, _ = _key_bounds(select, alias, key)
    return low, high


def _own_join(select: exp.Select, alias: str) -> Iterator[exp.Expression]:
    """The conditions of the join `alias` is read by in the select, when it keeps only the
    rows meeting them (a LEFT or an inner join: its other rows meet no row)."""
    for j in select.args.get("joins") or []:
        if (
            j.this.alias_or_name == alias
            and j.side in ("", "LEFT")
            and j.kind in ("", "INNER", "OUTER")
        ):
            yield from _conjuncts(j.args.get("on"))


def _key_bounds(select: exp.Select, alias: str, key: str) -> tuple[date | None, date | None, bool]:
    """The first and last day the select's WHERE, or the ON of the join it is read by,
    keeps of `alias`.`key` (None: open), and whether every condition naming the key was
    read (False: a form not read, as a function on the key or an OR of ranges; the read
    then counts every partition)."""
    where = select.args.get("where")
    low: date | None = None
    high: date | None = None
    readable = True

    def on_key(c: exp.Expression) -> bool:
        while isinstance(c, exp.Cast | exp.Paren):
            c = c.this
        return isinstance(c, exp.Column) and c.name == key and c.table in ("", alias)

    def names_key(c: exp.Expression) -> bool:
        return any(x.name == key and x.table in ("", alias) for x in c.find_all(exp.Column))

    for c in [*_conjuncts(where.this if where else None), *_own_join(select, alias)]:
        if isinstance(c, exp.Between) and on_key(c.this):
            a, b = _day(c.args["low"]), _day(c.args["high"])
            low, high = a or low, b or high
            readable = readable and a is not None and b is not None
        elif isinstance(c, exp.EQ) and on_key(c.this) and (d := _day(c.expression)):
            low = high = d
        elif isinstance(c, exp.In) and on_key(c.this):
            days = [d for d in (_day(v) for v in c.expressions) if d]
            if days and len(days) == len(c.expressions):
                low, high = min(days), max(days)
            else:
                readable = False
        elif isinstance(c, exp.GTE) and on_key(c.this) and (d := _day(c.expression)):
            low = d
        elif isinstance(c, exp.GT) and on_key(c.this) and (d := _day(c.expression)):
            low = d + timedelta(days=1)  # after it: from the day after
        elif isinstance(c, exp.LTE) and on_key(c.this) and (d := _day(c.expression)):
            high = d
        elif isinstance(c, exp.LT) and on_key(c.this) and (d := _day(c.expression)):
            high = d - timedelta(days=1)  # before it (< 08-01: to 07-31), the common form
        elif (
            names_key(c)
            and not _correlation(c, alias, key)
            and not c.find(exp.Subquery, exp.Exists)
        ):
            # A form of the key not read here (a subquery's own conditions are its own).
            readable = False
    return low, high, readable


def _columns_read(select: exp.Select, alias: str, table: TableKnowledge) -> set[str]:
    names = {c.name for c in table.columns}
    found = set()
    for c in select.find_all(exp.Column):
        if c.name in names and c.table in ("", alias):
            found.add(c.name)
    return found


def _bare(e: exp.Expression) -> exp.Expression:
    while isinstance(e, exp.Cast | exp.Paren | exp.TryCast):
        e = e.this
    return e


def _correlation(c: exp.Expression, alias: str, key: str) -> bool:
    """`c` sets the key equal to a value of another row."""
    if not isinstance(c, exp.EQ):
        return False
    for mine, theirs in ((c.this, c.expression), (c.expression, c.this)):
        m = _bare(mine)
        on_key = isinstance(m, exp.Column) and m.name == key and m.table in ("", alias)
        if on_key and any(x.table not in ("", alias) for x in theirs.find_all(exp.Column)):
            return True
    return False


def _correlated(select: exp.Select, alias: str, key: str) -> bool:
    """The key equal to a value of another row (a rule read on the counted row's own day),
    in the select's WHERE or one of its joins' ON."""
    where = select.args.get("where")
    conditions = list(_conjuncts(where.this if where else None))
    for j in select.args.get("joins") or []:
        conditions += list(_conjuncts(j.args.get("on")))
    return any(_correlation(c, alias, key) for c in conditions)


@dataclass(frozen=True)
class _Kept:
    """The partitions a select keeps of a table: how many (None: not known), from which
    day to which, whether its key's conditions were read, and whether by the days."""

    partitions: int | None
    start: date | None
    end: date | None
    readable: bool
    by_days: bool


def _kept(
    select: exp.Select, t: exp.Table, table: TableKnowledge, asked: tuple[date, date] | None
) -> _Kept:
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    if key is None:
        return _Kept(1, None, None, True, False)
    start, end, readable = _key_bounds(select, t.alias_or_name, key)
    if not readable:
        start = end = None  # every partition: a bound not read keeps none
    elif start is None and end is None and asked and _correlated(select, t.alias_or_name, key):
        # Read on each counted row's day: the days the question's own reads keep.
        start, end = asked
    by_days = start is not None and end is not None
    start, end = start or earliest_day(table), end or newest_day(table)
    partitions = (end - start).days + 1 if start and end and end >= start else None
    return _Kept(partitions, start, end, readable, by_days)


def _read(
    select: exp.Select, t: exp.Table, table: TableKnowledge, asked: tuple[date, date] | None
) -> TableRead:
    k = _kept(select, t, table, asked)
    if table.column_bytes and k.readable:
        read = _columns_read(select, t.alias_or_name, table)
        per = sum(table.column_bytes.get(c, 0) for c in read)
        size = per * k.partitions if k.partitions is not None else None
        return TableRead(
            table.id, k.partitions, size, True, k.start, k.end, table.scan_floor, k.by_days
        )
    if table.partition_bytes is None or k.partitions is None:
        return TableRead(table.id, k.partitions, None, False, k.start, k.end, by_days=k.by_days)
    size = table.partition_bytes * k.partitions
    return TableRead(table.id, k.partitions, size, False, k.start, k.end, by_days=k.by_days)


class ReadEstimate(BaseModel):
    """What one measuring read of an analysis was estimated to scan, kept beside what it
    scanned: the samples a table's scan_floor is derived from, where the read is of one
    table and its estimate is by the columns read (scanned / bytes, per distinct SQL)."""

    # The SQL's digest: a sample counts once per distinct text, not per day it ran.
    sql_digest: str
    # None: a table it reads has no size known (or the SQL did not parse).
    bytes: int | None
    # Every table it reads is estimated by its columns' bytes (column_bytes), not whole.
    measured: bool
    # The one table it reads; None when it reads several (no one table's sample).
    table: str | None
    # That table's file layout when it was read (TableKnowledge.file_layout): a sample
    # holds for it alone.
    layout: str | None = None


def read_estimate(
    snapshot: KnowledgeSnapshot, sql: str, found: Estimate | None = None
) -> ReadEstimate:
    """The estimate of a read's SQL (a measuring read's, an answer's), as a question's is
    made (estimate; `found` when it is made already)."""
    found = found or estimate(snapshot, sql)
    tables = {r.table for r in found.reads}
    layout = {t.id: t.file_layout for t in snapshot.tables}
    known = bool(found.reads) and all(r.bytes is not None for r in found.reads)
    return ReadEstimate(
        sql_digest=hashlib.sha256(sql.encode()).hexdigest()[:16],
        bytes=found.bytes if known and not found.unparsed else None,
        measured=bool(found.reads) and all(r.measured for r in found.reads),
        table=next(iter(tables)) if len(tables) == 1 else None,
        layout=layout.get(next(iter(tables))) if len(tables) == 1 else None,
    )


def estimate(snapshot: KnowledgeSnapshot, sql: str) -> Estimate:
    """Every table the SQL reads, each as the select it is read in keeps it."""
    by_name = {(t.database.lower(), t.name.lower()): t for t in snapshot.tables}
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except sqlglot.errors.ParseError:
        return Estimate((), unparsed=True)
    found = []
    for t in tree.find_all(exp.Table):
        table = by_name.get((t.db.lower(), t.name.lower()))
        select = t.find_ancestor(exp.Select)
        if table is not None and select is not None:
            found.append((select, t, table))
    # The days the query's literal bounds keep, for a read correlated to a counted row's.
    bounded = [
        _key_days(select, t.alias_or_name, table.temporal_partition_keys[0])
        for select, t, table in found
        if table.temporal_partition_keys
    ]
    days = [(a, b) for a, b in bounded if a and b]
    asked = (min(a for a, _ in days), max(b for _, b in days)) if days else None
    return Estimate(tuple(_read(select, t, table, asked) for select, t, table in found))


def fits(found: Estimate, budget: int) -> int | None:
    """How many days of the question's period its validated reads fit in `budget`, scaled
    by days (the reads of no dated partition fixed); None: not one, or none by days."""
    sure = [r for r in found.reads if r.refusing]
    by_days = [r for r in sure if r.by_days and r.partitions]
    if not by_days:
        return None
    days = max(r.partitions or 0 for r in by_days)
    fixed = sum(r.refusing for r in sure if r not in by_days)
    per_day = sum(r.refusing / (r.partitions or 1) for r in by_days)
    if per_day <= 0 or budget <= fixed:
        return None
    n = int((budget - fixed) // per_day)
    return n if 1 <= n < days else None


def upper_bound(snapshot: KnowledgeSnapshot, sql: str) -> int | None:
    """What a query reads at most, before it runs: each table it reads, the partitions its
    select keeps of it (as estimate counts them; a key bounded only by another row's,
    every partition) whole (partition_bytes), as many times as the query reads it (a CTE
    named twice is read twice: Athena inlines it). Never its columns' bytes: the engine
    reads a columnar file by more than its columns (Trino reads an ORC stripe under 8 MiB
    whole and merges reads less than 1 MiB apart), and a read scanned 10.2 times its
    columns' bound on a warehouse (2026-10-05). None: a table it reads has no size or no
    count of partitions known, or is not in the knowledge, or the SQL does not parse.

    A measuring read of an analysis starts only when this fits what its budget has left
    (knowledge/read_budget.py): Athena's stop is polled, and a wide scan's count jumps, so
    a stopped query had read 6 to 30 times its cap by then (2026-10-06)."""
    by_name = {(t.database.lower(), t.name.lower()): t for t in snapshot.tables}
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except sqlglot.errors.ParseError:
        return None
    named = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    total = 0
    for t in tree.find_all(exp.Table):
        if not t.db and t.name in named:
            continue  # a CTE's name: its own tables are counted where it is written
        table = by_name.get((t.db.lower(), t.name.lower()))
        select = t.find_ancestor(exp.Select)
        if table is None or select is None or table.partition_bytes is None:
            return None
        partitions = _kept(select, t, table, None).partitions
        if partitions is None:
            return None
        total += partitions * table.partition_bytes * _times_read(t, tree, named)
    return total


def _times_read(node: exp.Expression, tree: exp.Expression, named: set[str]) -> int:
    """How many times the query reads what `node` is in: once outside a CTE, else as
    often as the CTE is named, each time as often as where it is named is read."""
    cte = node.find_ancestor(exp.CTE)
    if cte is None:
        return 1
    return sum(
        _times_read(ref, tree, named)
        for ref in tree.find_all(exp.Table)
        if not ref.db and ref.name == cte.alias_or_name
    )
