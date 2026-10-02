"""What a query will scan, estimated from the SQL a compiler wrote and the knowledge's sizes,
before it runs (e5, 2026-10-03; customer-017). One function for both compilers: each table
the SQL reads, the partitions its own select keeps of it (the key bounded by `=`, `in`,
`between`, or `>=`/`<=`; else every partition the knowledge holds), times its bytes per
partition: the columns the query reads of it where the analysis measured them
(column_bytes, a columnar table), else the whole partition (partition_bytes), an upper
bound. Only a measured estimate refuses a question (BRIEF §3.5: a number nobody measured
decides nothing); an upper bound is said, and the workgroup's cap stops what it must.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import sqlglot
from sqlglot import exp

from knoria_core.knowledge.days import day_of, earliest_day, newest_day
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.sqltree import DIALECT


@dataclass(frozen=True)
class TableRead:
    table: str
    partitions: int | None  # None: not known how many
    bytes: int | None  # None: no size known
    measured: bool  # by the columns read (column_bytes), not the whole partition
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True)
class Estimate:
    reads: tuple[TableRead, ...]

    @property
    def bytes(self) -> int:
        return sum(r.bytes or 0 for r in self.reads)

    @property
    def measured_bytes(self) -> int:
        """The reads sized by the columns they read: at least what the query scans, and
        the only bytes that may refuse it (an unmeasured read only adds)."""
        return sum(r.bytes or 0 for r in self.reads if r.measured)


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
    """The first and last day the select's WHERE keeps of `alias`.`key` (None: open)."""
    where = select.args.get("where")
    low: date | None = None
    high: date | None = None

    def on_key(c: exp.Expression) -> bool:
        while isinstance(c, exp.Cast | exp.Paren):
            c = c.this
        return isinstance(c, exp.Column) and c.name == key and c.table in ("", alias)

    for c in _conjuncts(where.this if where else None):
        if isinstance(c, exp.Between) and on_key(c.this):
            a, b = _day(c.args["low"]), _day(c.args["high"])
            low, high = a or low, b or high
        elif isinstance(c, exp.EQ) and on_key(c.this) and (d := _day(c.expression)):
            low = high = d
        elif isinstance(c, exp.In) and on_key(c.this):
            days = [d for d in (_day(v) for v in c.expressions) if d]
            if days:
                low, high = min(days), max(days)
        elif isinstance(c, exp.GTE) and on_key(c.this) and (d := _day(c.expression)):
            low = d
        elif isinstance(c, exp.LTE) and on_key(c.this) and (d := _day(c.expression)):
            high = d
    return low, high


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


def _correlated(select: exp.Select, alias: str, key: str) -> bool:
    """The key equal to a value of another row (a rule read on the counted row's own day),
    in the select's WHERE or one of its joins' ON."""
    where = select.args.get("where")
    conditions = list(_conjuncts(where.this if where else None))
    for j in select.args.get("joins") or []:
        conditions += list(_conjuncts(j.args.get("on")))
    for c in conditions:
        if not isinstance(c, exp.EQ):
            continue
        for mine, theirs in ((c.this, c.expression), (c.expression, c.this)):
            m = _bare(mine)
            if not (isinstance(m, exp.Column) and m.name == key and m.table in ("", alias)):
                continue
            if any(x.table not in ("", alias) for x in theirs.find_all(exp.Column)):
                return True
    return False


def _read(
    select: exp.Select, t: exp.Table, table: TableKnowledge, asked: tuple[date, date] | None
) -> TableRead:
    alias = t.alias_or_name
    key = table.temporal_partition_keys[0] if table.temporal_partition_keys else None
    partitions: int | None = 1
    start = end = None
    if key is not None:
        start, end = _key_days(select, alias, key)
        if start is None and end is None and asked is not None and _correlated(select, alias, key):
            # Read on each counted row's day: the days the question's own reads keep.
            start, end = asked
        start, end = start or earliest_day(table), end or newest_day(table)
        partitions = (end - start).days + 1 if start and end and end >= start else None
    if table.column_bytes:
        read = _columns_read(select, alias, table)
        per = sum(table.column_bytes.get(c, 0) for c in read)
        size = per * partitions if partitions is not None else None
        return TableRead(table.id, partitions, size, True, start, end)
    if table.partition_bytes is None or partitions is None:
        return TableRead(table.id, partitions, None, False, start, end)
    return TableRead(table.id, partitions, table.partition_bytes * partitions, False, start, end)


def estimate(snapshot: KnowledgeSnapshot, sql: str) -> Estimate:
    """Every table the SQL reads, each as the select it is read in keeps it."""
    by_name = {(t.database.lower(), t.name.lower()): t for t in snapshot.tables}
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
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
    """How many days of the question's period its measured reads fit in `budget`, scaled
    by days (the reads of no dated partition fixed); None: not one, or none by days."""
    measured = [r for r in found.reads if r.measured]
    by_days = [r for r in measured if r.start and r.end and r.partitions]
    if not by_days:
        return None
    days = max(r.partitions or 0 for r in by_days)
    fixed = sum(r.bytes or 0 for r in measured if r not in by_days)
    per_day = sum((r.bytes or 0) / (r.partitions or 1) for r in by_days)
    if per_day <= 0 or budget <= fixed:
        return None
    n = int((budget - fixed) // per_day)
    return n if 1 <= n < days else None
