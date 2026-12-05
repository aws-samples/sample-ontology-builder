"""A funnel: BoundSpec -> LogicalPlan (COMPILER-DESIGN.md §2.3, funnel steps and rows, D7).

Each step table's rows are read once, as that table counts them (its rules, the
question's conditions and period), each row told apart; a step picks, per subject, the
first of its rows at or after the step before's moment that no earlier step took, and a
step repeating one before it (the same rows alike) strictly after it. A step written as
a day is reached on the day of the step before.
"""

from dataclasses import replace

from core.query.plan.bound import BoundColumn, BoundSpec
from core.query.plan.conditions import on_columns
from core.query.plan.nodes import (
    AnyInPeriod,
    Filter,
    Funnel,
    FunnelRows,
    FunnelStep,
    InPeriod,
    Output,
    Plan,
    Project,
    Sort,
    SortKey,
    TotalOrder,
)
from core.query.plan.single import rows_of


def _unique(columns: list[BoundColumn]) -> list[BoundColumn]:
    return list({c.name: c for c in columns}.values())


def plan_funnel(spec: BoundSpec) -> Plan:
    tables: list[FunnelRows] = []
    index: dict[str, int] = {}
    period = spec.period
    for t in spec.tables:
        read_by = [s for s in spec.steps if s.table.id == t.id]
        times = _unique([s.time for s in read_by])
        own = BoundSpec(
            tables=(t,),
            measures=(),
            dimensions=(),
            filters=tuple(
                (path, f)
                for path, f in spec.filters
                if on_columns([f], "funnel")[0].column.table.id == t.id
            ),
            period=replace(period, column=times[0]) if period is not None else None,
            rules=((t.id, spec.rules_of(t.id)),),
            top=None,
            lowest=False,
            offset=0,
            set_fields=frozenset(),
        )
        rows, _, _, partition_period = rows_of(own, [])
        if period is not None and not (partition_period and len(times) == 1):
            parts = tuple(InPeriod(c, period.start, period.end) for c in times)
            ranged: InPeriod | AnyInPeriod = parts[0] if len(parts) == 1 else AnyInPeriod(parts)
            rows = Filter(input=rows, predicate=ranged, scope="row", source=frozenset({"period"}))
        subjects = _unique([s.subject for s in read_by])
        read = _unique([*subjects, *times, *(p.column for s in read_by for p in s.filters)])
        # D7: rows of one moment by what the steps read of them, in the table's column
        # order: an answer of the columns it reads, never of another (a key included).
        apart = {subjects[0].name} if len(subjects) == 1 else set()
        known = {c.name: c for c in read if c.table.id == t.id and c.name not in apart}
        identity = tuple(known[c.name] for c in t.knowledge.columns if c.name in known)
        index[t.id] = len(tables)
        tables.append(
            FunnelRows(
                rows=rows,
                table=t,
                columns=tuple(read),
                identity=identity,
                apart=subjects[0] if len(subjects) == 1 else None,
            )
        )
    steps = tuple(
        FunnelStep(
            label=s.label,
            rows=index[s.table.id],
            subject=s.subject,
            time=s.time,
            filters=s.filters,
            period=InPeriod(s.time, period.start, period.end) if period is not None else None,
            again=s.again,
            source=frozenset({s.source}),
        )
        for s in spec.steps
    )
    funnel = Funnel(tables=tuple(tables), steps=steps, source=frozenset({"funnel"}))
    shown = Project(
        input=funnel,
        outputs=(
            Output(name="i", label="순서", sql_type="INTEGER", value="i", role="dimension"),
            Output(
                name="label",
                label="단계",
                sql_type="VARCHAR",
                value="label",
                role="dimension_label",
                of="i",
            ),
            Output(name="n", label="도달한 대상", sql_type="BIGINT", value="n", role="measure"),
            Output(
                name="share",
                label="첫 단계 대비",
                sql_type="DOUBLE",
                value="share",
                role="measure",
            ),
        ),
    )
    return Sort(input=shown, keys=TotalOrder((SortKey("i"),), ("i",)))
