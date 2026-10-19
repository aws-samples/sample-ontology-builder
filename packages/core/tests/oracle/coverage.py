"""What the oracle's draws reach: each cell a plan shape (read from the plan the plan
compiler makes, shapes.shapes_of), a spec field, the type of the column it reads and
where it reads it (outer, inner: under `over`, filter, order).

A difference hides in a cell nothing draws (plan A: a text first value under an outer
breakdown, drawn 0 times in 10k). The cells a spec can reach are UNIVERSE; the draws are
the oracle's strategies in turn (DRAWS); test_coverage.py holds every reachable cell at
FLOOR draws or more, so an edit of the generator cannot narrow it unseen.
"""

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan import compile_plan
from core.query.plan.bound import TimedMeasure
from core.query.spec import Condition, Dimension, Measure, QuerySpec
from core.query.subjects import own_key
from oracle.engine import Refused, sensed
from oracle.generator import (
    COMBINED_SHAPES,
    HAVING_AGGREGATIONS,
    Chooser,
    Example,
    RandomChooser,
    during_example,
    example,
    first_value_over_example,
    over_example,
    own_retention_example,
    population_example,
    ranged_example,
    sense_example,
    shaped_example,
    snapshot_day_example,
    targeted_example,
    two_subjects_example,
    typed_example,
)
from oracle.generator import (
    SHAPES as FIGURE_SHAPES,
)
from oracle.shapes import SHAPES, shapes_of

Cell = tuple[str, str, str, str]  # (shape, field, type, position)

TYPES = ("number", "text", "date", "timestamp", "text_date", "boolean")
TIMES = ("date", "timestamp", "text_date")
ORDERED = ("number", "text", "date", "timestamp", "text_date")
NUMBER = ("number",)

# Each field and the types a spec can put there (a sum of text, a time bucket of a
# number, a LIKE on a date are not questions).
MEASURE_FIELDS = {
    "measure.sum": NUMBER,
    "measure.avg": NUMBER,
    "measure.median": NUMBER,
    "measure.min": ORDERED,
    "measure.max": ORDERED,
    "measure.count": (*TYPES, "rows"),  # rows: count(*)
    "measure.count_distinct": TYPES,
}
DIMENSION_FIELDS = {"dimension": TYPES, "dimension.grain": TIMES}
CONDITION_FIELDS = {
    "condition.eq": TYPES,  # = != in, not in
    "condition.cmp": ("number", "date", "timestamp", "text_date"),  # > >= < <= between
    "condition.like": ("text",),
    "condition.null": TYPES,
}
# The fields of one shape, and where they are read.
OWN_FIELDS: dict[str, dict[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "first_last": {
        "measure.first": (TYPES, ("outer",)),
        "measure.last": (TYPES, ("outer",)),
        "measure.by": (ORDERED, ("order",)),
    },
    "bins": {"dimension.bins": (NUMBER, ("outer",))},
    "gap": {
        "gap.by": (TIMES, ("order",)),
        # Alone, or beside other figures (79, 2026-10-07: plan.unplanned until then while
        # phase 1 answered).
        "gap.beside": (("alone", "beside"), ("outer",)),
    },
    "between": {"between.start": (TIMES, ("outer",)), "between.end": (TIMES, ("outer",))},
    "window": {"window.column": (TIMES, ("filter",)), "window.anchor": (TIMES, ("filter",))},
    "rows_in": {
        "rows_in.date": (TIMES, ("filter",)),
        # Who a row elsewhere belongs to when it points at two: named by the counted
        # columns, or two equally near (refused).
        "rows_in.choice": (("named", "tied"), ("filter",)),
        # Rows of the counted table itself, of its own subject (D8): dated, a retention;
        # undated, a question of nothing (refused by both) unless of its own days or of
        # what its rows come to (D29, a population of its own rows); counted, a retention
        # of a table of no own key, tied by the identifier its figure counts.
        "rows_in.own": (("dated", "undated", "counted"), ("filter",)),
        # A population picked first (정의 표 rows_in.having, rows_in.period): what a
        # subject's rows there come to, and the days of their own they are read in.
        "rows_in.having": (HAVING_AGGREGATIONS, ("filter",)),
        "rows_in.period": (("day", "days"), ("filter",)),
    },
    "funnel": {"funnel.time": (TIMES, ("order",))},
}
# Shapes of no measure or breakdown of their own (a funnel counts its steps' subjects).
NO_FIGURES = {"funnel"}
# A shape's own field crossed with another shape, asked for on purpose (the plan A class:
# a first value read under an inner query, then broken down by).
CROSSED: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...]]] = {
    ("over", "measure.first"): (TYPES, ("inner",)),
    ("over", "measure.last"): (TYPES, ("inner",)),
    ("over", "measure.by"): (ORDERED, ("order",)),
    # A figure made of the outer ones over an inner query (79, 2026-10-03: a share of the
    # inner rows, plan.unplanned until then while phase 1 answered).
    ("over", "derive.ratio"): (NUMBER, ("outer",)),
    # A running total of new subjects along their first day, an inner query's (79,
    # 2026-10-07: plan.unplanned until then while phase 1 answered).
    ("over", "derive.running_total"): (NUMBER, ("outer",)),
    # A share of the outer rows, or of an inner column's distinct subjects one row each
    # (D20), by an inner breakdown (79, 2026-10-07: plan.unplanned until then).
    ("over", "derive.share"): (NUMBER, ("outer",)),
    # An outer column named by its inner position with no table, or another, written beside
    # it (정의 표 over.inner): read as the inner result's.
    ("over", "column.named"): (("none", "other"), ("outer",)),
    # A time bucket beside a breakdown on its own column (its raw value): the rows' groups,
    # no calendar crossed with them (§2.3; oracle 5319, 2026-10-05).
    ("single", "dimension.grain_own"): (TIMES, ("outer",)),
    # What happened over a period asked of a daily snapshot's own figure (정의 표
    # sense.snapshot_period): split by its day, distinct values of any day, or along
    # another of its dates on one day (snap.as_of). Split by a time bucket, it is planned
    # on a calendar (derived); met along another figure table's days, across. Its days
    # added up (`summed`) both refuse: held by test_plan_differential's draws of that
    # kind, not a cell here (aimed at to GIVE_UP whatever N, its 60 draws at 2000 were
    # the guided budget 84 other cells fell under the floor for, with sense.day's below).
    ("single", "sense.period"): (("distinct", "first"), ("outer",)),
    ("derived", "sense.period"): (("day", "distinct", "first"), ("outer",)),
    ("across", "sense.period"): (("day",), ("outer",)),
    # A day's state asked of what happened (정의 표 sense.event_day): an event table's
    # figure of one day (single), a snapshot's entries of one day (planned as rows_in:
    # the day before), either split by a day bucket (derived) or met along another
    # figure table's days (across). Reached by the draws aimed at them (no strategy of
    # its own in DRAWS: at 2000 draws one more in turn left 49 other cells under the
    # floor). Over several days with no day grain (`event_days`) both refuse: held by
    # test_plan_differential's draws of that kind, not a cell here (as sense.period's
    # `summed`: 60 guided draws at 2000 that could plan nothing).
    ("single", "sense.day"): (("event_day",), ("outer",)),
    ("rows_in", "sense.day"): (("entries_day",), ("outer",)),
    ("derived", "sense.day"): (("event_day", "entries_day"), ("outer",)),
    ("across", "sense.day"): (("event_day",), ("outer",)),
    # A daily snapshot's state read through a join (정의 표 join.snapshot_day): on each
    # counted row's own day (an aligned join over a period, also split by a day bucket on
    # a calendar: derived), or on the newest day (no period). Reached by the draws aimed
    # at them. Over a period through a join not aligned (`unmatched`) both refuse: held by
    # test_plan_differential's draws of that kind, not a cell here (aimed at to GIVE_UP,
    # its 60 draws at 2000 left 128 other cells under the floor).
    ("single", "join.day"): (("row_day", "newest"), ("outer",)),
    ("derived", "join.day"): (("row_day",), ("outer",)),
    # The top percents of an inner query's rows (정의 표 over.top_share): ranked among all of
    # them, within an outer breakdown, or two rankings each of its own conditions. Reached
    # by the draws aimed at them.
    ("over", "top_share"): (("all", "each", "own", "figures"), ("outer",)),
    # A table read with the other members of a family one population is cut into (정의 표
    # family.combined): the purchases in two copies, read together under each shape a
    # scan of them is in. Reached by the draws aimed at them.
    **{(shape, "family.combined"): (("event",), ("outer",)) for shape in COMBINED_SHAPES},
}


def _universe() -> frozenset[Cell]:
    cells: set[Cell] = set()
    for shape in SHAPES:
        places = {"outer": ("outer",), "order": ("order",), "filter": ("filter",)}
        if shape == "over":
            places = {"outer": ("outer", "inner"), "order": ("order",), "filter": ("filter",)}
        if shape not in NO_FIGURES:
            for name, types in {**MEASURE_FIELDS, **DIMENSION_FIELDS}.items():
                cells |= {(shape, name, t, p) for t in types for p in places["outer"]}
            cells |= {(shape, "top", "number", "order")}
        for name, types in CONDITION_FIELDS.items():
            cells |= {(shape, name, t, "filter") for t in types}
        cells |= {(shape, "period", t, "filter") for t in TIMES}
        for name, (types, where) in OWN_FIELDS.get(shape, {}).items():
            cells |= {(shape, name, t, p) for t in types for p in where}
    for (shape, name), (types, where) in CROSSED.items():
        cells |= {(shape, name, t, p) for t in types for p in where}
    return frozenset(cells - REFUSED_BY_DEFINITION)


# Cells a spec reaches that both refuse by definition, whatever is drawn: not cells here.
# Planned 0 times, each was the guided draws' target until aimed at GIVE_UP times, at any
# N, and its shape and type's two more aimed with it were refused with it (at 2000: the
# shift shape's other cells fell under the floor). Each refusal is held by
# test_plan_differential's draws of that kind.
REFUSED_BY_DEFINITION: frozenset[Cell] = frozenset(
    # 정의 표 shift.period: a figure moved in time is not split by a time bucket (D26,
    # shift.time_dimension).
    {("shift", "dimension.grain", t, "outer") for t in TIMES}
)


UNIVERSE = _universe()


def kind_of(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str | None:
    """The type a column is read as: a text column of a date (a partition, a time role) is
    `text_date`; a column the knowledge does not have, None."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    col = next((c for c in table.columns if c.name == column), None) if table else None
    if col is None:
        return None
    kind = col.type.lower()
    if kind.startswith(("double", "bigint", "int", "decimal", "float", "real", "smallint")):
        return "number"
    if kind.startswith("boolean"):
        return "boolean"
    if kind.startswith("timestamp"):
        return "timestamp"
    if kind.startswith("date"):
        return "date"
    if col.role == "time" or col.partition_key:
        return "text_date"
    return "text"


@dataclass
class _Scope:
    """How a column of the spec is typed: of a table, or of the inner query's outputs."""

    snapshot: KnowledgeSnapshot
    inner: dict[str, str | None] = field(default_factory=dict)

    def kind(self, table: str | None, column: str | None) -> str | None:
        if not table or not column:
            return None
        if table == "over" or (self.inner and column in self.inner):
            # An inner position is the inner result's column, whatever table is written.
            return self.inner.get(column)
        return kind_of(self.snapshot, table, column)

    def result(self, m: Measure) -> str | None:
        """The type of a measure's figure."""
        agg, table, column = m.aggregation, m.table, m.column
        if m.metric:
            metric = next((x for x in self.snapshot.metrics if x.id == m.metric), None)
            if metric is None:
                return None
            agg, table, column = metric.aggregation, metric.table, metric.target_column
        if m.derive or m.gap or m.between:
            return "number"
        if agg in ("min", "max", "first", "last"):
            return self.kind(table, column)
        return "number" if agg else None


def _condition(scope: _Scope, c: Condition) -> tuple[str, str | None]:
    family = {
        "=": "eq",
        "!=": "eq",
        "in": "eq",
        "not in": "eq",
        ">": "cmp",
        ">=": "cmp",
        "<": "cmp",
        "<=": "cmp",
        "between": "cmp",
        "like": "like",
        "not like": "like",
        "is null": "null",
        "is not null": "null",
    }[c.op]
    return f"condition.{family}", scope.kind(c.table, c.column)


def _population(r) -> Iterator[tuple[str, str | None, str]]:
    """A rows_in's population fields: what its rows come to, and their own days."""
    if r.having is not None:
        yield "rows_in.having", r.having.aggregation, "filter"
    if r.period is not None:
        yield "rows_in.period", "day" if r.period.start == r.period.end else "days", "filter"


def _fields(
    scope: _Scope, spec: QuerySpec | object, where: str
) -> Iterator[tuple[str, str | None, str]]:
    """(field, type, position) of each column a query (the spec, or its inner one) reads."""
    measures: list[Measure] = getattr(spec, "measures", [])
    dimensions: list[Dimension] = getattr(spec, "dimensions", [])
    conditions: list[Condition] = list(getattr(spec, "filters", []))
    for m in measures:
        if m.derive is not None:
            if getattr(spec, "over", None) is not None:
                yield f"derive.{m.derive.op}", "number", where
            continue
        agg, table, column = m.aggregation, m.table, m.column
        if m.metric:
            metric = next((x for x in scope.snapshot.metrics if x.id == m.metric), None)
            if metric is not None:
                agg, table, column = metric.aggregation, metric.table, metric.target_column
                conditions += [
                    Condition(table=metric.table, column=f.column, op=f.op, value=f.value)
                    for f in metric.filters
                ]
        if m.gap is not None:
            yield "gap.by", scope.kind(table, m.gap.by), "order"
            yield "gap.beside", "beside" if len(measures) > 1 else "alone", "outer"
        elif m.between is not None:
            for end, point in (("start", m.between.start), ("end", m.between.end)):
                yield f"between.{end}", scope.kind(point.table, point.column), where
                conditions += point.filters
        elif agg:
            yield f"measure.{agg}", scope.kind(table, column) if column else "rows", where
        if m.by:
            yield "measure.by", scope.kind(table, m.by), "order"
        if m.window is not None:
            yield from _window(scope, m.window)
            conditions += m.window.anchor_filters
        conditions += m.filters
        for r in m.rows_in:
            conditions += r.filters
            yield from _population(r)
            if r.date:
                yield "rows_in.date", scope.kind(r.table, r.date), "filter"
            parents = [j for j in scope.snapshot.joins if j.child_table == table]
            if r.table == table and table is not None and not parents:
                keyed = own_key(scope.snapshot.table(table)) is not None
                kind = "undated" if not r.date else "dated" if keyed else "counted"
                yield "rows_in.own", kind, "filter"
    raw = {(d.table, d.column) for d in dimensions if d.column and not d.time_grain and not d.bins}
    for d in dimensions:
        if d.time_grain and (d.table, d.column) in raw:
            yield "dimension.grain_own", scope.kind(d.table, d.column), where
        name = "dimension.bins" if d.bins else "dimension.grain" if d.time_grain else "dimension"
        if d.rows_in is not None:
            conditions += d.rows_in.filters
            yield from _population(d.rows_in)
            if d.rows_in.date:
                yield "rows_in.date", scope.kind(d.rows_in.table, d.rows_in.date), "filter"
            if not d.column:
                continue
        yield name, scope.kind(d.table, d.column), where
    for w in getattr(spec, "windows", []):
        yield from _window(scope, w)
        conditions += w.anchor_filters
    for r in getattr(spec, "rows_in", []):
        conditions += r.filters
        yield from _population(r)
        if r.date:
            yield "rows_in.date", scope.kind(r.table, r.date), "filter"
        choice = _choice(scope.snapshot, spec, r)
        if choice:
            yield "rows_in.choice", choice, "filter"
    period = getattr(spec, "period", None)
    if period is not None and period.column is not None:
        yield "period", scope.kind(period.column.table, period.column.column), "filter"
    sensed = _sense_kind(scope.snapshot, spec)
    if sensed:
        yield "sense.period", sensed, where
    a_day = _day_sense_kind(scope.snapshot, spec)
    if a_day:
        yield "sense.day", a_day, where
    joined = _join_day_kind(scope.snapshot, spec)
    if joined:
        yield "join.day", joined, where
    share = getattr(spec, "top_share", None)
    if share is not None:
        yield "top_share", _top_share_kind(spec), where
    for c in conditions:
        name, kind = _condition(scope, c)
        yield name, kind, "filter"


def _sense_kind(snapshot: KnowledgeSnapshot, spec) -> str:
    """Which reading of a period a daily snapshot's own first figure is asked
    (sense.snapshot_period, generator.SENSE_KINDS), or "" when none is asked."""
    if getattr(spec, "time_sense", "unstated") != "period" or not spec.measures:
        return ""
    m = spec.measures[0]
    table = next((t for t in snapshot.tables if t.id == m.table), None)
    if table is None or table.role != "snapshot" or not table.temporal_partition_keys:
        return ""
    day = table.temporal_partition_keys[0]
    named = spec.period.column if spec.period is not None else None
    grained = {d.column for d in spec.dimensions if d.time_grain and d.table == table.id}
    if (named is not None and named.table == table.id and named.column != day) or (grained - {day}):
        return "first"
    if any(d.time_grain == "day" for d in spec.dimensions):
        return "day"
    return "distinct" if m.aggregation == "count_distinct" else "summed"


def _day_sense_kind(snapshot: KnowledgeSnapshot, spec) -> str:
    """Which reading of a day's state the first figure of what happened is asked (an event
    table's own figure, a daily snapshot's entries; sense.event_day,
    generator.DAY_SENSE_KINDS), or "" when none is asked."""
    if getattr(spec, "time_sense", "unstated") != "day_state" or not spec.measures:
        return ""
    m = spec.measures[0]
    table = next((t for t in snapshot.tables if t.id == m.table), None)
    if table is None:
        return ""
    entries = any(c.reading == "entries" for c in [*m.filters, *spec.filters])
    daily = table.role == "snapshot" and bool(table.temporal_partition_keys)
    if table.role != "event" and not (daily and entries):
        return ""
    period = spec.period
    one = period is not None and period.start == period.end
    if one or any(d.time_grain == "day" for d in spec.dimensions):
        return "entries_day" if daily else "event_day"
    return "event_days"


def _join_day_kind(snapshot: KnowledgeSnapshot, spec) -> str:
    """How a daily snapshot a condition or a breakdown reads through a join is met
    (정의 표 join.snapshot_day, generator.JOIN_DAY_KINDS), or "" when none is read."""
    measures = [m for m in getattr(spec, "measures", []) if m.table and not m.derive]
    if not measures:
        return ""
    counted = measures[0].table
    read = {c.table for c in [*getattr(spec, "filters", []), *measures[0].filters]}
    read |= {d.table for d in getattr(spec, "dimensions", []) if d.column and not d.time_grain}
    daily = {t.id for t in snapshot.tables if t.role == "snapshot" and t.temporal_partition_keys}
    joins = [
        j
        for j in snapshot.joins
        if j.child_table == counted and j.parent_table in read and j.parent_table in daily
    ]
    if not joins:
        return ""
    if getattr(spec, "period", None) is None:
        return "newest"
    return "row_day" if all(j.aligned_on for j in joins) else "unmatched"


def _top_share_kind(spec) -> str:
    """How a top share ranks (generator.TOP_SHARE_KINDS): by two inner figures, two
    rankings of conditions of their own, within an outer breakdown, or among all the
    inner rows."""
    ranked = [m for m in spec.measures if m.ranked_by]
    if len({m.ranked_by for m in ranked}) > 1:
        return "figures"
    if len({tuple(c.model_dump_json() for c in m.filters) for m in ranked}) > 1:
        return "own"
    return "each" if spec.dimensions else "all"


def _choice(snapshot: KnowledgeSnapshot, spec, r) -> str:
    """ "named" or "tied" when the other table's rows point at two or more subjects the
    counted rows reach and none is stated; "" otherwise."""
    measures = getattr(spec, "measures", [])
    counted = next((m.table for m in measures if m.table and m.table != "over"), None)
    if r.subject or counted is None or counted == r.table:
        return ""
    theirs = {j.parent_table for j in snapshot.joins if j.child_table == r.table}
    mine = {j.parent_table for j in snapshot.joins if j.child_table == counted}
    if len(theirs & mine) < 2:
        return ""
    named = {
        j.parent_table
        for j in snapshot.joins
        if j.child_table == counted
        and any(
            c in {m.column for m in measures} | {d.column for d in getattr(spec, "dimensions", [])}
            for c, _ in j.pairs
        )
    }
    return "named" if len(named & theirs) == 1 else "tied"


def _window(scope: _Scope, w) -> Iterator[tuple[str, str | None, str]]:
    yield "window.column", scope.kind(w.column.table, w.column.column), "filter"
    yield "window.anchor", scope.kind(w.anchor.table, w.anchor.column), "filter"


def fields_of(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[tuple[str, str | None, str]]:
    """(field, type, position) of every column the spec reads."""
    scope = _Scope(snapshot)
    found: set[tuple[str, str | None, str]] = set()
    if spec.over is not None:
        inner = _Scope(snapshot)
        found |= set(_fields(inner, spec.over, "inner"))
        scope.inner = {
            f"d{i}": inner.kind(d.table, d.column) for i, d in enumerate(spec.over.dimensions)
        }
        scope.inner |= {f"m{i}": inner.result(m) for i, m in enumerate(spec.over.measures)}
    found |= set(_fields(scope, spec, "outer"))
    if spec.combined:
        found.add(("family.combined", "event", "outer"))
    if spec.over is not None:
        written = [
            *(m.table for m in spec.measures if not m.metric and not m.derive),
            *(d.table for d in spec.dimensions),
            *(c.table for c in spec.filters),
        ]
        for table in written:
            if table != "over":
                found.add(("column.named", "none" if not table else "other", "outer"))
    if spec.funnel is not None:
        f = spec.funnel
        found.add(("funnel.time", scope.kind(f.table, f.time), "order"))
        if spec.period is not None:
            found.add(("period", scope.kind(f.table, f.time), "filter"))
        for step in f.steps:
            for c in step.filters:
                name, kind = _condition(scope, c)
                found.add((name, kind, "filter"))
    if (spec.top is not None or spec.top_per_group is not None or spec.compare) and spec.measures:
        ranked = spec.top_per_group.measure if spec.top_per_group else 0
        if ranked < len(spec.measures):
            found.add(("top", scope.result(spec.measures[ranked]), "order"))
    return found


def _period_fields(compiled, snapshot: KnowledgeSnapshot) -> set[tuple[str, str | None, str]]:
    """A period with no column of its own is on each measure's time (the plan's reading),
    in each part and the inner query."""
    found: set[tuple[str, str | None, str]] = set()
    todo = [compiled.bound] if compiled.bound is not None else []
    while todo:
        bound = todo.pop()
        todo += [*bound.parts, *([bound.inner] if bound.inner is not None else [])]
        if bound.period is None or bound.period.column is not None:
            continue
        found |= {
            ("period", kind_of(snapshot, m.time.table.id, m.time.name), "filter")
            for m in bound.measures
            if isinstance(m, TimedMeasure)
        }
    return found


def spec_shapes(spec: QuerySpec) -> tuple[str, ...]:
    """The shapes a spec asks for, read from its fields (a refused spec has no plan to
    read them from): what a refused draw is counted under."""
    found: set[str] = set()
    measures = [*spec.measures, *(spec.over.measures if spec.over else [])]
    if spec.over is not None:
        found.add("over")
    if spec.funnel is not None:
        found.add("funnel")
    if spec.top_per_group is not None:
        found.add("rank")
    if spec.compare:
        found.add("compare")
    if spec.windows or any(m.window for m in measures):
        found.add("window")
    if spec.rows_in or any(m.rows_in for m in measures) or any(d.rows_in for d in spec.dimensions):
        found.add("rows_in")
    if any(d.bins for d in spec.dimensions):
        found.add("bins")
    if any(d.fill for d in spec.dimensions):
        found.add("derived")
    for m in measures:
        if m.gap:
            found.add("gap")
        if m.between:
            found.add("between")
        if m.period_shift:
            found.add("shift")
        if m.derive:
            found.add("derived")
        if m.aggregation in ("first", "last"):
            found.add("first_last")
    tables = {m.table or m.metric.rsplit(".", 1)[0] for m in spec.measures if m.table or m.metric}
    if len(tables - {"over"}) > 1:
        found.add("across")
    return tuple(sorted(found or {"single"}))


TODAY = date(2026, 9, 27)


def planned_shapes(ex: Example):
    """(the plan's shapes, the compiled plan), or (the spec's shapes, the refusal's code)."""
    try:
        spec, read = sensed(ex.world.snapshot, ex.spec)
        compiled = compile_plan(ex.world.snapshot, spec, today_is=TODAY, sense_read=read)
    except Refused as error:
        return spec_shapes(ex.spec), str(error).split(":", 1)[0]
    except Exception as error:
        return spec_shapes(ex.spec), getattr(error, "code", type(error).__name__)
    return tuple(sorted(shapes_of(compiled))), compiled


def cells(ex: Example) -> tuple[set[Cell], str]:
    """The cells a draw reaches, and "" when the plan compiler planned it (else the
    refusal's code)."""
    shapes, compiled = planned_shapes(ex)
    found = fields_of(ex.world.snapshot, ex.spec)
    refused = compiled if isinstance(compiled, str) else ""
    if not refused:
        found |= _period_fields(compiled, ex.world.snapshot)
    # A field under the inner query is the `over` shape's, whatever else the spec is.
    out = {
        ("over" if where == "inner" else s, name, kind or "-", where)
        for s in shapes
        for name, kind, where in found
    }
    return out, refused


FLOOR = 20  # draws the plan plans of each reachable cell, in 10k
# Draws aimed at a cell the plan never plans before it is left (and reported refused).
GIVE_UP = 60

# The oracle's strategies, drawn in turn with the draws aimed at a cell (`guided`).
DRAWS: list[tuple[str, Callable[[Chooser], Example]]] = [
    ("example", example),
    ("example", example),
    ("example", example),
    ("over", over_example),
    ("ranged", ranged_example),
    ("population", population_example),
    ("first_value_over", first_value_over_example),
    *((f"shaped.{k}", lambda c, k=k: shaped_example(c, k)) for k in FIGURE_SHAPES),
    *(("typed", typed_example) for _ in range(20)),
    ("two_subjects", two_subjects_example),
    ("two_subjects", two_subjects_example),
    ("snapshot_day", snapshot_day_example),
    ("during", during_example),
    ("during", during_example),
    ("own_retention", own_retention_example),
    ("sense", sense_example),
]


@dataclass
class Coverage:
    n: int
    planned: Counter = field(default_factory=Counter)  # cell -> draws the plan planned
    refused: Counter = field(default_factory=Counter)  # cell -> draws the plan refused
    codes: dict[Cell, Counter] = field(default_factory=dict)  # cell -> refusal codes
    aimed: Counter = field(default_factory=Counter)  # cell -> draws aimed at it

    def holes(self) -> list[Cell]:
        """Reachable cells no draw reaches, planned or refused: the generator's to fill."""
        return sorted(c for c in UNIVERSE if not self.planned[c] and not self.refused[c])

    def below(self, floor: int) -> list[tuple[Cell, int]]:
        return sorted(
            ((c, self.planned[c]) for c in UNIVERSE if self.planned[c] < floor),
            key=lambda x: (x[1], x[0]),
        )

    def outside(self) -> list[tuple[Cell, int]]:
        """A field, type and position planned that no shape of the universe lists (read
        as a type it was not thought to take: widen UNIVERSE, or a compiler should refuse
        it). A shape's own field met under another shape is a crossing, not listed."""
        listed = {c[1:] for c in UNIVERSE}
        return sorted((c, n) for c, n in self.planned.items() if c[1:] not in listed)


def guided(
    n: int, seed: int = 0, out: Coverage | None = None
) -> Iterator[tuple[int, str, Example]]:
    """The oracle's draws: one in four a strategy in turn (DRAWS), the others aimed at the
    reachable cell planned least so far (and aimed at least) and two more of its shape and
    type, until each is planned FLOOR times or aimed at GIVE_UP times. Coverage-guided,
    and the same for the same code: the survey and the matrix see the same draws."""
    out = out if out is not None else Coverage(n)
    order = sorted(UNIVERSE)
    for i in range(n):
        c = RandomChooser(seed * 1_000_003 + i)
        open_ = (
            [x for x in order if out.planned[x] < FLOOR and out.aimed[x] < GIVE_UP] if i % 4 else []
        )
        if open_:
            target = min(open_, key=lambda x: (out.planned[x], out.aimed[x]))
            # Two more of its shape and type, planned least: one draw aims at three.
            # (Not one the plan has refused whenever aimed at: it would refuse the draw.)
            more = sorted(
                (
                    x
                    for x in open_
                    if x != target
                    and x[0] == target[0]
                    and x[2] == target[2]
                    and (out.planned[x] or out.aimed[x] < 3)
                ),
                key=lambda x: (out.planned[x], out.aimed[x]),
            )[:2]
            for aimed in (target, *more):
                out.aimed[aimed] += 1
            name, ex = "targeted", targeted_example(c, target, *more)
        else:
            name, strategy = DRAWS[(i // 4) % len(DRAWS)]
            ex = strategy(c)
        found, refused = cells(ex)
        for cell in found:
            if not refused:
                out.planned[cell] += 1
            else:
                out.refused[cell] += 1
                out.codes.setdefault(cell, Counter())[refused] += 1
        yield i, name, ex


def coverage(n: int, seed: int = 0) -> Coverage:
    out = Coverage(n)
    for _ in guided(n, seed, out):
        pass
    return out


def report(cov: Coverage, floor: int = FLOOR) -> str:
    """The matrix's holes (drawn by nothing), the cells the plan refuses whenever drawn
    (with their codes), and the cells planned fewer than `floor` times."""
    below = cov.below(floor)
    holes = cov.holes()
    refused = [c for c, n in below if n == 0 and cov.refused[c]]
    thin = [(c, n) for c, n in below if n]
    covered = len(UNIVERSE) - len(below)
    lines = [
        f"coverage: {cov.n} draws, {len(UNIVERSE)} reachable cells (shape, field, type, position)",
        f"  planned >= {floor}: {covered}",
        f"  planned 1..{floor - 1}: {len(thin)}",
        f"  drawn, always refused by the plan: {len(refused)}",
        f"  never drawn: {len(holes)}",
    ]
    if holes:
        lines += ["", "never drawn:", *(f"  {c}" for c in holes)]
    if refused:
        lines += ["", "drawn, always refused (code: draws):"]
        lines += [
            f"  {c}  " + ", ".join(f"{k}: {v}" for k, v in cov.codes[c].most_common(2))
            for c in refused
        ]
    if thin:
        lines += ["", f"planned under {floor}:", *(f"  {n:>3}  {c}" for c, n in thin)]
    outside = cov.outside()
    if outside:
        lines += ["", "planned, outside the universe:", *(f"  {n:>3}  {c}" for c, n in outside)]
    return "\n".join(lines)
