"""What a figure is in a period it has no rows of: 0 for a count or a sum where the
table's data covers the period, nothing where it does not.

A snapshot covers the periods it was taken in (its dated partitions); another table, of a
question's period, the periods up to the newest day the knowledge holds of it, and without
one the periods between its rows. Each figure is covered by its own table's data, so the
figures of two tables met on their periods may end on different ones. A figure that is no
count or sum (an average, a percentile, a ratio) has no value of no rows anywhere.

Over a calendar (post.py), how many of the periods read each snapshot was taken in is
counted in the query and said from its rows (result.Taken); elsewhere a snapshot's periods
without one are said to be empty if there are any.

A limitation, accepted: the knowledge holds a table's newest day, not its first, so a
period before a table's first data is taken to be covered, and a count or sum there is 0,
not empty (a table whose rows start in March has January and February as 0).
"""

from datetime import date

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from knoria_core.query.compiler.dates import grain_of, partitions_within
from knoria_core.query.compiler.knowledge import metric_of, newest_day, table_label
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Dimension, Period
from knoria_core.sqltree import Names, aliased, cast, number, select, string, subquery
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
    ) -> None:
        """`counted`: the periods each snapshot was taken in are counted in the query and
        said from its rows (result.Taken), not said beforehand as a snapshot's."""
        self.snapshot = snapshot
        self.counted = counted
        self.names = names
        self.grain = grain
        self.period = period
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
                    taken = taken.where(
                        partitions_within(table, None, key, self.period.start, self.period.end)
                    )
                on = exp.EQ(this=col(alias, "d"), expression=bucket.copy())
                self.joins.append((subquery(taken, alias), on))
                if not self.counted:
                    self.notes.append(
                        note("empty.snapshot", table=table_label(self.snapshot, table_id))
                    )
            return exp.not_(exp.Is(this=col(alias, "d"), expression=exp.Null()))
        newest = newest_day(table)
        if newest is None or self.period is None or self.period.end <= newest:
            return None
        said = note(
            "empty.after_newest", table=table_label(self.snapshot, table_id), newest=str(newest)
        )
        if said not in self.notes:
            self.notes.append(said)
        return exp.LTE(this=bucket.copy(), expression=_day(newest))

    def join(self, query: exp.Select) -> exp.Select:
        for relation, on in self.joins:
            query = query.join(relation, on=on, join_type="LEFT")
        return query


def _day(day: date) -> exp.Expression:
    return cast(string(str(day)), "DATE")


def when_empty(value: exp.Expression, adds: bool, covered: exp.Expression | None) -> exp.Expression:
    """The figure where its group has no rows: 0 for a count or a sum of a period the data
    covers, else what it is (nothing)."""
    if not adds:
        return value
    zero = exp.Coalesce(this=value, expressions=[number(0)])
    if covered is None:
        return zero
    return exp.Case(ifs=[exp.If(this=covered, true=zero)], default=value.copy())
