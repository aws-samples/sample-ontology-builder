"""Result checks preserve selected meanings without compiling fixture questions."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from sqlglot import exp

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.plan import PlanBug, PlanCompiled, _read_with, _taken, answer_rows
from core.query.plan.bound import (
    Additivity,
    BoundColumn,
    BoundDerived,
    BoundDimension,
    BoundPeriod,
    BoundSpec,
    BoundTable,
    TimedMeasure,
)
from core.query.plan.nodes import (
    MEMBERSHIP_UNCLASSIFIED,
    Aggregate,
    Coverage,
    GrainKey,
    Meet,
    MetFigure,
    Output,
    Project,
    Scan,
    SpineFigure,
    TimedAgg,
    TimeSpine,
    Window,
    WindowFigure,
    Within,
)

START, END = date(2026, 7, 1), date(2026, 7, 31)


def _table(name, columns, *, label=None, role="event"):
    partitions = ("day",) if role == "snapshot" else ()
    known = TableKnowledge(
        id=f"result_contracts.{name}",
        source_id="synthetic",
        database="result_contracts",
        name=name,
        label=label or name,
        role=role,
        columns=[
            ColumnKnowledge(
                name=column,
                type=kind,
                label=words,
                role="time" if kind == "date" else "other",
                partition_key=column in partitions,
            )
            for column, kind, words in columns
        ],
        temporal_partition_keys=list(partitions),
        latest_partition={column: str(END) for column in partitions},
        newest_date=str(END),
        earliest_date=str(START),
    )
    return BoundTable(
        known.id,
        known.database,
        known.name,
        known.role,
        known.label,
        partitions,
        tuple(known.latest_partition.items()),
        END,
        known,
        earliest=START,
    )


def _column(table, name):
    column = next(item for item in table.knowledge.columns if item.name == name)
    return BoundColumn(
        table,
        name,
        column.type,
        column.label,
        None,
        nullable=name not in table.partition_keys,
        partition_key=name in table.partition_keys,
    )


def _output(name, *, label=None, kind="BIGINT", role="measure"):
    return Output(name=name, label=label or name, sql_type=kind, value=name, role=role)


def _bound(tables, measures, *, dimensions=(), period=None, derived=(), parts=()):
    return BoundSpec(
        tables=tuple(tables),
        measures=tuple(measures),
        dimensions=dimensions,
        filters=(),
        period=period,
        rules=(),
        top=None,
        lowest=False,
        offset=0,
        set_fields=frozenset(),
        derived=derived,
        parts=parts,
    )


def test_only_the_selected_measure_consumes_time_sense():
    table = _table(
        "values",
        [("event_day", "date", "발생일"), ("amount", "bigint", "금액")],
    )
    day = _column(table, "event_day")
    measures = tuple(
        TimedMeasure(
            f"금액 {index}",
            "sum",
            _column(table, "amount"),
            (),
            table,
            day,
            Additivity("additive"),
            f"measures[{index}]",
            index=index,
        )
        for index in (0, 1)
    )
    # Event measures read "period"; binding retains the field path, not the enum value.
    bound = replace(
        _bound((table,), measures, period=BoundPeriod(START, END, None, END, END, column=day)),
        set_fields=frozenset({"time_sense"}),
    )
    changed = _read_with(bound, frozenset({1}))
    assert [measure.read_with for measure in changed.measures] == [(), ("time_sense",)]
    assert [measure.read_with for measure in bound.measures] == [(), ()]


def test_snapshot_averages_keep_their_operation_and_own_table():
    tables = tuple(
        _table(
            name,
            [("day", "date", "기준일"), ("amount", "bigint", "잔액")],
            label=f"{name} 잔액",
            role="snapshot",
        )
        for name in ("a", "b")
    )
    parts, measures, dimensions, figures = [], [], [], []
    for index, table in enumerate(tables):
        day = _column(table, "day")
        measure = TimedMeasure(
            table.label,
            "sum",
            _column(table, "amount"),
            (),
            table,
            day,
            Additivity("semi_additive", "day"),
            f"measures[{index}]",
            index=index,
        )
        dimension = BoundDimension(0, "기준일", day, "day", True, "dimensions[0]")
        parts.append(
            Project(
                input=Aggregate(
                    input=Scan(table=table, days=Within(START, END)),
                    grain=(
                        GrainKey(
                            name="d0",
                            label="기준일",
                            column=day,
                            grain="day",
                            dimension=0,
                        ),
                    ),
                    measures=(TimedAgg(name=f"m{index}", measure=measure, time_dim=day),),
                ),
                outputs=(
                    _output("d0", kind="DATE", role="dimension"),
                    _output(f"m{index}"),
                ),
            )
        )
        measures.append(measure)
        dimensions.append(dimension)
        figures.append(SpineFigure(f"m{index}", table.label, True, Coverage(taken=day), table))
    spine = TimeSpine(
        input=Meet(
            parts=tuple(parts),
            on=("d0",),
            axis="d0",
            figures=(MetFigure("m0", True), MetFigure("m1", True)),
        ),
        axis="d0",
        grain="day",
        start=START,
        end=END,
        groups=(),
        figures=tuple(figures),
    )
    derived = (
        BoundDerived(2, "a 이동평균", "moving_average", 0, None, None, 2, "measures[2]"),
        BoundDerived(3, "a 누적합", "running_total", 0, None, None, None, "measures[3]"),
        BoundDerived(4, "b 이동평균", "moving_average", 1, None, None, 3, "measures[4]"),
    )
    shown = Project(
        input=Window(
            input=spine,
            figures=(
                WindowFigure(name="m2", op="moving_average", of="m0", periods=2),
                WindowFigure(name="m3", op="running_total", of="m0"),
                WindowFigure(name="m4", op="moving_average", of="m1", periods=3),
            ),
        ),
        outputs=(
            _output("d0", kind="DATE", role="dimension"),
            *(
                _output(f"m{index}", kind="DOUBLE" if index in (2, 4) else "BIGINT")
                for index in range(5)
            ),
        ),
    )
    bound = _bound(
        tables,
        measures,
        dimensions=(dimensions[0],),
        period=BoundPeriod(START, END, None, END, END),
        derived=derived,
        parts=tuple(
            _bound((table,), (measure,), dimensions=(dimension,))
            for table, measure, dimension in zip(tables, measures, dimensions, strict=True)
        ),
    )
    snapshot = KnowledgeSnapshot(
        project_id="result-contracts",
        version=1,
        created_at=datetime(2026, 7, 31, tzinfo=UTC),
        analysis_runs=[],
        tables=[table.knowledge for table in tables],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    found = _taken(snapshot, bound, shown, spine)
    assert {item.table: item.averages for item in found} == {
        "a 잔액": ((3, "a 이동평균", 2),),
        "b 잔액": ((5, "b 이동평균", 3),),
    }


@pytest.mark.parametrize(
    ("bad_count", "actual_type"),
    [(True, "bool"), ("not-an-integer", None), (-1, None)],
)
def test_invalid_hidden_count_keeps_complete_type_diagnostics(bad_count, actual_type):
    compiled = PlanCompiled(
        sql=f'SELECT 3 AS facts, 0 AS "{MEMBERSHIP_UNCLASSIFIED}"',
        checked_sql="",
        explain="",
        explain_json={},
        head=(),
        notes=(),
        reads=frozenset(),
        base_table="",
        labels=("facts",),
        carried=(MEMBERSHIP_UNCLASSIFIED,),
    )
    with pytest.raises(PlanBug) as caught:
        answer_rows(compiled, [[3, bad_count]])
    assert caught.value.code == "bug.output_type"
    params = caught.value.params
    assert params["output"] == MEMBERSHIP_UNCLASSIFIED
    assert isinstance(params["declared"], str)
    assert exp.DataType.build(params["declared"], dialect="trino") == exp.DataType.build(
        "BIGINT", dialect="trino"
    )
    assert isinstance(params["lowered"], str) and params["lowered"].strip()
    if actual_type is not None:
        assert params["lowered"] == actual_type
