"""What a figure is in a period or a group it has no rows of: 0 for a count or a sum where
the table's data covers the period, nothing where it does not. One rule (when_empty) for
every path: a table's own groups and totals, the groups one part of a drill-across lacks,
the periods of a calendar. A sum of rows whose values are all unknown is not "no rows":
it stays NULL everywhere.

A snapshot covers the periods it was taken in (its dated partitions); another table, of a
question's period, the periods up to the newest day the knowledge holds of it, and without
one the periods between its rows. Each figure is covered by its own table's data, so the
figures of two tables met on their periods may end on different ones. A figure that is no
count or sum (an average, a percentile, a ratio) has no value of no rows anywhere.

Over a calendar (post.py), how many of the periods read each snapshot was taken in is
counted in the query and said from its rows (result.Taken); elsewhere a snapshot's periods
without one are said to be empty if there are any.

A table's first day is its first dated partition (`earliest_partition`, else its time
column's measured oldest, knowledge/days.py): a period before it is not covered, and says
so, a period asked or not (D6). With none, only where another table's figures share the
calendar and may start before it: a table's own calendar starts at its own data.
"""

from datetime import date, timedelta

from sqlglot import exp

from knoria_core.knowledge.days import covered_from, earliest_day, newest_day
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.query.compiler.dates import grain_of, grain_start, partitions_within
from knoria_core.query.compiler.knowledge import metric_of, table_label
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Dimension, Period
from knoria_core.sqltree import (
    Names,
    aliased,
    all_of,
    any_of,
    cast,
    number,
    select,
    string,
    subquery,
)
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

ADDING = {"sum", "count", "count_distinct"}


def counts(snapshot: KnowledgeSnapshot, measure) -> bool:
    """Whether the measure counts or sums something, so that no rows make it zero."""
    metric = metric_of(snapshot, measure)
    if metric:
        return metric.aggregation in ADDING and not (metric.divide_by or measure.divide_by)
    return measure.aggregation in ADDING and not measure.divide_by


def snapshot_day(table: TableKnowledge, along: Dimension | None) -> str | None:
    """A snapshot's day (its dated partition key), when the figures are read along it."""
    if table.role != "snapshot" or not table.temporal_partition_keys or along is None:
        return None
    key = table.temporal_partition_keys[0]
    return key if along.table == table.id and along.column == key else None


class Covered:
    """The periods each table's data covers, for the figures of one query read along
    `grain`: a snapshot's days read once, as a relation joined beside the periods."""

    def __init__(
        self,
        snapshot: KnowledgeSnapshot,
        names: Names,
        grain: str,
        period: Period | None,
        counted: bool = False,
        before: date | None = None,
        beside: frozenset[str] = frozenset(),
        from_rows: exp.Expression | None = None,
    ) -> None:
        """`counted`: the periods each snapshot was taken in are counted in the query and
        said from its rows (result.Taken), not said beforehand as a snapshot's. `before`:
        the periods from that day to the question's first are read back in full, as the
        question asked of each; the question's own periods are read within its period.
        `beside`: the tables whose figures share the calendar (with no period, a table's
        first day bounds its periods where another may start before it). `from_rows`: the
        rows' first period, where periods were laid before it to be read back: a table of
        no first day measured covers none before it."""
        self.snapshot = snapshot
        self.counted = counted
        self.names = names
        self.grain = grain
        self.period = period
        self.before = before
        self.beside = beside
        self.from_rows = from_rows
        # Table -> the alias of the periods it was taken in, joined on `bucket`.
        self.taken: dict[str, str] = {}
        self.joins: list[tuple[exp.Expression, exp.Expression]] = []
        self.notes: list[Note] = []

    def of(
        self, table_id: str | None, along: Dimension | None, bucket: exp.Expression
    ) -> exp.Expression | None:
        """Whether the table's data covers the period `bucket` (a DATE) starts; None: it
        is taken to, nothing to check."""
        if table_id is None or table_id == "over":
            return None
        table = self.snapshot.table(table_id)
        key = snapshot_day(table, along)
        if key is not None:
            alias = self.taken.get(table_id)
            if alias is None:
                alias = self.taken[table_id] = self.names("k")
                days = cast(grain_of(table, col(None, key), key, self.grain), "DATE")
                taken = (
                    select(aliased(days, "d"))
                    .distinct()
                    .from_(table_ref(table.database, table.name))
                )
                if self.period:
                    taken = taken.where(any_of(self._read(table, key)))
                on = exp.EQ(this=col(alias, "d"), expression=bucket.copy())
                self.joins.append((subquery(taken, alias), on))
                if not self.counted:
                    self.notes.append(
                        note("empty.snapshot", table=table_label(self.snapshot, table_id))
                    )
                newest = newest_day(table)
                if self.period is not None and (newest is None or newest >= self.period.start):
                    # The periods past its newest day (or before its first) are the data's
                    # cover, said as such: no snapshot was missed there. A period wholly
                    # after it is said once, as no data (period.no_data), not twice.
                    for said in outside(
                        self.snapshot, table_id, self.before or self.period.start, self.period.end
                    ):
                        if said not in self.notes:
                            self.notes.append(said)
            return exp.not_(exp.Is(this=col(alias, "d"), expression=exp.Null()))
        if self.period is None:
            # D6: a period before the table's first day is not covered, a period asked or
            # not; with none, only where another table's figures may start before it.
            beside = [self.snapshot.table(t) for t in sorted(self.beside - {table_id})]
            first = covered_from(table, beside)
            if first is None:
                if self.from_rows is None:
                    return None
                return exp.GTE(this=bucket.copy(), expression=self.from_rows.copy())
            said = note(
                "empty.before_earliest",
                table=table_label(self.snapshot, table_id),
                earliest=str(first),
            )
            if said not in self.notes:
                self.notes.append(said)
            return exp.GTE(this=bucket.copy(), expression=_day(grain_start(first, self.grain, 0)))
        kept: list[exp.Expression] = []
        newest, earliest = newest_day(table), earliest_day(table)
        if newest is not None and self.period.end > newest:
            kept.append(exp.LTE(this=bucket.copy(), expression=_day(newest)))
        if earliest is not None and (self.before or self.period.start) < earliest:
            # A period ending before the first partition: the one it starts in is covered.
            first = grain_start(earliest, self.grain, 0)
            kept.append(exp.GTE(this=bucket.copy(), expression=_day(first)))
        for said in outside(
            self.snapshot, table_id, self.before or self.period.start, self.period.end
        ):
            if said not in self.notes:
                self.notes.append(said)
        return all_of(kept)

    def _read(self, table: TableKnowledge, key: str) -> list[exp.Expression]:
        """The partitions of the days a period of the calendar is covered by: the periods
        read back whole, then the question's within its period (its first period may
        start before it)."""
        assert self.period is not None
        start, end = self.period.start, self.period.end
        if self.before is None:
            return [partitions_within(table, None, key, start, end)]
        first = grain_start(start, self.grain, 0)
        if first == start:
            return [partitions_within(table, None, key, self.before, end)]
        return [
            partitions_within(table, None, key, self.before, first - timedelta(days=1)),
            partitions_within(table, None, key, start, end),
        ]

    def join(self, query: exp.Select) -> exp.Select:
        for relation, on in self.joins:
            query = query.join(relation, on=on, join_type="LEFT")
        return query


def _day(day: date) -> exp.Expression:
    return cast(string(str(day)), "DATE")


def period_covered(
    snapshot: KnowledgeSnapshot, table_id: str | None, period: Period | None
) -> bool:
    """Whether the table's data reaches the question's period: not when the period starts
    after the newest day the knowledge holds of it, or ends before its first partition
    (a group or a total of no time)."""
    if period is None or table_id in (None, "over"):
        return True
    table = snapshot.table(table_id)
    newest, earliest = newest_day(table), earliest_day(table)
    return (newest is None or period.start <= newest) and (
        earliest is None or period.end >= earliest
    )


def outside(snapshot: KnowledgeSnapshot, table_id: str, start: date, end: date) -> list[Note]:
    """What is said of the days from `start` to `end` the table's data does not cover:
    those after its newest day, and those before its first partition."""
    table = snapshot.table(table_id)
    newest, earliest = newest_day(table), earliest_day(table)
    label = table_label(snapshot, table_id)
    said = []
    if newest is not None and end > newest:
        said.append(note("empty.after_newest", table=label, newest=str(newest)))
    if earliest is not None and start < earliest:
        said.append(note("empty.before_earliest", table=label, earliest=str(earliest)))
    return said


def when_empty(
    value: exp.Expression,
    adds: bool,
    covered: exp.Expression | None,
    none: exp.Expression,
) -> exp.Expression:
    """The figure in its group. Where it has no rows there (`none`), 0 for a count or a
    sum of a period the data covers (`covered`; None: it does, FALSE: it does not), else
    nothing; where it has rows, what they make of it: a sum of rows of no value is not
    known, not 0."""
    if not adds:
        return value
    if covered is None:
        empty: exp.Expression = number(0)
    elif isinstance(covered, exp.Boolean) and not covered.this:
        empty = exp.Null()
    else:
        empty = exp.Case(ifs=[exp.If(this=covered, true=number(0))])
    return exp.Case(ifs=[exp.If(this=none, true=empty)], default=value.copy())


def dated(
    snapshot: KnowledgeSnapshot,
    tables: set[str],
    buckets: list[tuple[Dimension, exp.Expression]],
) -> exp.Expression | None:
    """That a group is of some period: its bucket of a counted table's time column (the
    time axis) is a day, or with no such axis, every time bucket of the breakdown is. A
    group of no date is in no period the data covers."""
    axis = [
        ref
        for d, ref in buckets
        if d.table in tables
        and any(c.name == d.column and c.role == "time" for c in snapshot.table(d.table).columns)
    ]
    return all_of(
        [exp.not_(exp.Is(this=ref.copy(), expression=exp.Null())) for ref in axis[:1]]
        if axis
        else [exp.not_(exp.Is(this=ref.copy(), expression=exp.Null())) for _, ref in buckets]
    )


def had_none(rows: exp.Expression) -> exp.Expression:
    """That a group holds none of a figure's rows, `rows` counting them."""
    return exp.EQ(this=rows, expression=number(0))


def absent(alias: str) -> exp.Expression:
    """That a part holds no row of the group: its mark (`PRESENT`) is missing."""
    return exp.Is(this=col(alias, PRESENT), expression=exp.Null())


# The column a part of a query carries on each of its groups, so that a group it lacks
# (a figure of no rows there) is told from one whose figure is not known.
PRESENT = "present"


def marked(query: exp.Select) -> exp.Select:
    return query.select(aliased(number(1), PRESENT))
