"""Every measure of a spec over one table, in stages.

1. rows: the table and what joins beside each row (parents, the periods it falls in,
   the subjects another table holds);
2. breakdown: the dimensions, each with the name or code shown beside it;
3. figures: the measures, each keeping to its own conditions;
4. rules and conditions: the rows no figure counts, the question's conditions, its
   relative periods and its period (or the newest partition);
5. the query: grouped, ordered, limited.

A period restricts the measure's time column, and the temporal partition key too, so
the engine reads only the partitions in range. Without a period a snapshot table is
read at its newest partition (a state, not a sum over days); an event table at its
newest partition as well, and the answer says so.
"""

from collections.abc import Callable

from sqlglot import exp

from knoria_core.knowledge.days import earliest_day, newest_day
from knoria_core.knowledge.labels import labelled
from knoria_core.knowledge.model import (
    KnowledgeSnapshot,
    MetricKnowledge,
    RowIdentity,
    TableKnowledge,
)
from knoria_core.knowledge.row_identity import is_text, marker_literal, row_identity_of, who
from knoria_core.knowledge.sql import (
    NUMBER_AGGREGATIONS,
    aggregate,
    column_type,
    condition,
    entity_rules,
    exclusions,
    inherited_exclusion_conditions,
    is_number,
    newest_partition,
    partition_pin,
    row_rules,
)
from knoria_core.query.compiler.dates import (
    as_time,
    grain_of,
    partitions_within,
    within,
)
from knoria_core.query.compiler.elsewhere import join_elsewhere, pruned_by, two_groups
from knoria_core.query.compiler.empty import (
    ADDING,
    dated,
    had_none,
    period_covered,
    when_empty,
)
from knoria_core.query.compiler.knowledge import (
    denominator,
    has_column,
    join_path,
    may_be_empty,
    measure_tables,
    metric_by_id,
    metric_of,
    name_lookup,
    own_conditions,
    own_name,
    period_column,
    reaches,
    several_dates,
    table_label,
    tie,
)
from knoria_core.query.compiler.order import finished, newest_kept
from knoria_core.query.compiler.result import Compiled, CompileError, Point
from knoria_core.query.compiler.rows import Rows
from knoria_core.query.dates import as_day
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Between, Condition, Dimension, Gap, Measure, QuerySpec, Window
from knoria_core.query.subjects import counted_columns
from knoria_core.sqltree import (
    Names,
    aliased,
    all_of,
    any_of,
    cast,
    fragment,
    number,
    render,
    select,
    string,
    subquery,
)
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref


def numbers_only(measure: Measure, table: TableKnowledge) -> None:
    """A sum, an average or a percentile of a column that is not a number is refused:
    Trino has none (FUNCTION_NOT_FOUND)."""
    if (
        measure.aggregation in NUMBER_AGGREGATIONS
        and measure.column
        and not is_number(column_type(table, measure.column))
    ):
        raise CompileError(
            "measure.not_number",
            measure=measure.label,
            aggregation=measure.aggregation,
            column=measure.column,
            column_label=next(
                (c.label or c.name for c in table.columns if c.name == measure.column),
                measure.column,
            ),
        )


def bins(ref: exp.Expression, edges: list[float]) -> exp.Expression:
    """A number as the range it falls in: '< 10', '10~50', '≥ 100'."""
    edges = sorted(set(edges))
    shown = [f"{e:g}" for e in edges]
    ifs = [
        exp.If(
            this=exp.LT(this=ref.copy(), expression=number(shown[0])), true=string(f"< {shown[0]}")
        )
    ]
    ifs += [
        exp.If(
            this=exp.LT(this=ref.copy(), expression=number(shown[i + 1])),
            true=string(f"{shown[i]}~{shown[i + 1]}"),
        )
        for i in range(len(edges) - 1)
    ]
    return exp.Case(
        ifs=[exp.If(this=exp.Is(this=ref.copy(), expression=exp.Null()), true=exp.Null()), *ifs],
        default=string(f"≥ {shown[-1]}"),
    )


def kept_by(conditions: list[exp.Expression], value: exp.Expression | None) -> exp.Expression:
    """`value` on the rows the conditions keep, NULL on the others (1 for a row count)."""
    return exp.Case(ifs=[exp.If(this=all_of(conditions), true=(value or number(1)).copy())])


def ratio(above: exp.Expression, below: exp.Expression) -> exp.Expression:
    return fragment("CAST(:a AS DOUBLE) / nullif(:b, 0)", a=above, b=below)


class OneTable:
    """`part`: one side of a drill-across (or of figures made after aggregating), left
    unordered and unlimited: the whole query ranks and limits what they make together."""

    def __init__(
        self,
        snapshot: KnowledgeSnapshot,
        spec: QuerySpec,
        base_id: str,
        names: Names,
        *,
        part: bool = False,
        divided: set[int] | None = None,
        question: QuerySpec | None = None,
        inner: bool = False,
    ) -> None:
        self.snapshot = snapshot
        self.spec = spec
        # An inner query's rows (over): the subjects its figures count.
        self.inner = inner
        # The question this part is of, its breakdown as asked (a part reads it along its
        # own columns).
        self.question = question or spec
        self.base: TableKnowledge = snapshot.table(base_id)
        self.part = part
        # The measures whose denominator a drill-across aggregates in another part.
        self.divided = divided or set()
        self.names = names
        self.rows = Rows(snapshot, self.base, names)
        self.notes: list[Note] = []
        self.select: list[exp.Expression] = []
        self.group: list[int] = []
        self.where: list[exp.Expression] = []
        self.code_columns: dict[str, str] = {}
        self.name_columns: dict[str, str] = {}
        # 정의 표 id.per_group: d{i} -> the other identifier a breakdown's rows may be by.
        self.kind_columns: dict[str, str] = {}
        # SELECT position of each dimension (name columns interleave).
        self.positions: list[int] = []
        self.bin_order: exp.Expression | None = None
        # The time buckets of the breakdown: a group of none is of no period the data covers.
        self.buckets: list[tuple[Dimension, exp.Expression]] = []
        # The date the question's period is on, when every figure is counted by one;
        # figures of different dates keep the period inside their own aggregates.
        self.period_time: str | None = None
        # A snapshot's figures read on the last day of each period (_snapshot_last).
        self.snapshot_last = False
        # The dates figures of different dates are each counted by in the period.
        self.times: list[str] = []
        # Each gap and the measure's own conditions, the rows it is counted between.
        self.gaps: list[tuple[str, Gap, list[Condition]]] = []
        # The dates picked among another table's rows, each with its check (Point).
        self.points: list[Point] = []
        # The columns the figures count: what "players with no purchase" is about.
        self.counted = counted_columns(snapshot, spec, base_id)

    # 1. rows beside each counted row -------------------------------------------------

    def during(self) -> None:
        """Rows during another table's periods: joined to each period they fall in when
        the answer reads the periods (by event), kept once each when it does not (a row
        in two overlapping periods is one row)."""
        during = self.spec.during
        if during is None:
            return
        periods = self.snapshot.table(during.table)
        for c in (during.start, during.end):
            has_column(self.snapshot, periods.id, c)
        alias = self.names("p")
        own = during.column
        day = as_day(
            self.snapshot.table(own.table), own.column, self.rows.column(own.table, own.column)
        )
        on: list[exp.Expression] = []
        found = tie(
            self.snapshot, self.base.id, periods.id, during.per, self.counted, "기간을 이을"
        )
        if found:
            on.append(
                exp.EQ(
                    this=col(alias, found.other),
                    expression=self.rows.column(found.table, found.column),
                )
            )
        on += [
            exp.GTE(this=day, expression=as_day(periods, during.start, col(alias, during.start))),
            exp.LTE(
                this=day.copy(), expression=as_day(periods, during.end, col(alias, during.end))
            ),
        ]
        on += own_conditions(self.snapshot, periods.id, during.filters, alias)
        said = dict(
            column=labelled(self.snapshot, own.table, own.column),
            whose=(
                note("whose.same", subject=table_label(self.snapshot, found.entity))
                if found
                else ""
            ),
            periods=table_label(self.snapshot, periods.id),
            start=during.start,
            end=during.end,
        )
        source = table_ref(periods.database, periods.name, alias)
        read = any(d.table == during.table for d in self.spec.dimensions) or any(
            m.table == during.table for m in self.spec.measures
        )
        if read:
            self.rows.beside[periods.id] = alias
            self.rows.join(source, on)
            self.notes.append(note("during.each", **said))
            return
        # Its conditions on the periods go inside the EXISTS with the rest.
        on += [
            condition(periods, c.column, c.op, c.value, ref=col(alias, c.column))
            for c in self.spec.filters
            if c.table == during.table
        ]
        self.where.append(exp.Exists(this=exp.select("1").from_(source).where(all_of(on))))
        self.notes.append(note("during.once", **said))

    def point(
        self,
        table_id: str,
        column: str,
        pick: str | None,
        filters: list[Condition],
        per: str | None,
        convert: Callable[[TableKnowledge, str, exp.Expression], exp.Expression],
        default_pick: str,
    ) -> tuple[exp.Expression, Note]:
        """A date of each counted row, and how the answer says it: a column the row joins
        to, or one picked from the rows of its subject in another table."""
        table = self.snapshot.table(table_id)
        said = labelled(self.snapshot, table_id, column)
        if reaches(self.snapshot, self.base.id, table_id) and not pick and not filters:
            value = convert(table, column, self.rows.column(table_id, column))
            return value, note("point.column", column=said)
        pick = pick or default_pick
        alias = self.names("a")
        found = tie(self.snapshot, self.base.id, table.id, per, self.counted, "날짜를 고를")
        if found is None and table.id == self.base.id:
            # Picked among the counted rows' own table with no subject to pick it per: one
            # date, the same for every row, not each row's (a grouped query). Refused, as the
            # plan refuses a table tied to itself (point.tie).
            raise CompileError("point.tie", table=table.id, subject=table.id)
        conditions: list[exp.Expression] = []
        whose = note("all")
        if found:
            conditions.append(
                exp.EQ(
                    this=col(alias, found.other),
                    expression=self.rows.column(found.table, found.column),
                )
            )
            whose = note("whose.each", subject=table_label(self.snapshot, found.entity))
        conditions += own_conditions(self.snapshot, table.id, filters, alias)
        # Picked among the rows the table counts: a row its rules exclude is none of them.
        conditions += exclusions(self.snapshot, table, alias)
        conditions += inherited_exclusion_conditions(self.snapshot, table, alias, self.names)
        value = convert(table, column, col(alias, column))
        picked = fragment("max(:v)" if pick == "latest" else "min(:v)", v=value)
        query = exp.select(picked).from_(table_ref(table.database, table.name, alias))
        kept = all_of(conditions)
        query = query.where(kept) if kept is not None else query
        self.points.append(self._any_picked(table, column, filters, convert))
        return query.subquery(), note(
            f"point.{pick}",
            whose=whose,
            table=table_label(self.snapshot, table.id),
            column=said,
        )

    def _any_picked(
        self,
        table: TableKnowledge,
        column: str,
        filters: list[Condition],
        convert: Callable[[TableKnowledge, str, exp.Expression], exp.Expression],
    ) -> Point:
        """Whether a date picked among the table's rows can be picked for anyone: a row
        its conditions and rules keep, holding the date. Asked only when an answer says
        nothing (query/answer.py): a date of no row leaves every row without one."""
        alias = self.names("a")
        kept = [
            *own_conditions(self.snapshot, table.id, filters, alias),
            *exclusions(self.snapshot, table, alias),
            *inherited_exclusion_conditions(self.snapshot, table, alias, self.names),
            exp.not_(
                exp.Is(this=convert(table, column, col(alias, column)), expression=exp.Null())
            ),
        ]
        one = (
            exp.select(number(1))
            .from_(table_ref(table.database, table.name, alias))
            .where(all_of(kept))
            .limit(1)
        )
        check = select(aliased(fragment("count(*)"), "n")).from_(subquery(one, self.names("e")))
        said = ", ".join(
            f"{labelled(self.snapshot, table.id, c.column)} {c.op}"
            + (
                f" {', '.join(c.value) if isinstance(c.value, list) else c.value}"
                if c.value
                else ""
            )
            for c in filters
        )
        where = dict(
            table=table_label(self.snapshot, table.id),
            column=labelled(self.snapshot, table.id, column),
        )
        return Point(
            table=table.id,
            sql=render(check),
            said=note("point.none", conditions=said, **where)
            if said
            else note("point.none_any", **where),
        )

    def window(self, window: Window) -> tuple[exp.Expression, Note]:
        """Rows whose own date falls within the window's days of its anchor."""
        own = window.column
        day = as_day(
            self.snapshot.table(own.table), own.column, self.rows.column(own.table, own.column)
        )
        anchor = window.anchor
        start, said = self.point(
            anchor.table,
            anchor.column,
            window.anchor_pick,
            window.anchor_filters,
            window.per,
            as_day,
            "latest",
        )
        kept = fragment(
            ":d >= date_add('day', :lo, :s) AND :d < date_add('day', :hi, :s)",
            d=day,
            lo=number(window.start_days),
            hi=number(window.end_days),
            s=start,
        )
        low, high = window.start_days, window.end_days
        if high == 0:
            span = note("span.before", anchor=said, low=-low)
        elif high < 0:
            span = note("span.before_range", anchor=said, low=-low, high=-high)
        elif low == 0:
            span = note("span.within", anchor=said, high=high)
        else:
            span = note("span.range", anchor=said, low=low, high=high)
        return kept, note(
            "window.phrase", column=labelled(self.snapshot, own.table, own.column), span=span
        )

    def between(self, between: Between) -> tuple[exp.Expression, Note]:
        """The time from one date of each row to another, in its unit."""
        convert = as_day if between.unit == "day" else as_time
        (start, said_start), (end, said_end) = (
            self.point(p.table, p.column, p.pick, p.filters, p.per, convert, "earliest")
            for p in (between.start, between.end)
        )
        return (
            fragment("date_diff(:u, :s, :e)", u=string(between.unit), s=start, e=end),
            note("between", start=said_start, end=said_end, unit=note(f"unit.{between.unit}")),
        )

    def _along(self, table_id: str) -> frozenset[str]:
        """The columns of a table the question's time buckets group by, as asked or as
        this part reads them; an event table's partition keys too, when any bucket groups
        its rows, or (a table the question's figures count) groups another figure table's
        rows: a series of events is read in full (D4), its rows elsewhere as its own."""
        buckets = [d for d in [*self.question.dimensions, *self.spec.dimensions] if d.time_grain]
        along = frozenset(d.column for d in buckets if d.table == table_id)
        figures = set(measure_tables(self.snapshot, self.question))
        series = along or (table_id in figures and any(d.table in figures for d in buckets))
        table = self.snapshot.table(table_id)
        if series and table.role != "snapshot":
            along |= frozenset(table.temporal_partition_keys)
        return along

    # 2. breakdown ---------------------------------------------------------------------

    def dimensions(self) -> None:
        for index, dimension in enumerate(self.spec.dimensions):
            name = f"d{index}"
            if dimension.rows_in:
                # Two groups, those with rows in the other table and those without.
                both = dimension.rows_in.model_copy(update={"present": True})
                found = join_elsewhere(
                    self.rows, both, self.counted, self.spec.period, self._along(both.table)
                )
                self._output(two_groups(found), name)
                self.positions.append(len(self.group))
                # A row of no subject is in neither group.
                self.where.append(found.known)
                other = table_label(self.snapshot, dimension.rows_in.table)
                self.notes.append(note("groups.elsewhere", label=dimension.label, other=other))
                self.notes += [n for n in (found.said, found.pruned, found.unknown) if n]
                continue
            if not dimension.column:
                raise CompileError("dimension.no_column", dimension=dimension.label)
            ref: exp.Expression = self.rows.column(dimension.table, dimension.column)
            table = self.snapshot.table(dimension.table)
            found = row_identity_of(table, dimension.column)
            if found is not None and not dimension.bins and not dimension.time_grain:
                # 정의 표 id.per_group: by who the rows are, the identifier's own value and
                # which identifier it is, never the placeholder as one group.
                self._who(dimension, table, found, ref, name)
                continue
            if dimension.bins:
                # Ranges read in their own order, not by the label's letters.
                self.bin_order = self.bin_order or fragment("min(:r)", r=ref)
                ref = bins(ref, dimension.bins)
            if dimension.time_grain:
                self._timed(dimension)
                ref = grain_of(
                    self.snapshot.table(dimension.table),
                    ref,
                    dimension.column,
                    dimension.time_grain,
                )
                self.buckets.append((dimension, ref))
            self._output(ref, name)
            self.positions.append(len(self.group))
            column = next(
                c
                for c in self.snapshot.table(dimension.table).columns
                if c.name == dimension.column
            )
            if dimension.time_grain or dimension.bins:
                continue
            if column.code_domain:
                self.code_columns[name] = column.code_domain
                continue
            # A code that joins a reference table shows that table's name next to it.
            grouped = {
                d.column for d in self.spec.dimensions if d.table == dimension.table and d.column
            }
            named = name_lookup(self.snapshot, dimension.table, dimension.column, grouped)
            if named:
                join, name_column = named
                path = [*join_path(self.snapshot, self.base.id, join.child_table), join]
                self._output(self.rows.column(join.parent_table, name_column, path), f"{name}_name")
                self.name_columns[name] = name_column
                continue
            # A breakdown by a table's own key shows the name that table holds beside it.
            own = own_name(self.snapshot, dimension.table, dimension.column)
            if own:
                self._output(self.rows.column(dimension.table, own), f"{name}_name")
                self.name_columns[name] = own

    def _who(
        self,
        dimension: Dimension,
        table: TableKnowledge,
        found: RowIdentity,
        ref: exp.Expression,
        name: str,
    ) -> None:
        """A breakdown by who the rows are: the value (the other identifier's on the rows
        where this one is its placeholder) and the kind of identifier, then the name the
        knowledge shows beside this one, on its own rows only."""
        other = self.rows.column(table.id, found.instead)
        marked = exp.EQ(
            this=ref.copy(), expression=marker_literal(found, is_text(table, dimension.column))
        )
        types = {c.name: c.type.lower() for c in table.columns}
        same = types.get(dimension.column) == types.get(found.instead)
        mine, theirs = (ref, other) if same else (cast(ref, "VARCHAR"), cast(other, "VARCHAR"))
        self._output(exp.Case(ifs=[exp.If(this=marked, true=theirs)], default=mine), name)
        self.positions.append(len(self.group))
        kind = exp.Case(
            ifs=[exp.If(this=marked.copy(), true=exp.Literal.string(found.instead))],
            default=exp.Literal.string(dimension.column),
        )
        self._output(kind, f"{name}_kind")
        self.kind_columns[name] = found.instead
        own = own_name(self.snapshot, dimension.table, dimension.column)
        if own:
            shown = exp.Case(
                ifs=[exp.If(this=marked.copy(), true=exp.Null())],
                default=self.rows.column(dimension.table, own),
            )
            self._output(shown, f"{name}_name")
            self.name_columns[name] = own
            other = found.instead
            self.notes.append(note("groups.other_identifier", label=dimension.label, other=other))

    def _timed(self, dimension: Dimension) -> None:
        """A time bucket is of a date or a time: another column has no periods to cut."""
        column = next(
            c for c in self.snapshot.table(dimension.table).columns if c.name == dimension.column
        )
        if column.role != "time" and not column.type.lower().startswith(("date", "timestamp")):
            said = labelled(self.snapshot, dimension.table, dimension.column)
            raise CompileError("time.not_time", column=dimension.column, column_label=said)

    def _output(self, value: exp.Expression, name: str) -> None:
        """A grouped output column."""
        self.select.append(aliased(value, name))
        self.group.append(len(self.select))

    # 3. figures -----------------------------------------------------------------------

    def _denominator(self, index: int) -> str | None:
        # A side of a drill-across leaves a denominator of another part to the whole.
        if index in self.divided:
            return None
        measure = self.spec.measures[index]
        found = denominator(measure, metric_of(self.snapshot, measure))
        if found and self.part and metric_by_id(self.snapshot, found).table != self.base.id:
            return None
        return found

    def metric_value(
        self, metric: MetricKnowledge, own: list[exp.Expression], alone: bool
    ) -> tuple[exp.Expression, list[exp.Expression]]:
        """The metric's aggregate, and the conditions inside it: which rows it counts."""
        target = (
            self.who(self.base.id, metric.target_column, metric.aggregation)
            if metric.target_column
            else None
        )
        conditions = [
            condition(
                self.base, f.column, f.op, f.value, ref=self.rows.column(self.base.id, f.column)
            )
            for f in metric.filters
        ]
        self.notes.extend(
            note("metric.caveat", metric=metric.label, text=u) for u in metric.unknowns
        )
        if own:
            # A measure's own conditions stay inside its aggregate, beside the others.
            conditions += own
        elif not conditions or (alone and self._prefilter):
            # One metric reads only its rows where no group can be lost by it (§2.3 rule 1).
            self.where.extend(conditions)
            return aggregate(metric.aggregation, target), []
        # Beside other metrics, or broken down, a metric keeps its filters to itself.
        return aggregate(metric.aggregation, kept_by(conditions, target)), conditions

    def when_empty(
        self, index: int, value: exp.Expression, kept: list[exp.Expression]
    ) -> exp.Expression:
        """The figure in a group none of whose rows it counts (`kept`: its own conditions),
        as every path has it (empty.py): 0 for a count or a sum where the data covers the
        period, nothing where it does not; a sum of rows of no value stays unknown."""
        measure = self.spec.measures[index]
        metric = metric_of(self.snapshot, measure)
        aggregation = metric.aggregation if metric else measure.aggregation
        if aggregation not in ADDING or self._denominator(index):
            return value
        if not period_covered(self.snapshot, self.base.id, self.spec.period):
            covered: exp.Expression | None = exp.false()
        else:
            counted = {
                m.table if (m := metric_of(self.snapshot, x)) else x.table
                for x in self.spec.measures
            }
            covered = dated(self.snapshot, {t for t in counted if t}, self.buckets)
        if covered is None and aggregation != "sum":
            return value  # a count of no rows is 0 already
        rows = aggregate("count", kept_by(kept, None)) if kept else fragment("count(*)")
        return when_empty(value, True, covered, had_none(rows))

    def _counts_rows(self, measure: Measure, metric) -> bool:
        """A count of a snapshot's rows counts its subjects once a day. Distinct subjects
        are counted once whatever the days; a sum may be of what happened each day
        (today's payments), which does add up across days, or of a balance, which does
        not: which one is not measured yet, so it is added up and said so."""
        return (metric.aggregation if metric else measure.aggregation) == "count"

    def _snapshot_key(self) -> str | None:
        base = self.base
        if base.role != "snapshot" or not base.temporal_partition_keys:
            return None
        return base.temporal_partition_keys[0]

    def _snapshot_last(self) -> exp.Expression | None:
        """For a snapshot read over several of its days (a period, a trend by its day):
        the condition that a row is of the last day of its period, joined in; None when
        one day is read or the table is no snapshot."""
        spec, base, key = self.spec, self.base, self._snapshot_key()
        if key is None:
            return None
        along = next(
            (d for d in spec.dimensions if d.time_grain and d.table == base.id and d.column == key),
            None,
        )
        if spec.period is None and along is None:
            return None
        alias = self.names("l")
        keys: list[exp.Expression] = [exp.alias_(fragment("max(:k)", k=col(None, key)), "last")]
        on: list[exp.Expression] = []
        if along is not None:
            keys.insert(0, exp.alias_(grain_of(base, col(None, key), key, along.time_grain), "b"))
            on.append(
                exp.EQ(
                    this=col(alias, "b"),
                    expression=grain_of(
                        base, self.rows.column(base.id, key), key, along.time_grain
                    ),
                )
            )
        days = select(*keys).from_(table_ref(base.database, base.name))
        if spec.period:
            days = days.where(
                partitions_within(base, None, key, spec.period.start, spec.period.end)
            )
        if along is not None:
            days = days.group_by(number(1))
        self.rows.join(subquery(days, alias), on or [exp.true()])
        self.snapshot_last = True
        self.notes.append(
            note(
                "period.snapshot_last",
                table=table_label(self.snapshot, base.id),
                each=note("period.each_bucket") if along is not None else note("period.the_period"),
            )
        )
        return exp.EQ(this=self.rows.column(base.id, key), expression=col(alias, "last"))

    def measures(self) -> None:
        spec = self.spec
        alone = len(spec.measures) == 1 and not self._denominator(0)
        times = (
            [
                period_column(self.snapshot, self.base, metric_of(self.snapshot, m), spec)
                for m in spec.measures
            ]
            if spec.period and spec.measures
            else []
        )
        apart = len(set(times)) > 1
        self.times = [t for t in times if t] if apart else []
        needs = any(self._counts_rows(m, metric_of(self.snapshot, m)) for m in spec.measures)
        last = self._snapshot_last() if needs else None
        if spec.period and not spec.measures:
            self.period_time = period_column(self.snapshot, self.base, None, spec)
        elif times and not apart:
            self.period_time = times[0]
        # The conditions of the rows each figure counts (None: every row the question
        # keeps).
        counted: list[list[exp.Expression] | None] = []
        # Each figure's conditions on a partition key: its own period, read as such.
        ranges: list[list[exp.Expression] | None] = []
        for index, measure in enumerate(spec.measures):
            metric = metric_of(self.snapshot, measure)
            ranges.append(
                None
                if metric and self._denominator(index)
                else self._partition_conditions(metric, measure)
            )
            own: list[exp.Expression] = [
                condition(
                    self.snapshot.table(c.table),
                    c.column,
                    c.op,
                    c.value,
                    ref=self.rows.column(c.table, c.column),
                )
                for c in measure.filters
            ]
            for presence in measure.rows_in:
                found = join_elsewhere(
                    self.rows, presence, self.counted, spec.period, self._along(presence.table)
                )
                own.append(found.has)
                self.notes.append(
                    note(
                        "presence.has" if presence.present else "presence.lacks",
                        measure=measure.label,
                        other=table_label(self.snapshot, presence.table),
                        later=found.later,
                    )
                )
                self.notes += [
                    n
                    for n in (
                        found.said,
                        found.pruned,
                        found.unknown if not presence.present else None,
                    )
                    if n
                ]
            if measure.window:
                kept, said = self.window(measure.window)
                own.append(kept)
                self.notes.append(note("measure.window", measure=measure.label, window=said))
            if last is not None and self._counts_rows(measure, metric):
                # A snapshot's rows are its subjects once a day: counted once, on the
                # last day of each period read.
                own.append(last)
            if apart and spec.period and times[index]:
                # Counted by its own date, beside figures counted by theirs.
                own.append(
                    within(
                        self.base,
                        self.rows.alias,
                        times[index],
                        spec.period.start,
                        spec.period.end,
                    )
                )
                self.notes.append(
                    note(
                        "measure.period_on",
                        measure=measure.label,
                        column=labelled(self.snapshot, self.base.id, times[index]),
                    )
                )
            if metric:
                value, kept = self.metric_value(metric, own, alone)
                below = self._denominator(index)
                if below:
                    value = ratio(
                        value,
                        self.metric_value(metric_by_id(self.snapshot, below), own, alone)[0],
                    )
            else:
                value, kept = self.ad_hoc(measure, own), own
            # A snapshot's count reads the last day of its period, but the groups are of
            # every day's rows (a group of none that day counts 0).
            chosen = [c for c in kept if c is not last]
            counted.append(None if metric and self._denominator(index) else chosen)
            self.select.append(aliased(self.when_empty(index, value, kept), f"m{index}"))
        if counted and all(counted) and self._prefilter:
            # Figures that each keep to rows of their own read only those rows where no
            # group can be lost by it (no breakdown, or a calendar the knowledge bounds).
            # Elsewhere the groups are the question's rows' (§2.3 rule 1): a group no
            # figure counts is a row of 0.
            self.where.append(exp.paren(any_of([all_of(k) for k in counted if k])))
        elif not self._prefilter and ranges and all(ranges):
            # Every figure's condition on a partition key is its period: the question reads
            # their union, and its groups are of the rows within it (§2.3 rule 1, prune.read).
            self.where.append(exp.paren(any_of([all_of(r) for r in ranges if r])))
            self.notes.append(note("measure.partition_range"))

    @property
    def _prefilter(self) -> bool:
        # Imported here: post.py builds on this module.
        from knoria_core.query.compiler.post import prefilter_keeps_groups

        # The question's calendar, not this part's: a part of figures across tables reads
        # the rows the whole question's calendar may be bounded by.
        return prefilter_keeps_groups(self.snapshot, self.question, inner=self.inner)

    def _partition_conditions(
        self, metric: MetricKnowledge | None, measure: Measure
    ) -> list[exp.Expression]:
        """A figure's conditions (its metric's filters and its own) on a partition key."""
        found = []
        filters = [(self.base, f.column, f.op, f.value) for f in metric.filters] if metric else []
        filters += [
            (self.snapshot.table(c.table), c.column, c.op, c.value) for c in measure.filters
        ]
        for table, column, op, value in filters:
            on = next((c for c in table.columns if c.name == column), None)
            if column in table.temporal_partition_keys or (on is not None and on.partition_key):
                ref = self.rows.column(table.id, column)
                found.append(condition(table, column, op, value, ref=ref))
        return found

    def who(self, table_id: str, column: str, aggregation: str) -> exp.Expression:
        """`column` as a count of distinct values reads it: who each row is where the table
        knows another identifier says so (row_identity.person_key), else the column."""
        if aggregation != "count_distinct":
            return self.rows.column(table_id, column)
        return who(self.snapshot.table(table_id), column, lambda c: self.rows.column(table_id, c))

    def ad_hoc(self, measure: Measure, own: list[exp.Expression]) -> exp.Expression:
        if measure.aggregation is None:
            raise CompileError("measure.incomplete", measure=measure.label, hint="")
        numbers_only(measure, self.base)
        target: exp.Expression | None = (
            self.who(self.base.id, measure.column, measure.aggregation) if measure.column else None
        )
        if measure.gap:
            # Read from the rows below, each carrying its time since the one before.
            if measure.table != self.base.id:
                # Each part is compiled on its measures' own table (measure_parts).
                raise AssertionError(f"{measure.label}: a gap read off another table")
            name = f"gap{len(self.gaps)}"
            self.gaps.append((name, measure.gap, measure.filters))
            target = col(self.rows.alias, name)
            self.notes.append(
                note(
                    "measure.gap",
                    measure=measure.label,
                    per=measure.gap.per,
                    unit=note(f"unit.{measure.gap.unit}"),
                )
            )
            if may_be_empty(self.base, measure.gap.per):
                self.notes.append(
                    note("measure.gap_no_subject", measure=measure.label, per=measure.gap.per)
                )
        if measure.between:
            target, said = self.between(measure.between)
            self.notes.append(note("measure.between", measure=measure.label, between=said))
        if target is None and measure.aggregation not in {"count", "first", "last"}:
            # Its own conditions would give it the 1 each kept row counts as: a constant.
            raise CompileError(
                "measure.needs_column", measure=measure.label, aggregation=measure.aggregation
            )
        if own:
            target = kept_by(own, target)
        if measure.aggregation in {"first", "last"}:
            # The value on the earliest (latest) row of each group: its first purchase's type.
            if not measure.column or not measure.by:
                raise CompileError(
                    "measure.by", measure=measure.label, aggregation=measure.aggregation
                )
            order = self.rows.column(self.base.id, measure.by)
            picked = "min_by(:v, :o)" if measure.aggregation == "first" else "max_by(:v, :o)"
            return fragment(picked, v=target, o=order)
        return aggregate(measure.aggregation, target)

    # 4. rules and conditions ---------------------------------------------------------

    def rules(self) -> None:
        """A table-wide rule, not a choice per question: every figure leaves these rows out."""
        base = self.base
        rules = row_rules(self.snapshot, base)
        # The rows a gap reads are those the rules keep already (source): not checked twice.
        checked = not self.gaps
        self.where += exclusions(self.snapshot, base, self.rows.alias) if checked else []
        self.notes += [
            note(
                "rows.excluded",
                column=c.label or c.name,
                value=c.excludes_rows_when,
                table_id=base.id,
                column_id=c.name,
            )
            for c, hidden in rules.own
            if not hidden
        ]
        if checked:
            self.where += inherited_exclusion_conditions(
                self.snapshot, base, self.rows.alias, self.names
            )
        # Each table whose rule reaches these rows, a grandparent's too, said once.
        for inherited in rules.inherited:
            if inherited.hidden:
                continue
            for parent in inherited.marks:
                rule = ", ".join(
                    f"{c.label or c.name} = {c.excludes_rows_when}" for c in entity_rules(parent)
                )
                said = note(
                    "rows.inherited",
                    table=parent.label or parent.name,
                    rule=rule,
                    table_id=parent.id,
                )
                if said not in self.notes:
                    self.notes.append(said)
            # The day each daily table was read on: the row's own, or its newest.
            for join in (*inherited.joins, *inherited.partners):
                parent = inherited.table(join.parent_table)
                if parent.role != "snapshot" or not parent.temporal_partition_keys:
                    continue
                named = parent.label or parent.name
                day = parent.latest_partition.get(parent.temporal_partition_keys[0], "")
                said = (
                    note("rows.inherited_row_day", table=named)
                    if join.aligned_on
                    else note("rows.inherited_day", table=named, day=str(day))
                )
                if said not in self.notes:
                    self.notes.append(said)
        if rules.hidden:
            # Applied all the same: what the person may not see is not named.
            self.notes.append(note("rows.hidden_rule"))

    def conditions(self) -> None:
        spec = self.spec
        for c in spec.filters:
            if (
                spec.during
                and c.table == spec.during.table
                and spec.during.table not in self.rows.beside
            ):
                continue  # a condition on the periods, inside their EXISTS
            ref = self.rows.column(c.table, c.column)
            self.where.append(
                condition(self.snapshot.table(c.table), c.column, c.op, c.value, ref=ref)
            )
        kept = {(m.table, m.subject, repr(m.filters), m.present) for m in spec.rows_in}
        if any((t, sub, f, not p) in kept for t, sub, f, p in kept):
            raise CompileError("rows_in.opposite")
        for rows_in in spec.rows_in:
            # Of the counted table itself too: a row of no subject is neither with rows
            # nor without, and is left out.
            found = join_elsewhere(
                self.rows, rows_in, self.counted, spec.period, self._along(rows_in.table)
            )
            self.where.append(found.has)
            other = table_label(self.snapshot, rows_in.table)
            subject = table_label(self.snapshot, found.subject)
            code = "membership.has" if rows_in.present else "membership.lacks"
            self.notes.append(note(code, other=other, subject=subject, later=found.later))
            self.notes += [
                n
                for n in (found.said, found.pruned, found.unknown if not rows_in.present else None)
                if n
            ]
        for window in spec.windows:
            # Each row's own period: its date from its anchor's date (a purchase from signup).
            kept_rows, said = self.window(window)
            self.where.append(kept_rows)
            partial = window.end_days > 0
            self.notes.append(
                note("window.rows_partial" if partial else "window.rows", window=said)
            )

    def period(self) -> None:
        spec, base, alias = self.spec, self.base, self.rows.alias
        time = self.period_time
        if spec.period:
            start, end = spec.period.start, spec.period.end
            if time:
                self.where.append(within(base, alias, time, start, end))
                if several_dates(base):
                    self.notes.append(
                        note("period.on", column=labelled(self.snapshot, base.id, time))
                    )
            elif self.times:
                # Figures of different dates each keep the period on theirs; a row in no
                # figure's period is in no group.
                self.where.append(
                    exp.paren(
                        exp.or_(
                            *(within(base, alias, t, start, end) for t in dict.fromkeys(self.times))
                        )
                    )
                )
            dates = [time] if time else list(dict.fromkeys(self.times))
            for key in base.temporal_partition_keys:
                if key != time:
                    # The partitions the period's dates can be in (knowledge.sql's
                    # partition_pin, the one place they are chosen), or every one.
                    read = partition_pin(base, key, dates, (start, end))
                    if read.start is not None and read.end is not None:
                        self.where.append(partitions_within(base, alias, key, read.start, read.end))
                    self.notes += pruned_by(self.snapshot, base, read)
            summed = any(
                (
                    metric_of(self.snapshot, m).aggregation
                    if metric_of(self.snapshot, m)
                    else m.aggregation
                )
                not in {"count", "count_distinct"}
                for m in spec.measures
            )
            if self._snapshot_key() and summed and start < end:
                # Added over several of the snapshot's days: one day adds nothing up.
                self.notes.append(note("period.snapshot"))
            newest, earliest = newest_day(base), earliest_day(base)
            if newest and start > newest:
                self.notes.append(
                    note("period.no_data", start=str(start), end=str(end), newest=str(newest))
                )
            if earliest and end < earliest:
                # Before the table's first partition: nothing there is known, not 0.
                self.notes.append(
                    note(
                        "empty.before_earliest",
                        table=table_label(self.snapshot, base.id),
                        earliest=str(earliest),
                    )
                )
        elif base.latest_partition and base.temporal_partition_keys:
            # No period: what is read is partition_pin's to say, for every compiler. A
            # snapshot's trend is over its days; one over another date of its rows (a
            # signup month) reads the newest day, each subject once.
            trend = any(
                d.time_grain
                and d.table == base.id
                and (self._snapshot_key() is None or d.column == self._snapshot_key())
                for d in spec.dimensions
            )
            read = partition_pin(base, base.temporal_partition_keys[0], [], None, trend)
            if read.note == "period.whole":
                self.notes.append(note("period.whole"))
            elif read.start is not None:
                # Every key of the newest partition, as the table holds it.
                self.where += newest_partition(base, alias)
                latest = ", ".join(f"{k}={v}" for k, v in base.latest_partition.items())
                self.notes.append(note("period.latest", latest=latest))
        elif base.latest_partition:
            # Partitions by no date: the newest one, as it is.
            self.where += newest_partition(base, alias)
            latest = ", ".join(f"{k}={v}" for k, v in base.latest_partition.items())
            self.notes.append(note("period.latest", latest=latest))

    # 5. the query --------------------------------------------------------------------

    def source(self) -> exp.Expression:
        """The table, or its rows each with the time since its subject's row before: the
        row before among those the table's rules and the question's conditions keep (a
        row they leave out is no row before). The question's period is what is reported,
        not what is read: the row before may be earlier."""
        base, spec, snapshot = self.base, self.spec, self.snapshot
        if not self.gaps:
            return self.rows.source()
        if spec.during or spec.windows or any(m.window for m in spec.measures):
            raise CompileError("gap.with_during_window")
        read = Rows(snapshot, base, self.names, alias=self.names("g"))
        kept = [
            *exclusions(snapshot, base, read.alias),
            *inherited_exclusion_conditions(snapshot, base, read.alias, self.names),
        ]
        kept += [
            condition(
                snapshot.table(c.table), c.column, c.op, c.value, ref=read.column(c.table, c.column)
            )
            for c in spec.filters
        ]
        for rows_in in spec.rows_in:
            found = join_elsewhere(
                read, rows_in, self.counted, spec.period, self._along(rows_in.table)
            )
            kept.append(found.has)
        between = []
        for name, gap, filters in self.gaps:
            for c in (gap.by, gap.per):
                has_column(snapshot, base.id, c)
            convert = as_day if gap.unit == "day" else as_time
            moment = convert(base, gap.by, col(read.alias, gap.by))
            own = all_of(
                [
                    condition(
                        snapshot.table(c.table),
                        c.column,
                        c.op,
                        c.value,
                        ref=read.column(c.table, c.column),
                    )
                    for c in filters
                ]
            )
            # A measure's own conditions: the rows before it are those they keep too. A row
            # of no subject is no one's row before or after: it has no gap.
            partition = "PARTITION BY :p" if own is None else "PARTITION BY :p, :o"
            between.append(
                aliased(
                    fragment(
                        f"CASE WHEN :p IS NOT NULL THEN date_diff(:u, lag(:m) OVER "
                        f"({partition} ORDER BY :m), :m) END",
                        u=string(gap.unit),
                        m=moment,
                        p=col(read.alias, gap.per),
                        **({} if own is None else {"o": own}),
                    ),
                    name,
                )
            )
        rows = select(
            exp.Column(this=exp.Star(), table=exp.to_identifier(read.alias)), *between
        ).from_(read.source())
        for join in read.joins:
            rows = rows.join(join)
        where = all_of(kept)
        return subquery(rows.where(where) if where is not None else rows, self.rows.alias)

    def query(self) -> exp.Select:
        spec = self.spec
        query = select(*self.select).from_(self.source())
        for join in self.rows.joins:
            query = query.join(join.copy())
        kept = all_of(self.where)
        if kept is not None:
            query = query.where(kept)
        if self.group:
            query = query.group_by(*(number(p) for p in self.group))
        time_positions = [self.positions[i] for i, d in enumerate(spec.dimensions) if d.time_grain]
        if self.part:
            return query
        return finished(
            query,
            spec,
            self.names,
            # The first measure follows every dimension and name column.
            rank=len(self.group) + 1 if spec.measures else None,
            time=time_positions[0] if time_positions else None,
            fallback=(
                [exp.Ordered(this=self.bin_order)]
                if self.bin_order is not None
                else [exp.Ordered(this=number(1))]
                if not spec.measures
                else None
            ),
        )

    def build(self) -> exp.Select:
        """The stages in order; the query as a tree, for a query around it."""
        self.during()
        self.dimensions()
        self.measures()
        self.rules()
        self.conditions()
        self.period()
        return self.query()

    def compiled(self, query: exp.Expression) -> Compiled:
        return Compiled(
            sql=render(query),
            base_table=self.base.id,
            notes=self.notes,
            code_columns=self.code_columns,
            kind_columns=self.kind_columns,
            name_columns=self.name_columns,
            newest_kept=newest_kept(query),
            points=self.points,
        )


def compile_single(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    base_id: str,
    names: Names,
    *,
    part: bool = False,
) -> Compiled:
    table = OneTable(snapshot, spec, base_id, names, part=part)
    return table.compiled(table.build())
