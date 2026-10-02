"""Figures kept in different tables, met on their breakdown (drill-across).

Revenue sits with purchases and spend with campaigns: each is computed over its own
table, grouped by the question's breakdown, and the groups are joined on it. A
breakdown reaches each table through the joins (a game, through game_id), or reads as
another column of the same values (a campaign's channel, a player's acquisition
channel: a shared axis the analysis measured). A ratio divides a figure of one table by
a figure of another. Where a breakdown or a filter reaches one table and not the other,
nothing is guessed: it says so.

Figures of one table counted by different dates (the amount ordered, the orders shipped)
along a trend over one of its dates are parts too: each is bucketed by its own date, and
the parts meet on the bucket.
"""

from sqlglot import exp

from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from knoria_core.knowledge.row_identity import met_on_who
from knoria_core.query.compiler.empty import (
    ADDING,
    Covered,
    absent,
    dated,
    marked,
    period_covered,
    when_empty,
)
from knoria_core.query.compiler.knowledge import (
    column_label,
    denominator,
    denominator_metric,
    labelled,
    measure_tables,
    metric_of,
    named_period,
    own_trend_date,
    period_column,
    reaches,
    table_label,
)
from knoria_core.query.compiler.meet import meet, merged
from knoria_core.query.compiler.order import finished
from knoria_core.query.compiler.result import Compiled, CompileError, distinct_points
from knoria_core.query.compiler.single import OneTable, ratio
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Condition, Dimension, Measure, QuerySpec
from knoria_core.sqltree import Names, aliased, all_of, fragment
from knoria_core.sqltree import column as col


def _read_as(
    snapshot: KnowledgeSnapshot, part: str, table: str, column: str, notes: list[Note]
) -> tuple[str, str] | None:
    """Where the part's table finds (table, column): itself through its joins, or the
    other column of a shared axis it reaches."""
    if reaches(snapshot, part, table):
        return table, column
    # A key pointing at a parent is the parent's own axis (a purchase's game is the game):
    # a table reaching that parent reads it there.
    for join in snapshot.joins:
        pairs = dict(join.pairs)
        one_key = len(join.pairs) == 1 and column in pairs
        if join.child_table == table and one_key and reaches(snapshot, part, join.parent_table):
            return join.parent_table, pairs[column]
    # The likeliest reading first: the same column name, then the most values in common.
    found = [
        (axis, other)
        for axis in snapshot.shared_axes
        if (other := axis.side(table, column)) and reaches(snapshot, part, other[0])
    ]
    if not found:
        return None
    axis, other = max(found, key=lambda f: (f[1][1] == column, f[0].overlap, f[0].shared))
    notes.append(
        note(
            "across.axis",
            a=column_label(snapshot, table, column),
            b=column_label(snapshot, *other),
            n=axis.shared,
        )
    )
    return other


# Where figures are aggregated: a table, and the date of it they are bucketed by when the
# question's trend is not read on them as it is asked (None: as asked).
Part = tuple[str, str | None]


def part_of(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table: str,
    metric: MetricKnowledge | None,
    tables: list[str],
) -> Part:
    """A trend over another date of the figure's table is read along its own date; beside
    other tables' figures (`tables`), a trend over a table it does not reach along the
    date its period is counted by."""
    own = own_trend_date(snapshot.table(table), metric, spec)
    if own:
        return table, own
    apart = len(tables) > 1 and any(
        d.time_grain
        and not d.rows_in
        and d.table != table
        and _read_as(snapshot, table, d.table, d.column, []) is None
        for d in spec.dimensions
    )
    if apart:
        return table, period_column(snapshot, snapshot.table(table), metric, spec)
    return table, None


def part_column(
    snapshot: KnowledgeSnapshot, key: Part, dimension: Dimension, notes: list[Note]
) -> tuple[str, str] | None:
    """Where the part reads a dimension: through its joins or a shared axis, and a trend
    over time along the part's own date when it is read on one (a trend over another
    date of its table, or over a table it does not reach)."""
    part, date = key
    found = _read_as(snapshot, part, dimension.table, dimension.column, notes)
    if date and dimension.time_grain and (found is None or dimension.table == part):
        return part, date
    return found


def read_along(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    table: str,
    metric: MetricKnowledge | None,
    dimension: Dimension,
) -> Dimension:
    """The dimension as the part of a figure of `table` reads it."""
    key = part_of(snapshot, spec, table, metric, measure_tables(snapshot, spec))
    found = part_column(snapshot, key, dimension, [])
    if found is None:
        return dimension
    return dimension.model_copy(update={"table": found[0], "column": found[1]})


def below_part(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    key: Part,
    metric: MetricKnowledge | None,
    below: MetricKnowledge,
    tables: list[str],
) -> Part:
    """Where a ratio's denominator is aggregated: its own part, and apart from the
    numerator's when the question's period counts the two by different dates of one
    table (orders placed in July over orders shipped in July)."""
    found = part_of(snapshot, spec, below.table, below, tables)
    if found != key or spec.period is None:
        return found
    table = snapshot.table(below.table)
    mine, theirs = (period_column(snapshot, table, m, spec) for m in (metric, below))
    return (below.table, theirs) if theirs and theirs != mine else found


def measure_parts(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Part]:
    """The parts the measures are aggregated in, a ratio's denominator apart when it is
    of another part, in order."""
    tables = measure_tables(snapshot, spec)
    named_period(snapshot, spec, tables)
    parts: list[Part] = []
    for measure in spec.measures:
        if measure.derive is not None:
            continue
        metric = metric_of(snapshot, measure)
        table = metric.table if metric else measure.table
        assert table is not None
        key = part_of(snapshot, spec, table, metric, tables)
        parts.append(key)
        below_metric = denominator_metric(snapshot, measure, metric)
        if below_metric is not None:
            parts.append(below_part(snapshot, spec, key, metric, below_metric, tables))
    return list(dict.fromkeys(parts))


def across_query(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    keys: list[Part],
    names: Names,
    *,
    whole: bool = True,
    inner: bool = False,
) -> tuple[exp.Select, Compiled]:
    """The query over the parts, and what it says (its sql left empty). `whole`: ranked
    and limited; otherwise left for a comparison around it to do."""
    tables = list(dict.fromkeys(t for t, _ in keys))
    if len({snapshot.table(t).source_id for t in tables}) > 1:
        raise CompileError("서로 다른 소스의 테이블은 한 질문에서 함께 계산하지 않습니다.")
    if (who := met_on_who(snapshot, spec.dimensions)) is not None:
        raise CompileError(
            f"[meet.row_identity] {who}: 이 컬럼은 행마다 다른 식별자(값이 비면 다른 컬럼)로 "
            "누구인지 말해서, 다른 표의 수치와 이 컬럼의 값으로 맞출 수 없습니다. "
            "한 표의 수치로 나눠 물어 주세요."
        )
    notes: list[Note] = []

    # Each measure goes to its part; a ratio across parts is split into its two sides.
    parts: dict[Part, list[Measure]] = {key: [] for key in keys}
    # The measures of each part whose denominator is another part's: divided by the whole.
    divided: dict[Part, set[int]] = {key: set() for key in keys}

    def add(key: Part, measure: Measure) -> tuple[Part, int]:
        parts[key].append(measure)
        return key, len(parts[key]) - 1

    outputs: list[tuple[tuple[Part, int], tuple[Part, int] | None]] = []
    for measure in spec.measures:
        metric = metric_of(snapshot, measure)
        table = metric.table if metric else measure.table
        assert table is not None
        key = part_of(snapshot, spec, table, metric, tables)
        below = denominator_metric(snapshot, measure, metric)
        below_key = below_part(snapshot, spec, key, metric, below, tables) if below else None
        if below and below_key != key:
            numerator = add(key, measure.model_copy(update={"divide_by": None}))
            divided[key].add(numerator[1])
            outputs.append((numerator, add(below_key, Measure(metric=below.id, label=below.label))))
        else:
            outputs.append((add(key, measure), None))

    built: dict[Part, tuple[exp.Select, OneTable]] = {}
    for (part, date), measures in parts.items():
        dimensions: list[Dimension] = []
        for dimension in spec.dimensions:
            if dimension.rows_in:
                dimensions.append(dimension)  # each part finds its own subject's rows
                continue
            found = part_column(snapshot, (part, date), dimension, notes)
            if found == (part, date) and dimension.table == part and dimension.column != date:
                # A trend over another date of the same table read along the part's own
                # says so (another table's reads its own anyway).
                notes.extend(
                    note(
                        "measure.bucket_on",
                        measure=m.label,
                        dimension=dimension.label,
                        column=labelled(snapshot, part, date),
                    )
                    for m in measures
                )
            if found is None:
                raise CompileError(
                    f"{table_label(snapshot, part)}의 수치를 {dimension.label}(으)로 나눌 방법이 "
                    "없습니다: 이어지는 조인도, 같은 값을 가진 컬럼도 없습니다."
                )
            dimensions.append(dimension.model_copy(update={"table": found[0], "column": found[1]}))
        filters: list[Condition] = []
        for c in spec.filters:
            found = _read_as(snapshot, part, c.table, c.column, notes)
            if found is None:
                raise CompileError(
                    f"{column_label(snapshot, c.table, c.column)} 조건을 "
                    f"{table_label(snapshot, part)}에 걸 방법이 없습니다."
                )
            filters.append(c.model_copy(update={"table": found[0], "column": found[1]}))
        # A period relative to each row (within 90 days of signup) bounds every figure the
        # question asks: one whose rows do not hold its date is not counted without it. A
        # figure of its own window (a cohort's purchases beside its size) says so itself.
        for w in spec.windows:
            if not reaches(snapshot, part, w.column.table):
                raise CompileError(
                    f"질문의 창({column_label(snapshot, w.column.table, w.column.column)})은 "
                    f"모든 수치에 걸리는데 {table_label(snapshot, part)}의 행은 그 날짜에 "
                    "닿지 않습니다. 창은 그 날짜를 가진 측정값의 window에 적고, 창 없이 셀 "
                    "수치(전체 대상 수 같은)는 그대로 두세요."
                )
        windows = spec.windows
        side = spec.model_copy(
            update={
                "measures": measures,
                "dimensions": dimensions,
                "filters": filters,
                "windows": windows,
            }
        )
        table = OneTable(
            snapshot,
            side,
            part,
            names,
            part=True,
            divided=divided[(part, date)],
            question=spec,
            inner=inner,
        )
        built[(part, date)] = (table.build(), table)
        notes.extend(n for n in table.notes if n not in notes)

    aliases = {part: names("p") for part in built}
    order = list(built)
    count = len(spec.dimensions)
    # Each part's groups marked, a group one part lacks told from its figure unknown.
    query = meet(
        [(aliases[p], marked(built[p][0]) if count else built[p][0]) for p in order], count
    )
    everyone = [aliases[p] for p in order]
    select: list[exp.Expression] = []
    code_columns: dict[str, str] = {}
    name_columns: dict[str, str] = {}
    for i in range(count):
        d = f"d{i}"
        # Shown as its column's type: a level is a number, never '10' before '9' (B2).
        typed = not spec.dimensions[i].time_grain
        select.append(aliased(merged(d, everyone, len(order), typed), d))
        named = [aliases[p] for p in order if d in built[p][1].name_columns]
        if named:
            select.append(aliased(merged(f"{d}_name", named, len(order), True), f"{d}_name"))
            name_columns[d] = next(
                built[p][1].name_columns[d] for p in order if d in built[p][1].name_columns
            )
            continue
        coded = next(
            (built[p][1].code_columns[d] for p in order if d in built[p][1].code_columns), None
        )
        if coded:
            code_columns[d] = coded
    dimension_columns = len(select)
    time_at = [i for i, d in enumerate(spec.dimensions) if d.time_grain]
    # The time axis the parts' periods are covered along: the first bucket of a counted
    # table's time column, not a parent's date bucketed before it (a signup month).
    axis = next(
        (
            i
            for i in time_at
            if spec.dimensions[i].table in tables
            and any(
                c.name == spec.dimensions[i].column and c.role == "time"
                for c in snapshot.table(spec.dimensions[i].table).columns
            )
        ),
        None,
    )
    grain = spec.dimensions[axis].time_grain if axis is not None else None
    covered = (
        Covered(snapshot, names, grain, spec.period, beside=frozenset(tables)) if grain else None
    )

    def figure(at: tuple[Part, int]) -> exp.Expression:
        value = col(aliases[at[0]], f"m{at[1]}")
        if not count:
            return value  # each part is one row, its own total
        # A group a part has no rows of counts none of them where its data covers it.
        measure = parts[at[0]][at[1]]
        metric = metric_of(snapshot, measure)
        aggregation = metric.aggregation if metric else measure.aggregation
        a_ratio = denominator(measure, metric) is not None and at[1] not in divided[at[0]]
        adds = aggregation in ADDING and not a_ratio
        if not period_covered(snapshot, at[0][0], spec.period):
            return when_empty(value, adds, exp.false(), absent(aliases[at[0]]))
        # A row of no period (no date) is in no period the data covers.
        buckets = [(spec.dimensions[i], merged(f"d{i}", everyone, len(order))) for i in time_at]
        known = [dated(snapshot, set(tables), buckets)]
        if covered is not None and axis is not None:
            along = built[at[0]][1].spec.dimensions[axis]
            bucket = fragment(
                "try(date(substr(CAST(:r AS VARCHAR), 1, 10)))",
                r=merged(f"d{axis}", everyone, len(order)),
            )
            known.append(exp.not_(exp.Is(this=bucket, expression=exp.Null())))
            known.append(covered.of(at[0][0], along, bucket))
        return when_empty(
            value, adds, all_of([k for k in known if k is not None]), absent(aliases[at[0]])
        )

    for index, (value, below) in enumerate(outputs):
        above = figure(value)
        expression = ratio(above, figure(below)) if below else above
        select.append(aliased(expression, f"m{index}"))
    if covered is not None:
        query = covered.join(query)
        notes.extend(n for n in covered.notes if n not in notes)
    query = query.select(*select)
    if whole:
        query = finished(
            query,
            spec,
            names,
            rank=dimension_columns + 1 if count else None,
            time=(
                1 + sum(2 if f"d{i}" in name_columns else 1 for i in range(time_at[0]))
                if time_at
                else None
            ),
        )
    if len(tables) > 1:
        notes.insert(
            0,
            note(
                "across.met" if covered is None else "across.met_along",
                tables=", ".join(table_label(snapshot, t) for t in tables),
                breakdown=", ".join(d.label for d in spec.dimensions) or note("all"),
            ),
        )
    return query, Compiled(
        sql="",
        base_table=order[0][0],
        notes=notes,
        code_columns=code_columns,
        name_columns=name_columns,
        points=distinct_points(p for _, table in built.values() for p in table.points),
    )
