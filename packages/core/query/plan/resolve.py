"""resolve: QuerySpec + KnowledgeSnapshot -> BoundSpec (query-compiler.md).

Every name becomes a knowledge object; what the knowledge does not bind to one thing is
a coded ResolveError, never a guess. A measure's time dimension is its metric's own
date, else the date the period is named on, else the time bucket of its table, else a
snapshot's day, else the table's one date: a dated partition is the meaning of a period
only when the table has no other date. Joins follow a unique shortest chain; coverage
does not choose between relationships with different meanings.

The shapes the plan does not compute yet are refused here, before anything is bound
(`plan.unplanned`, naming the field).
"""

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from typing import Any

from core.knowledge.labels import labelled, table_label
from core.knowledge.model import (
    ColumnKnowledge,
    ConceptBinding,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.query.contradiction import SPEC_CODE, in_spec
from core.query.default_filter import defaulted_by
from core.query.held import tag_of
from core.query.over_columns import as_inner_columns, direct_dimensions
from core.query.plan.as_of import as_of_its_end, graded_by_its_state
from core.query.plan.belonging import Asked, Belonging, Named, belonging, with_belonging
from core.query.plan.belonging import Written as ConditionWritten
from core.query.plan.bound import (
    Additivity,
    BoundDimension,
    BoundGiven,
    BoundJoin,
    BoundMeasure,
    BoundOneRow,
    BoundSpec,
    BoundStep,
    OneOf,
    Shift,
    SpecPath,
)
from core.query.plan.conditions import columns_written, group_labels, labels_checked
from core.query.plan.errors import PartUnmet, ResolveError, Unsupported
from core.query.plan.expression import as_given, sql_type_of
from core.query.plan.periods import check_quote
from core.query.plan.resolve_fields import (
    Placed,
    _compare,
    _counted,
    _decimals_of_numbers,
    _denominator,
    _derived,
    _entries_placed,
    _metric,
    _moved,
    _named_column,
    _one,
    _period,
    _time_columns,
    _top_per_group,
    dated_by,
    figure_kind,
    incomplete,
    of_its_group,
    overall_checked,
    ranking,
    set_fields,
    time_of,
)
from core.query.plan.resolve_tables import (
    _MOST_CHAINS,
    DATA_UNMET,
    _condition,
    _followed,
    _is_time,
    _reaches,
    _table,
    bound_column,
    bound_table,
    candidate_paths,
    held_on,
    join_path,
    read_by,
    relationships,
    route_text,
    table_rules,
    with_scope_orphans,
)
from core.query.plan.roster import bound_roster, one_roster
from core.query.plan.same_rows import Chain, standing_for
from core.query.plan.single import sql_type
from core.query.plan.top_share import bound_share, check_asked, ranked_spec
from core.query.spec import (
    FRACTION_PLACES,
    RANK_OPS,
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    GivenIn,
    InnerQuery,
    Labels,
    Mapped,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    comes_to,
    on_day,
    one_rows,
    required,
    with_columns,
)
from core.query.sticky import problems as reading_problems
from core.query.subjects import named_apart

# The fields a derived figure does not take: they are its base measure's (D17).
_NOT_DERIVED = (
    "metric",
    "aggregation",
    "table",
    "column",
    "by",
    "filters",
    "rows_in",
    "gap",
    "between",
    "expression",
    "window",
    "period_shift",
    "opening",
    "divide_by",
    "denominator_scope",
    "when_missing",
    "ranked_by",
    "given_in",
)


def _as_counted(snapshot: KnowledgeSnapshot, base: Measure, name: str) -> object:
    """A base measure's field as it is counted: a metric's own table, aggregation and
    column where the measure names the metric and not them."""
    value = getattr(base, name)
    if value or base.metric is None:
        return value
    metric = next((x for x in snapshot.metrics if x.id == base.metric), None)
    if metric is None:
        return value
    own = {"table": metric.table, "aggregation": metric.aggregation, "column": metric.target_column}
    return own.get(name, value)


def _trees(spec: QuerySpec | InnerQuery) -> list[SpecPath]:
    """Where a spec writes a condition tree or labels (definition table cond.tree,
    dim.labels, measure.labels), or a case in a number computed on the row
    (expression.case)."""
    found = [f"filters[{i}]" for i, c in enumerate(spec.filters) if isinstance(c, ConditionTree)]
    for i, m in enumerate(spec.measures):
        if any(isinstance(c, ConditionTree) for c in m.filters):
            found.append(f"measures[{i}].filters")
        if m.labels is not None:
            found.append(f"measures[{i}].labels")
        if m.expression is not None and _cased(m.expression):
            found.append(f"measures[{i}].expression")
    found += [f"dimensions[{i}].labels" for i, d in enumerate(spec.dimensions) if d.labels]
    return found


def _cased(e: Expression) -> bool:
    return e.case is not None or any(_cased(x) for x in e.inside())


def _outer_entity_list(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """An outer record list with an identified inner key and filters and labels on those rows."""
    inner = spec.over
    if not inner or spec.measures or not any(isinstance(c, ConditionTree) for c in spec.filters):
        return False
    labels = [d.labels for d in spec.dimensions if d.labels]
    if not labels or any(d.table != "over" for d in spec.dimensions):
        return False
    identified = {o.column for o in spec.outputs if o.identifier and o.form == "value"}
    keys = {
        (t.id, t.key_columns[0])
        for t in snapshot.tables
        if t.key_verified and len(t.key_columns) == 1
    }
    direct = direct_dimensions(inner)
    if not any(
        d.label in identified
        and d.column in direct
        and (direct[d.column].table, direct[d.column].column) in keys
        and not (d.labels or d.via or d.bins or d.time_grain or d.rows_in or d.membership or d.fill)
        for d in spec.dimensions
    ):
        return False
    outputs = {f"d{i}" for i in range(len(inner.dimensions))} | {
        f"m{i}" for i in range(len(inner.measures))
    }

    def on_result(c: Condition | ConditionTree) -> bool:
        if isinstance(c, ConditionTree):
            return bool(c.items) and all(on_result(item) for item in c.items)
        return (
            c.table == "over"
            and c.column in outputs
            and not (c.via or c.code_set or c.reading or c.defined)
        )

    return all(on_result(c) for c in spec.filters) and all(
        on_result(branch.when) for label in labels for branch in label.branches
    )


def _unplanned(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
    labels_checked(spec)
    if spec.funnel or spec.during or spec.top_share:
        # A tree, a case or labels are conditions on a question's own rows and groups, a
        # table's or an inner result's (cond.tree; an inner query is a question of its own):
        # not planned yet in a funnel's steps, periods' rows or a share's ranks.
        trees = _trees(spec)
        if trees:
            raise Unsupported("plan.unplanned", field=trees[0])
    if spec.during and (spec.over or spec.funnel or spec.windows):
        raise Unsupported("plan.unplanned", field="during")
    if spec.near and (spec.over or spec.funnel):
        # Rows near another table's are planned on a question's own rows (plan/near.py).
        raise Unsupported("plan.unplanned", field="near")
    for i, m in enumerate(spec.measures):
        if m.derive is not None:
            # The base's own fields written again on its derivation are the same words
            # twice, as phase 1 reads them: read once; any other is a contradiction. Its
            # fields as counted: a metric's own table written on its ratio is its table
            # (phase 1's reading).
            base = spec.measures[m.derive.of] if 0 <= m.derive.of < len(spec.measures) else None
            extra = [
                name
                for name in _NOT_DERIVED
                if getattr(m, name)
                and (base is None or _as_counted(snapshot, base, name) != getattr(m, name))
            ]
            if extra == ["when_missing"] and tag_of(m) is not None:
                # Said beside a definition whose number is made of others (held.placed): which
                # of their rows it is asked of is not said, and never left out.
                raise Unsupported("plan.unplanned", field=f"measures[{i}].when_missing")
            if extra:
                raise ResolveError("derive.fields", measure=m.label, fields=", ".join(extra))
            continue
        if m.denominator_scope is not None and not (
            m.aggregation == "avg" and m.expression is not None and not m.metric and not m.divide_by
        ):
            metric = next((x for x in snapshot.metrics if x.id == m.metric), None)
            denominator = _denominator(snapshot, m, metric)
            if denominator is None or _metric(snapshot, denominator).aggregation not in (
                "count",
                "count_distinct",
                "sum",
            ):
                raise Unsupported("plan.unplanned", field=f"measures[{i}].denominator_scope")
        if m.gap is not None and m.between is not None:
            raise ResolveError("gap.between", measure=m.label)


def _populations_stated(spec: QuerySpec, question: str | None) -> None:
    """Definition table rows_in.period: a rows_in's own days are stated as the question's period is,
    in the question's words naming their year (an inner query's, when it is resolved)."""
    for r in (
        *spec.rows_in,
        *(r for m in spec.measures for r in m.rows_in),
        *(d.rows_in for d in spec.dimensions if d.rows_in is not None),
    ):
        if r.period is not None:
            if r.period.quote is None and question is not None:
                # A new field, of no spec stored before quotes: its days are always said.
                raise ResolveError("rows_in.period_unquoted", table=r.table)
            check_quote(r.period, question)


def resolve(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today: date,
    question: str | None = None,
) -> BoundSpec:
    bound = _resolved(snapshot, spec, today=today, question=question)
    if graded_by_its_state(spec) and not any(
        isinstance(c, BoundOneRow) and c.or_has_none for _, c in (bound.inner or bound).filters
    ):
        # A label asks for a thing's state, and what is counted is not the things: the other rows
        # of each, which the period was to leave out, would be counted for all time.
        raise Unsupported("plan.unplanned", field="one_row.as_of")
    return bound


def _resolved(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today: date,
    question: str | None = None,
) -> BoundSpec:
    if not spec.answerable:
        raise ResolveError("answer.unanswerable", reason=spec.reason or "답할 수 없는 질문입니다.")
    spec = as_of_its_end(snapshot, on_day(spec, today))
    # Its applied default filters' scope: a selected path must reach that scope.
    snapshot = with_scope_orphans(snapshot, spec.defaulted, held_on(snapshot, spec))
    if spec.parts:
        # Parts are a question split, never a figure's (answer._split): both at once is two
        # readings of one spec, refused by both compilers alike.
        raise ResolveError("spec.parts_answerable")
    outer_entity_list = _outer_entity_list(snapshot, spec)
    _unplanned(snapshot, spec)
    _populations_stated(spec, question)
    for code, values in reading_problems(snapshot, spec):
        raise ResolveError(code, **values)
    _entries_placed(spec)
    _rows_planned(spec)
    if spec.funnel is not None:
        return _funnel(snapshot, spec, today, question)
    if not (spec.measures or spec.dimensions):
        raise ResolveError("answer.nothing")
    computed = [m.model_dump(exclude={"label"}) for m in spec.measures]
    if any(m in computed[:i] for i, m in enumerate(computed)):
        raise ResolveError("measure.duplicate")
    if (spec.top or spec.offset) and not spec.measures:
        raise ResolveError("top.no_measure")
    if spec.time_sense != "unstated" and not spec.measures:
        # Its breakdowns listed, no figure: the sense of time is a figure's (settle.by_sense),
        # and which of a listing's rows one picks is not planned yet.
        raise Unsupported("plan.unplanned", field="time_sense")
    check_asked(spec)
    overall_checked(spec)
    if spec.over is not None:
        # Count the inner rows again, or list the dimensions selected by an explicit
        # outer predicate or classification. An inner result has no period to shift.
        if not spec.measures and not outer_entity_list:
            raise ResolveError("measures.none")
        if any(m.moved for m in spec.measures):
            raise ResolveError("shift.over_unsupported")
        return _over(snapshot, spec, today, question)
    counted_ids = _counted(snapshot, spec)
    if counted_ids:
        _named_column(snapshot, spec, counted_ids)
    if any(m.moved for m in spec.measures):
        # Definition table shift.period: no time bucket beside it, and a period to move. The bucket
        # first: a trend refused for its missing period came back with one and was refused
        # again; told it is a trend, the intent's retry compares with the value before.
        of = "shift" if any(m.period_shift for m in spec.measures) else "opening"
        if any(d.time_grain for d in spec.dimensions):
            raise ResolveError(f"{of}.time_dimension")
        if spec.period is None:
            raise ResolveError(f"{of}.period")
    placed = _placed(snapshot, spec, counted_ids)
    if len(placed) > 1:
        if spec.top is not None and spec.top.rows:
            # Figures of several parts met: whose rows a pick would be, not planned yet.
            raise Unsupported("plan.unplanned", field="top.rows")
        beside = next((i for i, m in enumerate(spec.measures) if m.overall is not None), None)
        if beside is not None:
            # Figures of several parts met: over every row of which part, not planned yet.
            raise Unsupported("plan.unplanned", field=f"measures[{beside}].overall")
        if spec.near:
            # Figures of several tables or dates, each a part: not yet planned near another's.
            raise Unsupported("plan.unplanned", field="near")
        return _met(snapshot, spec, placed, counted_ids, today, question)
    shift = next((key[2] for key in placed), None)
    if shift is not None:
        # Every figure moved alike: the question over the moved period.
        tables = [_table(snapshot, t) for t in counted_ids]
        moved = spec.model_copy(update={"period": _moved(snapshot, spec, tables, today, shift)})
        bound = _one(snapshot, moved, counted_ids, today, None)
        assert bound.period is not None
        return replace(
            bound, period=replace(bound.period, shift=shift), set_fields=set_fields(spec)
        )
    return _one(snapshot, spec, counted_ids, today, question)


def _rows_planned(spec: QuerySpec) -> None:
    """Definition table top.rows: rows are picked of one table's question; of an inner query or
    over one, not planned yet."""
    if spec.over is not None and spec.over.top is not None and spec.over.top.rows:
        raise Unsupported("plan.unplanned", field="over.top.rows")
    if spec.over is not None and spec.top is not None and spec.top.rows:
        raise Unsupported("plan.unplanned", field="top.rows")


def _written(table: str, conditions: Sequence[Condition]) -> tuple[str, frozenset[Any]]:
    """A step's rows as written alike (D7): `=` of a list and `in` the same, `!=` of a
    list and `not in`, one value a list of one, values in any order."""
    found = set()
    for c in conditions:
        op = c.op
        values: tuple[str, ...]
        if op in ("=", "in", "!=", "not in"):
            op = "in" if op in ("=", "in") else "not in"
            values = tuple(sorted(set(c.value if isinstance(c.value, list) else [c.value])))
        else:
            values = tuple(c.value) if isinstance(c.value, list) else (c.value,)
        found.add((c.table, c.column, op, values))
    return table, frozenset(found)


def _one_subject(snapshot: KnowledgeSnapshot, before: BoundStep, step: BoundStep) -> None:
    """Definition table funnel.subject: whoever reached a step is looked for in a later one by
    the value the two steps' columns hold, so a code of a customer's is not one step's and an
    id of theirs another's: nobody would go on."""
    apart = named_apart(
        snapshot,
        (before.table.id, before.subject.name),
        (step.table.id, step.subject.name),
    )
    if apart is None:
        return
    parent, theirs, its = apart
    raise ResolveError(
        "funnel.step_subject",
        step=step.label,
        other=before.label,
        table_label=table_label(snapshot, parent),
        column_label=labelled(snapshot, parent, its),
        other_label=labelled(snapshot, parent, theirs),
    )


def _funnel(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, question: str | None
) -> BoundSpec:
    funnel = spec.funnel
    assert funnel is not None
    extra = [
        name
        for name, value in (
            ("measures", spec.measures),
            ("dimensions", spec.dimensions),
            ("rows_in", spec.rows_in),
            ("top", spec.top),
            ("sort", spec.sort),
            ("top_per_group", spec.top_per_group),
            ("compare", spec.compare),
            ("offset", spec.offset),
        )
        if value
    ]
    if extra:
        raise ResolveError("funnel.fields", fields=", ".join(extra))
    steps = []
    written = []
    for i, s in enumerate(funnel.steps):
        table = _table(snapshot, s.table or funnel.table)
        subject = s.subject or funnel.subject
        time = s.time or (funnel.time if table.id == funnel.table else None)
        if time is None:
            raise ResolveError("funnel.step_time", step=s.label)
        for c in s.filters:
            if c.table != table.id:
                raise ResolveError("funnel.step_filter", step=s.label, table=table.id)
        written.append(_written(table.id, s.filters))
        steps.append(
            BoundStep(
                label=s.label,
                table=bound_table(table),
                subject=bound_column(table, subject),
                time=bound_column(table, time),
                filters=tuple(_condition(snapshot, table.id, c) for c in s.filters),
                again=tuple(j for j in range(i) if written[j] == written[i]),
                source=f"funnel.steps[{i}]",
            )
        )
        for before in steps[:i]:
            _one_subject(snapshot, before, steps[i])
    tables = list(dict.fromkeys(s.table.id for s in steps))
    conditions = columns_written(spec.filters, "filters")
    for c in conditions:
        if c.table not in tables:
            raise ResolveError("funnel.filter_table", table=c.table)
    counted = [_table(snapshot, t) for t in tables]
    period = _period(snapshot, spec, counted, today, question)
    if period is not None and period.column is not None:
        named = period.column
        if not any(s.time.table.id == named.table.id and s.time.name == named.name for s in steps):
            raise ResolveError(
                "period.column_unused",
                column=named.name,
                column_label=named.label,
                measure="funnel",
                own=steps[0].time.label,
            )
    filters = tuple(
        (f"filters[{i}]", _condition(snapshot, c.table, c)) for i, c in enumerate(conditions)
    )
    return BoundSpec(
        tables=tuple(bound_table(t) for t in counted),
        measures=(),
        dimensions=(),
        filters=filters,
        period=period,
        rules=tuple((t.id, table_rules(snapshot, t)) for t in counted),
        top=None,
        lowest=False,
        offset=0,
        set_fields=set_fields(spec),
        steps=tuple(steps),
    )


_OVER_COLUMN = re.compile(r"^(d|m)(\d+)$")


def _inner_type(snapshot: KnowledgeSnapshot, inner: QuerySpec, column: str) -> str:
    """The type of an inner result's column, as the outer question reads it."""
    found = _OVER_COLUMN.match(column)
    assert found is not None
    index = int(found[2])
    if found[1] == "d":
        d = inner.dimensions[index]
        if d.time_grain:
            return "date"
        if _named_groups(d):
            return "string"
        if d.given_in is not None:
            return _type_given(snapshot, d.table, d.column, [d.given_in])
        known = next((c for c in _table(snapshot, d.table).columns if c.name == d.column), None)
        return known.type if known else "string"
    m = inner.measures[index]
    if m.derive is not None:
        return _derived_type(snapshot, inner, m.derive)
    if m.labels is not None:
        return "string"
    agg: str | None
    table: str | None
    target: str | None
    if m.metric:
        metric = _metric(snapshot, m.metric)
        agg, table, target = metric.aggregation, metric.table, metric.target_column
    else:
        agg, table, target = m.aggregation, m.table, m.column
    if agg in ("count", "count_distinct"):
        return "bigint"
    if agg == "list":
        return "string"
    if agg in ("min", "max", "first", "last") and table and target:
        if m.given_in:
            return _type_given(snapshot, table, target, m.given_in)
        # A row's own value (a first purchase's kind, a first day): its column's type, as
        # phase 1 reads it (compiler/over.py).
        known = next((c for c in _table(snapshot, table).columns if c.name == target), None)
        return known.type if known else "double"
    return "double"


def _type_given(
    snapshot: KnowledgeSnapshot, table: str, column: str, given: Sequence[GivenIn]
) -> str:
    """The type of a column's values in the unit they are given in (definition table
    measure.given_in)."""
    turns = [BoundGiven(c.table, c.column, g.op, g.by) for g in given for c in g.columns]
    kept = bound_column(_table(snapshot, table), column)
    return sql_type_of(as_given(kept, turns), column)


def _derived_type(snapshot: KnowledgeSnapshot, inner: QuerySpec, d: Derived) -> str:
    """An inner figure made of the others, typed as the plan makes it (derived._type): a
    difference or a sum of two whole numbers whole, a place among the rows whole (a rank,
    a bucket) or a fraction of them (a percent rank, a cumulative share), any other a
    fraction."""
    if d.op in RANK_OPS:
        return "double" if d.op in FRACTION_PLACES else "bigint"
    if d.op in _ADDED:
        # Whatever sums and differences these are of in their turn.
        places = comes_to(inner.measures, *d.reads(), through=_ADDED)
        kinds = [_inner_type(snapshot, inner, f"m{i}") for i in places]
        if all(sql_type(kind) in _WHOLE for kind in kinds):
            return "bigint"
        if len({sql_type(kind) for kind in kinds}) == 1:
            return kinds[0]
    return "double"


def _named_groups(d: Dimension) -> bool:
    """A breakdown whose values are names of what it groups, never a column's own: a number's
    ranges, labels, or with rows elsewhere and without."""
    return bool(d.bins or d.labels or d.rows_in)


# The figures of two that keep the type of both (derived._type).
_ADDED = frozenset({"difference", "sum"})
# The whole-number types a sum of two keeps whole (derived._INTEGERS).
_WHOLE = frozenset({"TINYINT", "SMALLINT", "INTEGER", "BIGINT"})


def _inner_column(snapshot: KnowledgeSnapshot, inner: QuerySpec, column: str) -> ColumnKnowledge:
    """An inner result's column as the outer question reads it: its type, the inner figure's
    own label (what the notes call it, not its position), and a date of the counted rows
    (a breakdown on one, a first or last day of one) still a date, written as its column
    writes days, so the outer question may bucket it (new subjects by their first day, as
    phase 1 answered)."""
    found = _OVER_COLUMN.match(column)
    assert found is not None
    index = int(found[2])
    source: tuple[str | None, str | None] = (None, None)
    if found[1] == "d":
        d = inner.dimensions[index]
        label = d.label
        if d.time_grain:
            return ColumnKnowledge(name=column, type="date", role="time", label=label)
        source = (None, None) if _named_groups(d) else (d.table, d.column)
    else:
        m = inner.measures[index]
        label = m.label
        metric = _metric(snapshot, m.metric) if m.metric else None
        agg = metric.aggregation if metric else m.aggregation
        if agg in ("min", "max", "first", "last"):
            source = (metric.table, metric.target_column) if metric else (m.table, m.column)
    table, name = source
    known = (
        next((c for c in _table(snapshot, table).columns if c.name == name), None)
        if table and name
        else None
    )
    if known is not None and _is_time(known):
        update = {"name": column, "label": label, "partition_key": False}
        return known.model_copy(update=update)
    kind = _inner_type(snapshot, inner, column)
    return ColumnKnowledge(name=column, type=kind, role="dimension", label=label)


# Of the outer figures made after aggregating that are not of two (D20): a share of the
# group's total (within a breakdown or of all), a running total along an inner date, and
# a group's place among the outer groups (derive.rank).
_OVER_ALONG = frozenset({"running_total", "share", *RANK_OPS})
# An inner figure of each subject's row among the others: its share, its place (derive.rank).
_OVER_INNER = frozenset({"share", *RANK_OPS})
# The figures an exact reading may put between two of the values read: the engine's is one of the
# two (plan/lower_figures.py). A median is worked out exactly (plan/median.py).
_BETWEEN_VALUES = frozenset({"p90", "p95", "p99"})


def _over(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, question: str | None
) -> BoundSpec:
    """The inner query bound as a question of its own; the outer one bound over its rows,
    a table of the inner result's columns."""
    over = spec.over
    assert over is not None
    if not over.measures:
        raise ResolveError("over.measures")
    for i, m in enumerate(over.measures):
        # Definition table over.inner_cut: the inner query is a question of its own, but
        # one result row of each subject, read along no time (no calendar of its rows).
        if m.derive is not None and not (of_its_group(m.derive) or m.derive.op in _OVER_INNER):
            raise Unsupported("over.inner_along", measure=m.label)
        if m.overall is not None:
            raise Unsupported("plan.unplanned", field=f"over.measures[{i}].overall")
        if m.decimals is not None:
            # Definition table measure.decimals: an inner figure is read again by the outer
            # question, never shown; the places are the shown figure's.
            raise ResolveError("decimals.unshown", measure=m.label)
    # Its outer columns read by their inner position, as phase 1 reads them (one function).
    spec = as_inner_columns(spec)
    if spec.rows_in or any(d.rows_in for d in spec.dimensions):
        raise Unsupported("plan.unplanned", field="rows_in")
    for i, m in enumerate(spec.measures):
        along = (
            m.derive is not None and not of_its_group(m.derive) and m.derive.op not in _OVER_ALONG
        )
        if m.rows_in or along:
            # A figure read along time over an inner result: not yet planned.
            raise Unsupported("plan.unplanned", field=f"measures[{i}]")
        if m.derive is not None:
            continue  # of outer figures in one group, planned as a table's (D20)
        if m.metric or not m.aggregation:
            raise ResolveError("over.aggregation", measure=m.label)
    if spec.period and over.period and spec.period != over.period:
        raise ResolveError("over.period")
    if spec.top_share is not None and over.top is not None:
        # The top percents of the first n subjects: not planned yet.
        raise Unsupported("plan.unplanned", field="over.top")
    inner_spec = QuerySpec(
        answerable=True,
        measures=over.measures,
        dimensions=over.dimensions,
        filters=over.filters,
        period=over.period or spec.period,
        windows=over.windows,
        rows_in=over.rows_in,
        compare=over.compare,
        top=over.top,
        # Whose rows are asked of is said of the whole question (scope.default_filter).
        defaulted=spec.defaulted,
    )
    inner = resolve(snapshot, inner_spec, today=today, question=question)
    for i, m in enumerate(spec.measures):
        if m.aggregation in _BETWEEN_VALUES and _of_chosen_rows(over, inner):
            # Left to the next way of answering, which works one out exactly.
            raise Unsupported("plan.unplanned", field=f"measures[{i}].aggregation")
    names = [f"d{i}" for i in range(len(over.dimensions))] + [
        f"m{i}" for i in range(len(over.measures))
    ]
    # Every outer column is an inner position on "over" by now: misnamed_over_columns
    # refused any other name before planning, and as_inner_columns put them there.
    columns = [_inner_column(snapshot, inner_spec, n) for n in names]
    # The name beside an inner breakdown's code, which the inner result holds (d{i}_name),
    # for an outer breakdown by that code to show it too.
    named = {f"d{d.index}" for d in inner.dimensions if _named_alone(d)}
    columns += [ColumnKnowledge(name=f"{n}_name", type="string", role="dimension") for n in named]
    asked = spec
    if spec.top_share is not None:
        # Definition table over.top_share: the inner rows read for each percent, and in whose share.
        types = {n: _inner_type(snapshot, inner_spec, n) for n in names}
        asked, more = ranked_spec(spec, types)
        columns += more
    rows = TableKnowledge(
        id="over",
        source_id="",
        database="over",
        name="over",
        label="안쪽 결과",
        role="event",
        columns=columns,
    )
    known = snapshot.model_copy(update={"tables": [*snapshot.tables, rows], "joins": []})
    outer = _one(
        known, asked.model_copy(update={"over": None, "period": None}), ["over"], today, None
    )
    if spec.top_share is not None:
        outer = bound_share(spec, outer)
    # A label's groups are not its column's: the first of what its conditions read, it neither
    # names a group nor tells the rows of one from another's.
    kept = {d.column.name for d in outer.dimensions if d.labels is None}
    measures = tuple(_one_row_each(m, names, len(over.dimensions), kept) for m in outer.measures)
    dimensions = tuple(
        replace(d, name=bound_column(rows, f"{d.column.name}_name"))
        if d.column.name in named and d.grain is None and not d.bins and d.labels is None
        else d
        for d in outer.dimensions
    )
    roster = bound_roster(snapshot, spec, dimensions, outer.filters, inner=inner)
    return replace(
        outer,
        inner=inner,
        measures=measures,
        dimensions=dimensions,
        set_fields=set_fields(spec),
        roster=roster,
        rules=(*outer.rules, (roster.table.id, roster.rules)) if roster else outer.rules,
    )


def _of_chosen_rows(over: InnerQuery, inner: BoundSpec) -> bool:
    """Whether which rows an inner query makes is said by more than plain conditions: a tree,
    a case or labels, every registered thing, or what each figure of several tables keeps."""
    return bool(_trees(over)) or any(d.fill for d in over.dimensions) or inner.counted_apart


def _named_alone(d: BoundDimension) -> bool:
    """Whether an inner breakdown's name is its code's alone: through a join by the code
    only, or the row's own name of a key of the code only. A name through a composite
    key (a server within a game) is shown inside only grouped by every part of it; outside,
    beside the code alone, it would split one code into as many groups as it has names."""
    if d.name is None or d.grain is not None or d.bins:
        return False
    extra = d.name.via[len(d.column.via) :]
    if extra:
        return len(extra[-1].pairs) == 1
    table = d.name.table.knowledge
    keys = [k for k in table.key_columns if k not in table.temporal_partition_keys]
    return keys in ([], [d.column.name])


def _one_row_each(m: BoundMeasure, names: list[str], keys: int, kept: set[str]) -> BoundMeasure:
    """D20 (phase 1's _one_row_each): the inner rows are one per their breakdown, so the
    distinct subjects of one of its columns are one row each of what the outer breakdown
    keeps of the rest. Then they add up across the outer groups: a share of them is read
    (a share of players by their purchase band within each game)."""
    inner = set(names[:keys])
    column = m.target.name if m.target is not None else None
    if m.agg != "count_distinct" or column not in inner or not inner - {column} <= kept:
        return m
    return replace(m, additivity=Additivity("additive"))


# (the table, the date its figures are bucketed by, the period's move: definition table
# shift.period)
Part = tuple[str, str | None, Shift | None]


def _axis_dimension(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> Dimension | None:
    """The time bucket of a counted table's date: the axis every figure is read along,
    each on its own date (§2.3, D12)."""
    for d in spec.dimensions:
        timed = d.time_grain and d.column and d.table in counted and not d.via
        if timed and d.column in _time_columns(_table(snapshot, d.table)):
            return d
    return None


def _part_of(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table_id: str,
    metric_time: str | None,
    axis: Dimension | None,
) -> tuple[str, str | None]:
    """Where a figure is aggregated: its table, and along a trend the date it is bucketed
    by: its metric's own date, else the trend's when of its table, else its own time. None of its
    table's where its rows are dated by those they belong to (_counted_by): they are bucketed by
    that date too, where the trend is of it. None either of a table that has no date, whose rows
    belong to those the trend is of (_of_its_rows): by the date of the row each belongs to, as
    where the figure is asked by itself."""
    if axis is None:
        return table_id, None
    if metric_time:
        return table_id, metric_time
    on = spec.period.column if spec.period is not None else None
    if on is not None and dated_by(snapshot, on) == table_id:
        if (axis.table, axis.column) != (on.table, on.column):
            raise Unsupported("plan.unplanned", field="period.column.via")
        return table_id, None
    if axis.table == table_id:
        return table_id, axis.column
    table = _table(snapshot, table_id)
    time, candidates = time_of(spec, table, None)
    if time is None:
        if candidates:
            raise ResolveError(
                "time.ambiguous",
                table=table.id,
                table_label=table.label or table.id,
                candidates=", ".join(candidates),
            )
        if _of_its_rows(snapshot, table_id, axis.table or ""):
            return table_id, None
        raise ResolveError("period.no_time", measure="-", table=table.label or table.id)
    return table_id, time


def _of_its_rows(snapshot: KnowledgeSnapshot, table_id: str, parent: str) -> bool:
    """Whether each row of a table belongs to one row of `parent`, in one way, and that row is
    found whatever its day: a table kept by the day is met on its newest day alone."""
    ways = relationships(snapshot, table_id, parent)
    return len(ways) == 1 and not any(
        _table(snapshot, join.parent_table).temporal_partition_keys
        for chain in ways[0]
        for join in chain
    )


def _placed(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, counted: list[str]
) -> dict[Part, list[Placed]]:
    """The parts the measures are aggregated in, in order; a ratio whose denominator is
    of another part is split into its two sides, each read in its own."""
    axis = _axis_dimension(snapshot, spec, counted)
    parts: dict[Part, list[Placed]] = {}
    for i, m in enumerate(spec.measures):
        if m.derive is not None or m.labels is not None:
            continue  # made of the others' figures
        metric = _metric(snapshot, m.metric) if m.metric else None
        table = metric.table if metric else m.table
        if not table:
            raise incomplete(snapshot, spec, m)
        key = (
            *_part_of(snapshot, spec, table, metric.time_column if metric else None, axis),
            m.moved,
        )
        below_id = _denominator(snapshot, m, metric)
        if below_id is None:
            parts.setdefault(key, []).append(Placed(i, m))
            continue
        below = _metric(snapshot, below_id)
        other = (*_part_of(snapshot, spec, below.table, below.time_column, axis), m.moved)
        if other == key:
            parts.setdefault(key, []).append(Placed(i, m))
            continue
        if m.denominator_scope == "defined_rows":
            # Different populations/dates do not share the numerator's measured
            # values. Do not silently claim to narrow this denominator.
            raise Unsupported("plan.unplanned", field=f"measures[{i}].denominator_scope")
        if m.when_missing is not None:
            # As of a ratio within one part (measure.when_missing): only its numerator's
            # rows would be asked for their values.
            raise Unsupported("plan.unplanned", field=f"measures[{i}].when_missing")
        parts.setdefault(key, []).append(Placed(i, m, name=f"m{i}_above", divide=False))
        denominator = Measure(metric=below.id, label=f"{m.label}/")
        parts.setdefault(other, []).append(Placed(i, denominator, name=f"m{i}_below"))
    return parts


# A column a part's rows do not find.
_UNREACHABLE = "across.unreachable"


@dataclass(frozen=True)
class _Found:
    """Where a part's table finds a column (_read_as)."""

    table: str
    column: str
    via: tuple[str, ...] = ()
    # The two columns of the shared axis it is read by, as a note names them, and how many
    # values they share.
    axis: tuple[str, str, int] | None = None
    # What `via` is followed for, where the question named no relationship and several are
    # one: a part names the path it is read by, which would say the question did.
    one_of: OneOf | None = field(default=None, compare=False)


def _said_of(
    snapshot: KnowledgeSnapshot,
    level: QuerySpec | InnerQuery,
    part: str,
    counted: Collection[str],
    table: str,
    via: Sequence[str],
    told: bool,
) -> Sequence[str]:
    """The path a column of `table` is named by, as far as it is said of the part's rows. One
    from another counted table whose rows would be read by it unnamed says nothing of these: they
    are read by the one relationship they have there, or refused where they have several
    (definition table across.via). One that had to be named, of several or longer than the
    nearest, says whose the column is, and these rows' is that of the row they belong to there
    (_onward). One from no counted table stays: read after their way to it, or refused
    (path.from_elsewhere). So does a definition's (`told`), of its own table's things whichever
    rows are counted, where these lead to them. Of one a person chose from another counted
    table's rows, what is left from the first table these lead to is theirs. One that goes by a
    code the level reads beside it, which these rows reach too, is that code's: the name of what
    it names (_by_its_code), unless they come to that very row without it (_one_row)."""
    named = [j for i in via for j in snapshot.joins if j.id == i]
    start = named[0].child_table if named and named[0].id == via[0] else None
    if start is None or start == part or start not in counted:
        return via
    if told:
        led = (k for k, j in enumerate(named) if relationships(snapshot, part, j.child_table))
        return via[next(led, len(via)) :]
    ways = relationships(snapshot, start, table)
    apart = len(ways) != 1 or tuple(named) not in ways[0]
    theirs = _onward(snapshot, part, table, via) if apart else ()
    at = _by_its_code(snapshot, level, part, named) if len(named) == len(via) else None
    if at is None or _one_row(snapshot, part, table, theirs, via[at:]):
        return theirs
    return via[at:]


def _by_its_code(
    snapshot: KnowledgeSnapshot,
    level: QuerySpec | InnerQuery,
    part: str,
    named: Sequence[JoinKnowledge],
) -> int | None:
    """The last step of a path that goes by a column the level itself breaks its rows down by or
    keeps them by, read so far as the path goes to it: where the rows of `part` reach that column
    in one way, what the path leads to from there is of what they hold in it. None where it goes
    by none."""
    by = [d for d in level.dimensions if not (d.time_grain or d.rows_in or d.labels)]
    read = [(d.table, d.column, tuple(d.via)) for d in by]
    read += [(c.table, c.column, tuple(c.via)) for c in required(level.filters)]
    for k in reversed(range(len(named))):
        join, before = named[k], tuple(j.id for j in named[:k])
        code = next((child for child, _ in join.pairs), None) if len(join.pairs) == 1 else None
        held = any((join.child_table, code, way) in read for way in ((), before))
        theirs = (
            join.child_table == part or len(relationships(snapshot, part, join.child_table)) == 1
        )
        if held and theirs:
            return k
    return None


def _one_row(snapshot: KnowledgeSnapshot, part: str, table: str, *paths: Sequence[str]) -> bool:
    """Whether the rows of `part` come to one row of `table` by each of `paths`: by the same
    columns, whatever rows on the way only pass them on (_hops). By a parcel and the kind of its
    label, a label comes back to itself, and a scan that holds the parcel's number to the label
    that has it."""
    joins = {j.id: j for j in snapshot.joins}
    found: list[set[tuple[_Hop, ...]]] = []
    for path in paths:
        start = joins[path[0]].child_table if path else table
        ways = [((),)] if part == start else relationships(snapshot, part, start)
        rest = [joins[i] for i in path]
        found.append({_hops([*way, *rest]) for way in ways[0]} if len(ways) == 1 else set())
    return bool(set.intersection(*found))


# The table left and the one come to, by which columns of each, of the rows of which group.
_Hop = tuple[str, str, frozenset[tuple[str, str]], tuple[tuple[str, str], ...]]


def _hops(chain: Iterable[JoinKnowledge]) -> tuple[_Hop, ...]:
    """The columns a chain of joins goes by. A row come to and left by the same columns is passed
    over, as its own are the values of those it was come to by; so is the way back to a row."""
    hops: list[_Hop] = []
    for join in chain:
        start, pairs = join.child_table, {*join.pairs}
        if join.aligned_on:
            pairs.add(join.aligned_on)
        if hops and not hops[-1][3] and {c for c, _ in pairs} <= {p for _, p in hops[-1][2]}:
            start, _, before, _ = hops.pop()
            pairs = {(ours, theirs) for ours, at in before for on, theirs in pairs if at == on}
        if start != join.parent_table or any(ours != theirs for ours, theirs in pairs):
            of = tuple(sorted(join.parent_conditions))
            hops.append((start, join.parent_table, frozenset(pairs), of))
    return tuple(hops)


def _onward(
    snapshot: KnowledgeSnapshot, part: str, table: str, via: Sequence[str]
) -> Sequence[str]:
    """What is left of a path to a column of `table` from where the rows of `part` come on it: at
    their own table; else, unless the column is of theirs, at the first table that each of them
    belongs to a row of by one relationship, and not by way of the row of `table` they have
    themselves. Nothing where there is none."""
    starts = {j.id: j.child_table for j in snapshot.joins}
    on = [starts.get(i, "") for i in via]
    if part in on:
        return via[on.index(part) :]
    if part == table:
        return ()
    for k, start in enumerate(on):
        ways = relationships(snapshot, part, start)
        if len(ways) == 1 and any(
            all(j.parent_table != table for j in chain[:-1]) for chain in ways[0]
        ):
            return via[k:]
    return ()


def tables_counted(snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery) -> list[str]:
    """The tables whose rows the figures of a level count, those they are divided by with them."""
    counted: list[str | None] = []
    for m in level.measures:
        metric = _metric(snapshot, m.metric) if m.metric else None
        counted.append(metric.table if metric else m.table)
        if (below := _denominator(snapshot, m, metric)) is not None:
            counted.append(_metric(snapshot, below).table)
    return [t for t in dict.fromkeys(counted) if t]


def read_beside(
    snapshot: KnowledgeSnapshot,
    level: QuerySpec | InnerQuery,
    ref: Dimension | Condition | ColumnRef | Mapped,
    told: bool,
) -> list[tuple[str, ...]]:
    """The relationships that `ref`, a column a breakdown or a condition of `level` names a path
    for, is read by besides it: those of the rows of the other counted tables which that path says
    nothing of (_said_of) and which come to the column otherwise than by what is left of it. Not
    one a note tells of already (join.same_rows), nor of rows that are not asked for the column
    (_share_held_apart)."""
    tables = tables_counted(snapshot, level)
    found = []
    for part in tables:
        if _said_of(snapshot, level, part, tables, ref.table, ref.via, told):
            continue
        if (
            isinstance(level, QuerySpec)
            and isinstance(ref, Condition)
            and _share_held_apart(snapshot, level, part, ref)
        ):
            continue
        read = _read_as(snapshot, part, ref.table, ref.column)
        if read is None or read.table != ref.table:
            continue  # by a code of their own, or by an axis they share, of which a note tells
        path = join_path(snapshot, part, ref.table, via=read.via)
        way = tuple(j.id for j in path)
        if way != _as_named(snapshot, part, ref.table, ref.via) and all(
            j.evidence.one_of is None for j in path
        ):
            found.append(way)
    return found


def _as_named(
    snapshot: KnowledgeSnapshot, part: str, table: str, via: Sequence[str]
) -> tuple[str, ...]:
    """The whole path by which the rows of `part` would be read as `via` says, from their own
    table on; () where it says nothing of them, as of a column of their own table."""
    left = _onward(snapshot, part, table, via)
    start = next((j.child_table for j in snapshot.joins if left and j.id == left[0]), None)
    before = candidate_paths(snapshot, part, start) if start is not None else ()
    return (*before[0], *left) if before else ()


def _by_path(table: str, column: str, path: Sequence[BoundJoin]) -> _Found:
    followed = next((j.evidence.one_of for j in path if j.evidence.one_of is not None), None)
    return _Found(table, column, tuple(j.id for j in path), one_of=followed)


def _code_held(
    snapshot: KnowledgeSnapshot, path: Sequence[BoundJoin], key: str, asked: tuple[str, str]
) -> _Found | None:
    """The key of a thing as the row that names it holds it: a code the thing's table has no
    row of is that code still, as it is of the rows of the table that was `asked` by it. None
    where the row is of that table itself, names the thing in several ways that are one, or
    holds the code in a type the one asked for is not met with (derived._across)."""
    if not path or path[-1].evidence.one_of is not None:
        return None
    own = next((child for child, parent in path[-1].pairs if parent == key), None)
    if own is None or _kind(snapshot, path[-1].child, own) != _kind(snapshot, *asked):
        return None
    return _Found(path[-1].child, own)


def _kind(snapshot: KnowledgeSnapshot, table: str, column: str) -> str | None:
    """What a column's values are met as: the whole numbers of every width as one."""
    columns = _table(snapshot, table).columns
    found = next((sql_type(c.type) for c in columns if c.name == column), None)
    return "BIGINT" if found in _WHOLE else found


def _read_as(
    snapshot: KnowledgeSnapshot,
    part: str,
    table: str,
    column: str,
    via: Sequence[str] = (),
) -> _Found | None:
    """Where a part's table finds `table`.`column`: itself through its N:1 joins; the code
    its own rows name the same thing by (a row's game is the game: _code_held); or the other
    column of a shared axis the analysis measured, said so. None: nowhere."""
    if via:
        join_path(snapshot, part, table, via=via)
        return _Found(table, column, tuple(via))
    try:
        reached = _reaches(snapshot, part, table)
    except ResolveError as error:
        if error.code != "path.ambiguous":
            raise
        preserved = _identity_path(snapshot, part, table)
        if preserved is None:
            raise
        return _by_path(table, column, preserved)
    if reached:
        return _Found(table, column)
    mapped: list[_Found] = []
    held: list[_Found] = []
    for join in snapshot.joins:
        pairs = dict(join.pairs)
        if (
            join.child_table == table
            and _followed(join)
            and len(join.pairs) == 1
            and column in pairs
        ):
            # A dictionary group is part of the parent's identity. Reaching another
            # group in the same physical table does not make these keys interchangeable.
            routes = candidate_paths(
                snapshot, part, join.parent_table, parent_conditions=join.parent_conditions
            )
            if not routes:
                continue
            path = join_path(
                snapshot, part, join.parent_table, parent_conditions=join.parent_conditions
            )
            reading = _by_path(join.parent_table, pairs[column], path)
            if reading not in mapped:
                mapped.append(reading)
                own = _code_held(snapshot, path, pairs[column], (table, column))
                held.append(own or reading)
    if len(set(held)) == 1:
        return held[0]
    if len(mapped) > 1:
        joins = {join.id: join for join in snapshot.joins}
        raise ResolveError(
            "path.ambiguous",
            start=part,
            goal=table,
            start_label=table_label(snapshot, part),
            goal_label=table_label(snapshot, table),
            chains=", ".join(" → ".join(reading.via) for reading in mapped),
            routes=", ".join(
                route_text(snapshot, part, [joins[i] for i in reading.via if i in joins])
                for reading in mapped
            ),
            hint="",
        )
    found = [
        (axis, other)
        for axis in snapshot.shared_axes
        if (other := axis.side(table, column)) and _reaches(snapshot, part, other[0])
    ]
    if not found:
        return None
    axis, other = max(found, key=lambda f: (f[1][1] == column, f[0].overlap, f[0].shared))
    named = (_axis_named(snapshot, table, column), _axis_named(snapshot, *other))
    return _Found(*other, axis=(*named, axis.shared))


def _identity_path(
    snapshot: KnowledgeSnapshot, start: str, goal: str
) -> tuple[BoundJoin, ...] | None:
    """A cross-fact reference can retain an explicitly bound concept identity.

    Each equality must carry the source's bound identifier to the target's identity
    columns. Going through a different entity and then one of its attributes does
    not preserve that identifier. Two roles bound to the same concept still leave
    two paths, so neither is selected, unless they are one relationship (same_rows.py).
    """
    groups = relationships(snapshot, start, goal)
    if sum(len(group) for group in groups) >= _MOST_CHAINS:
        # A bounded candidate list cannot prove uniqueness: another identity-
        # preserving path may exist beyond the enumeration limit.
        return None
    preserved: dict[int, list[Chain]] = {}
    for concept in snapshot.concepts:
        if concept.problems:
            continue
        targets = [
            binding
            for binding in concept.bindings
            if binding.table == goal and binding.identity and binding.aligned
        ]
        sources = [
            binding for binding in concept.bindings if binding.table == start and binding.aligned
        ]
        for source in sources:
            for target in targets:
                if source.identity_scope != target.identity_scope or not source.columns:
                    continue
                for at, group in enumerate(groups):
                    kept = [path for path in group if _carries(path, source, target)]
                    if kept:
                        preserved.setdefault(at, []).extend(kept)
    if len(preserved) != 1:
        return None
    [(at, paths)] = preserved.items()
    return read_by(snapshot, groups[at], standing_for(snapshot, paths))


def _carries(path: Chain, source: ConceptBinding, target: ConceptBinding) -> bool:
    """Whether each equality of `path` carries the identifier on, from the source's columns
    to the target's."""
    columns = list(source.columns)
    for join in path:
        pairs = dict(join.pairs)
        if not all(column in pairs for column in columns):
            return False
        columns = [pairs[column] for column in columns]
    return columns == list(target.columns)


def _axis_named(snapshot: KnowledgeSnapshot, table: str, column: str) -> str:
    """`table.column` as a note names them: each by its label, a table's long label by its
    name (labels.table_label), never their ids."""
    found = next((c for c in snapshot.table(table).columns if c.name == column), None)
    return f"{table_label(snapshot, table)}.{found.label if found and found.label else column}"


def _asked_each(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Asked]:
    """The question's conditions. A tree that every row holds each condition of is read as those
    where one of them is a default filter's, which is not asked of every part."""

    def each(c: Condition | ConditionTree, at: SpecPath, told: bool) -> Iterator[Asked]:
        told = told or (isinstance(c, ConditionTree) and c.held is not None)
        if isinstance(c, ConditionTree) and any(
            defaulted_by(snapshot, spec, x) is not None for x in required([c])
        ):
            for k, inner in enumerate(c.all_of):
                yield from each(inner, f"{at}.all_of[{k}]", told)
        else:
            yield c, at, told

    return [x for i, c in enumerate(spec.filters) for x in each(c, f"filters[{i}]", False)]


def _holds_own_default(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    condition: Condition,
    found_in: Callable[[str, str, Sequence[str]], _Found | None],
) -> bool:
    """Whether `condition`, which a part cannot read, is a default filter's
    (scope.default_filter) whose term the part holds on a table of its own reach (`found_in`):
    the asker's scope split across the tables it refers to (a family's members, each with
    its own customer column), each part held to its own share of it. Any other condition
    out of reach is refused (across.unreachable), never dropped."""
    term = defaulted_by(snapshot, spec, condition)
    return term is not None and any(
        other is not condition
        and defaulted_by(snapshot, spec, other) == term
        and found_in(other.table, other.column, other.via) is not None
        for other in required(spec.filters)
    )


def _share_held_apart(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, table: str, condition: Condition
) -> bool:
    """Whether `condition` is a default filter's share on another table, of a term the
    part on `table` holds on its own rows: the asker's scope of this part is its own
    share, the other share is the other table's part's. Read through a join, it would
    keep only this part's rows linked to the other table's rows in scope, another
    population, and where the join meets none of the scope's rows the independent
    figures were refused as a whole (data.join_unmet_scope: one count per service of
    several services, each with its own customer column)."""
    if condition.table == table:
        return False
    term = defaulted_by(snapshot, spec, condition)
    return term is not None and any(
        other is not condition
        and other.table == table
        and defaulted_by(snapshot, spec, other) == term
        for other in required(spec.filters)
    )


def _counted_by(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, table: str, counted: list[str]
) -> bool:
    """Whether a part's rows are counted by the date the period is named on. One of a table
    that is counted too is that table's own, each other table counted by its own (D12): but the
    rows a way to it is named from by that of the row each belongs to, and so those of a table of
    no one date of its own (none, or several and none of them said) that belong to one of that
    table's in one way, by the only date said (definition table period.parent). One of no counted
    table is every part's."""
    on = spec.period.column if spec.period is not None else None
    if on is None or on.table == table or on.table not in counted:
        return True
    if dated_by(snapshot, on) == table:
        return True
    own, _ = time_of(spec, _table(snapshot, table), None)
    return own is None and len(relationships(snapshot, table, on.table)) == 1


def _part_spec(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    part: Part,
    figures: list[Placed],
    axes: list[tuple[str, str, int]],
    among: Collection[str],
    moved: Period | None = None,
) -> tuple[QuerySpec, list[SpecPath], dict[SpecPath, OneOf], Belonging | None]:
    """A part as a spec of its own: its measures, the breakdown read on its table (the
    trend along its own date), the conditions its rows reach, the period (named on
    another counted table's date: read on its own, _counted_by); what is made after the parts
    meet left out. `among`: the tables of every part. With each condition's place in the whole
    spec, by their places the breakdowns and conditions read by a relationship followed for
    several (_Found.one_of), and those that rows belonging to its own hold for them."""
    table, along, _ = part
    counted = _counted(snapshot, spec)
    own_dated = any(
        _metric(snapshot, f.measure.metric).time_column for f in figures if f.measure.metric
    )
    dimensions = []
    followed: dict[SpecPath, OneOf] = {}
    on = spec.period.column if spec.period is not None else None
    theirs = on is not None and dated_by(snapshot, on) == table

    def found_in(of: str, column: str, via: Sequence[str], told: bool = False) -> _Found | None:
        said = _said_of(snapshot, spec, table, among, of, via, told)
        return _read_as(snapshot, table, of, column, said)

    def unreachable(what: str) -> Unsupported:
        return Unsupported(
            _UNREACHABLE,
            what=what,
            table=table,
            table_label=snapshot.table(table).label or table,
        )

    def reached(found: _Found | None, what: str) -> _Found:
        if found is None:
            raise unreachable(what)
        if found.axis:
            axes.append(found.axis)
        return found

    def of_part[C: (ConditionTree, Labels)](said: C, at: SpecPath, told: bool = False) -> C:
        """A tree, or labels, each column they read as this part's rows find it. `told`: a
        definition's, as each part of a tree that one was placed at is."""
        picked_of = {x.table for x in one_rows(said)}

        def read(
            of: str, column: str, via: list[str], told: bool = told
        ) -> tuple[str, str, Sequence[str]]:
            found = reached(found_in(of, column, via, told), f"{of}.{column}")
            if found.one_of is not None:
                # Which of several one is followed for is said of a column's own condition.
                raise Unsupported("plan.unplanned", field=at)
            if found.table != of and of in picked_of:
                # Another table's rows of the same values are not the ones it is picked among.
                raise Unsupported("plan.unplanned", field=at)
            return found.table, found.column, found.via

        return with_columns(said, read, partial(read, told=True))

    for i, d in enumerate(spec.dimensions):
        if d.rows_in is not None:
            dimensions.append(d)  # each part ties its own rows to the subject
            continue
        if d.labels is not None:
            # A label of each part's own rows, by what its conditions find there.
            labels = of_part(d.labels, f"dimensions[{i}].labels", d.held is not None)
            dimensions.append(d.model_copy(update={"labels": labels}))
            continue
        timed = d.time_grain and d.column and d.table in counted and not d.via
        if along is not None and timed and d.column in _time_columns(_table(snapshot, d.table)):
            # Every time bucket of a counted table's date reads each part on its own
            # date: its metric's, the bucket's when of its table, else its time (D12).
            column = d.column if d.table == table and not own_dated else along
            dimensions.append(d.model_copy(update={"table": table, "column": column}))
            continue
        if timed and theirs and on is not None and (d.table, d.column) == (on.table, on.column):
            # The bucket of the date its rows are counted by: of the row each belongs to.
            dimensions.append(d.model_copy(update={"via": list(on.via)}))
            continue
        found = reached(found_in(d.table, d.column, d.via), d.label)
        if found.one_of is not None:
            followed[f"dimensions[{i}]"] = found.one_of
        dimensions.append(
            d.model_copy(
                update={"table": found.table, "column": found.column, "via": list(found.via)}
            )
        )
    filters: list[Condition | ConditionTree] = []
    paths = []
    # The conditions no row of the part holds, and what the first of them is refused as.
    elsewhere: list[Asked] = []
    refused: Unsupported | None = None
    for c, at, told in _asked_each(snapshot, spec):
        if isinstance(c, ConditionTree):
            read_so_far = len(axes)
            try:
                filters.append(of_part(c, at, told))
            except Unsupported as error:
                if error.code != _UNREACHABLE:
                    raise
                del axes[read_so_far:]
                elsewhere.append((c, at, told))
                refused = refused or error
                continue
            paths.append(at)
            continue
        if _share_held_apart(snapshot, spec, table, c):
            continue  # this part holds the asker's scope on its own rows
        read_as = found_in(c.table, c.column, c.via, told)
        if read_as is None and _holds_own_default(snapshot, spec, c, found_in):
            continue  # another table's share of the asker's scope: that table's part holds it
        if read_as is None:
            elsewhere.append((c, at, told))
            refused = refused or unreachable(f"{c.table}.{c.column}")
            continue
        found = reached(read_as, f"{c.table}.{c.column}")
        if found.one_of is not None:
            followed[at] = found.one_of
        filters.append(
            c.model_copy(
                update={"table": found.table, "column": found.column, "via": list(found.via)}
            )
        )
        paths.append(at)
    whose = None
    if refused is not None:
        whose = _belonging(snapshot, spec, table, among, elsewhere)
        if whose is None:
            raise refused
    period: Period | RelativePeriod | None = moved or spec.period
    if period is not None and not _counted_by(snapshot, spec, table, counted):
        period = period.model_copy(update={"column": None})
    elif period is not None and on is not None and on.via and on.table in counted and not theirs:
        # The way named is said of another table's rows.
        period = period.model_copy(update={"column": on.model_copy(update={"via": []})})
    asked = spec.model_copy(
        update={
            "measures": [f.measure for f in figures],
            "dimensions": dimensions,
            "filters": filters,
            "period": period,
            "top": None,
            "sort": None,
            "offset": 0,
            "top_per_group": None,
            "compare": [],
        }
    )
    return asked, paths, followed, whose


def _belonging(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table: str,
    among: Collection[str],
    asked: Sequence[Asked],
) -> Belonging | None:
    """The rows that hold the conditions no row of `table` does, each of them of one of its own
    (belonging.py): every column read from there as it is where that table is counted."""

    def found(of: str, name: Named, told: bool) -> _Found | None:
        there, column, via = name
        said = _said_of(snapshot, spec, of, among, there, via, told)
        try:
            return _read_as(snapshot, of, there, column, said)
        except ResolveError:
            return None  # in several ways, or by none that was named

    def holds(name: Named, told: bool) -> bool:
        return found(table, name, told) is not None

    def said_there(of: str, c: ConditionWritten, told: bool) -> ConditionWritten | None:
        def read(
            t: str, column: str, via: list[str], told: bool = told
        ) -> tuple[str, str, Sequence[str]]:
            at = found(of, (t, column, tuple(via)), told)
            if at is None or at.one_of is not None or at.axis is not None:
                raise LookupError(column)
            return at.table, at.column, at.via

        try:
            return with_columns(c, read, partial(read, told=True))
        except LookupError:
            return None

    return belonging(snapshot, spec, table, asked, holds, said_there)


def _met(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    placed: dict[Part, list[Placed]],
    counted: list[str],
    today: date,
    question: str | None,
) -> BoundSpec:
    """A spec whose figures are aggregated in several parts: each part bound as a spec of
    one table, the whole bound over them."""
    tables = [_table(snapshot, t) for t in counted]
    if len({t.source_id for t in tables}) > 1:
        raise Unsupported("across.sources", tables=", ".join(t.id for t in tables))
    axis = _axis_dimension(snapshot, spec, counted)
    axes: list[tuple[str, str, int]] = []
    parts = []
    read: set[SpecPath] = set()
    among = {table for table, _, _ in placed}
    reading = (spec, frozenset(counted))
    for key, figures in placed.items():
        shift = key[2]
        moved = _moved(snapshot, spec, tables, today, shift) if shift else None
        try:
            asked, paths, followed, whose = _part_spec(
                snapshot, spec, key, figures, axes, among, moved
            )
            read.update(paths)
            if (twice := in_spec(snapshot, asked)) is not None:
                # Two tables' codes of one thing asked to be two: of this part's rows, one column.
                raise Unsupported(SPEC_CODE, column=twice)
            found = _one(
                # The part's paths avoid the joins of the scope it holds, not another's.
                with_scope_orphans(snapshot, asked.defaulted, held_on(snapshot, asked)),
                asked,
                [key[0]],
                today,
                None if moved else question,
                figures,
                paths,
                reading,
                followed,
            )
            if whose is not None:
                read.update(at for at, _ in whose.conditions)
                found = with_belonging(snapshot, key[0], found, whose)
        except ResolveError as error:
            if error.code not in DATA_UNMET:
                raise
            # This part's rows are not linked as it asks, measured: its figures alone
            # are named so (query/part_unmet.py), the others still counted each on its own.
            raise PartUnmet(
                error.code, tuple(sorted({f.index for f in figures})), **error.params
            ) from error
        if shift:
            assert found.period is not None
            found = replace(found, period=replace(found.period, shift=shift))
        parts.append(found)
    whole = parts[0]
    measures: dict[int, BoundMeasure] = {}
    for p in parts:
        for m in p.measures:
            if m.name.endswith("_below"):
                continue
            measures[m.index] = replace(m, name="")
    for p in parts:
        for m in p.measures:
            if m.name.endswith("_below"):
                # The whole's figure is the ratio of the two sides.
                measures[m.index] = replace(measures[m.index], divided_by=replace(m, name=""))
    kinds = {i: figure_kind(m) for i, m in measures.items()}
    # The bucket before a figure of another part is the whole's to read (measure.decimals).
    _decimals_of_numbers(spec, {}, kinds)
    # The share of the asker's scope on a table read for a condition or a breakdown alone asks
    # nothing of parts that each hold one of their own (_share_held_apart).
    unread = tuple(f"{at}." for _, at, _ in _asked_each(snapshot, spec) if at not in read)
    period = _period(snapshot, spec, tables, today, question)
    ranked, shown_in = ranking(spec)
    dimensions = tuple(
        replace(d, column=bound_column(_table(snapshot, axis.table), axis.column))
        if axis is not None and d.index == spec.dimensions.index(axis)
        else d
        for d in whole.dimensions
    )
    return replace(
        whole,
        dimensions=dimensions,
        tables=tuple(bound_table(t) for t in tables),
        measures=tuple(measures[i] for i in sorted(measures)),
        period=period,
        rules=tuple(r for p in parts for r in p.rules),
        top=spec.top.n if spec.top else None,
        lowest=bool(spec.top and spec.top.lowest),
        offset=spec.offset,
        set_fields=frozenset(f for f in set_fields(spec) if not f.startswith(unread)),
        ranked=ranked,
        sort=shown_in,
        derived=_derived(spec, kinds),
        top_per_group=_top_per_group(spec),
        compare=_compare(spec, measures.values()),
        labels=group_labels(spec, kinds),
        parts=tuple(replace(p, roster=None) for p in parts),
        axes=tuple(dict.fromkeys(axes)),
        shares=_shares(snapshot, spec),
        roster=one_roster([p.roster for p in parts]),
    )


def _shares(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[tuple[str, ...], ...]:
    """The spec's conditions that are one default filter's shares (two or more tables it
    refers to, each its own column), as paths: one condition to the parts (I3)."""
    found: dict[str, list[str]] = {}
    for c, at, _ in _asked_each(snapshot, spec):
        if isinstance(c, Condition) and (term := defaulted_by(snapshot, spec, c)) is not None:
            found.setdefault(term, []).append(at)
    return tuple(tuple(paths) for paths in found.values() if len(paths) > 1)
