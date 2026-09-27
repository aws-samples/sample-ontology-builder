"""check: the invariants that cross nodes (COMPILER-DESIGN.md §2.4).

A plan that breaks one is the plan function's mistake (PlanBug); what the knowledge
cannot answer (a date whose form is not known) is refused (Unsupported).

- I1 every field the spec sets is some node's source (consumed from provenance)
- I2 a period filter is on a time dimension of the measures above it, and every timed
  measure reads the period on its own time dimension
- I6 each table is reached by one chain of joins
- I8 a snapshot's count over several days reads one day per bucket
- I9 a text date of unknown form is no period's and no bucket's
- I11 sql and checked_sql differ only by the rules the person may not see, and what the
  plan reads is what the SQL reads
- I12 a node that changes what is counted leaves a note
- I13 a partitioned scan is pinned, ranged, or said to be read in full
- I14 each output's SQL type is the one its Project declares
"""

from collections.abc import Iterable

import sqlglot
from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.firewall import Refused, guard_sql, source_columns
from knoria_core.query.plan.bound import BoundColumn, BoundPredicate, BoundSpec
from knoria_core.query.plan.errors import PlanBug, Unsupported
from knoria_core.query.plan.lower import Lowered
from knoria_core.query.plan.nodes import (
    Aggregate,
    AnyInPeriod,
    Each,
    Filter,
    GrainKey,
    InPeriod,
    Keep,
    Part,
    PartitionWindow,
    Project,
    Rank,
    Scan,
    TimedAgg,
    TimelessAgg,
    TimeSpine,
    Within,
    consumed,
    covers,
    scans,
    walk,
)
from knoria_core.sqltree import DIALECT


def unconsumed(plan: Part, spec: BoundSpec) -> list[str]:
    used = consumed(plan)
    return sorted(p for p in spec.set_fields if not covers(used, p))


def check_i1(plan: Part, spec: BoundSpec) -> None:
    left = unconsumed(plan, spec)
    if left:
        raise PlanBug("bug.unconsumed", fields=", ".join(left))


def _aggregate(plan: Part) -> Aggregate | None:
    return next((n for n in walk(plan) if isinstance(n, Aggregate)), None)


def _aggregates(plan: Part) -> list[Aggregate]:
    return [n for n in walk(plan) if isinstance(n, Aggregate)]


def check_i2(plan: Part, spec: BoundSpec) -> None:
    """Over each aggregation (a Combine's parts each)."""
    found = _aggregates(plan)
    if not found:
        _check_i2(plan, None, spec)
    for grouped in found:
        _check_i2(grouped, grouped, spec)


def _check_i2(plan: Part, grouped: Aggregate | None, spec: BoundSpec) -> None:
    timed = [m for m in grouped.measures if isinstance(m, TimedAgg)] if grouped else []
    times = {(m.time_dim.table.id, m.time_dim.name) for m in timed}
    if not timed and spec.period is not None and spec.period.column is not None:
        times = {(spec.period.column.table.id, spec.period.column.name)}
    filtered: set[tuple[str, str]] = set()
    for f in walk(plan):
        if not isinstance(f, Filter):
            continue
        parts = (
            [f.predicate]
            if isinstance(f.predicate, InPeriod)
            else list(f.predicate.parts)
            if isinstance(f.predicate, AnyInPeriod)
            else []
        )
        for p in parts:
            key = (p.column.table.id, p.column.name)
            if key not in times:
                raise PlanBug("bug.period_column", column=p.column.name)
            if isinstance(f.predicate, InPeriod):
                filtered.add(key)
    if spec.period is None:
        return
    for m in timed:
        if m.period is None and (m.time_dim.table.id, m.time_dim.name) not in filtered:
            raise PlanBug("bug.period_column", column=m.time_dim.name)


def _read_columns(plan: Part) -> Iterable[BoundColumn]:
    for n in walk(plan):
        if isinstance(n, Filter) and isinstance(n.predicate, BoundPredicate):
            yield n.predicate.column
        elif isinstance(n, GrainKey):
            yield n.column
        elif isinstance(n, TimedAgg | TimelessAgg):
            if n.measure.target is not None:
                yield n.measure.target
            yield from (p.column for p in n.own)


def check_i6(plan: Part) -> None:
    chains: dict[str, set[tuple[str, ...]]] = {}
    for c in _read_columns(plan):
        if c.via:
            chains.setdefault(c.table.id, set()).add(tuple(j.id for j in c.via))
    for table, found in chains.items():
        if len(found) > 1:
            raise PlanBug(
                "bug.path", table=table, chains=" | ".join(" → ".join(c) for c in sorted(found))
            )


def check_i8(plan: Part) -> None:
    for grouped in _aggregates(plan):
        days = {s.table.id: s.days for s in scans(grouped)}
        for m in grouped.measures:
            if not isinstance(m, TimedAgg) or m.measure.agg != "count":
                continue
            table = m.measure.table
            several = isinstance(days.get(table.id), Within | Each)
            if several and m.time_dim.name == table.day_key and m.pick is None:
                raise PlanBug("bug.snapshot_days", measure=m.measure.label)


def _dated_columns(plan: Part) -> Iterable[tuple[BoundColumn, str]]:
    for n in walk(plan):
        if isinstance(n, Filter):
            p = n.predicate
            for part in [p] if isinstance(p, InPeriod) else getattr(p, "parts", ()):
                yield part.column, "기간"
            if isinstance(p, PartitionWindow):
                yield p.key, "파티션"
        if isinstance(n, TimedAgg):
            if n.period is not None:
                yield n.period.column, "기간"
            if n.pick is not None:
                yield n.pick.day, "기준일"
        if isinstance(n, Aggregate):
            for k in n.grain:
                if k.grain:
                    yield k.column, "시간 단위"


def check_i9(plan: Part) -> None:
    for column, use in _dated_columns(plan):
        if column.text and column.form is None:
            raise Unsupported("date.form_unknown", column=column.label, use=use)


def check_i13(plan: Part) -> None:
    for scan in scans(plan):
        if not scan.table.partition_keys:
            continue
        if not any(isinstance(n, Filter) and n.scope == "partition" for n in walk(plan)):
            raise PlanBug("bug.partition", table=scan.table.id)


def check_plan(plan: Part, spec: BoundSpec) -> None:
    """The invariants read on the plan alone, before it is lowered."""
    check_i1(plan, spec)
    check_i2(plan, spec)
    check_i6(plan)
    check_i8(plan)
    check_i9(plan)
    check_i13(plan)


def _tables(sql: str) -> set[str]:
    statement = sqlglot.parse_one(sql, dialect=DIALECT)
    ctes = {c.alias_or_name.lower() for c in statement.find_all(exp.CTE)}
    return {
        f"{t.db}.{t.name}"
        for t in statement.find_all(exp.Table)
        if t.db or t.name.lower() not in ctes
    }


def check_i11(
    snapshot: KnowledgeSnapshot,
    lowered: Lowered,
    checked: Lowered | None,
    stripped: Lowered | None,
) -> None:
    """`checked`: lowered without the hidden rules; `stripped`: the plan with its hidden
    rule Filters taken out, lowered: the two must be the same query."""
    sql = lowered.tree.sql(dialect=DIALECT)
    if _tables(sql) != set(lowered.reads):
        raise PlanBug("bug.reads", plan=sorted(lowered.reads), sql=sorted(_tables(sql)))
    shown = checked or lowered
    shown_sql = shown.tree.sql(dialect=DIALECT)
    if (
        checked is not None
        and stripped is not None
        and stripped.tree.sql(dialect=DIALECT) != shown_sql
    ):
        raise PlanBug("bug.scope", detail="checked_sql is not the plan without its hidden rules")
    try:
        read = guard_sql(shown_sql, source_columns(snapshot))
    except Refused as error:
        raise PlanBug("bug.reads", plan=sorted(shown.reads), sql=str(error)) from error
    if read != set(shown.reads):
        raise PlanBug("bug.reads", plan=sorted(shown.reads), sql=sorted(read))


def check_i12(plan: Part, noted: set[int]) -> None:
    """`noted`: the ids of the nodes a note was derived from."""
    for n in walk(plan):
        if changes_meaning(n) and id(n) not in noted:
            raise PlanBug("bug.note", node=type(n).__name__)


def changes_meaning(n: Part) -> bool:
    """A node the answer must say it read so: a rule, the partition read, the period,
    a snapshot's day, a condition that keeps rows without a value."""
    if isinstance(n, Filter):
        if n.scope in ("rule", "partition"):
            return True
        if isinstance(n.predicate, InPeriod | AnyInPeriod):
            return True
        p = n.predicate
        return isinstance(p, BoundPredicate) and keeps_null(p)
    if isinstance(n, TimedAgg | TimelessAgg) and n.empty.past_data is not None:
        return True
    if isinstance(n, TimedAgg):
        return n.pick is not None or n.period is not None
    if isinstance(n, TimeSpine):
        # Buckets read back before the question's, a snapshot's days without one, the
        # buckets after the data's newest day.
        return n.read_back or any(
            f.coverage.taken is not None or f.coverage.until is not None for f in n.figures
        )
    return isinstance(n, Rank | Keep)


def keeps_null(p: BoundPredicate) -> bool:
    return p.op in ("!=", "not in", "not like") and p.column.nullable


def check_i14(shown: Project, lowered: Lowered) -> None:
    select = lowered.select
    items = select.expressions
    carried = [i.alias_or_name for i in items[len(shown.outputs) :]]
    if carried != list(shown.carried):
        raise PlanBug("bug.output_type", output=", ".join(carried), declared="carried", lowered="-")
    for o, item in zip(shown.outputs, items[: len(shown.outputs)], strict=True):
        value = item.this if isinstance(item, exp.Alias) else item
        declared = exp.DataType.build(o.sql_type, dialect=DIALECT)
        if not isinstance(value, exp.Cast) or value.to != declared:
            raise PlanBug(
                "bug.output_type",
                output=o.name,
                declared=o.sql_type,
                lowered=value.sql(dialect=DIALECT)[:60],
            )


def project_of(plan: Part) -> Project:
    return next(n for n in walk(plan) if isinstance(n, Project))


def scan_of(plan: Part) -> Scan:
    return scans(plan)[0]
