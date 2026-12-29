"""Answer notes retain coverage and population meaning across rendering."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.query.notes import note
from core.query.plan.bound import (
    Additivity,
    BoundCodeSet,
    BoundColumn,
    BoundDimension,
    BoundPeriod,
    BoundPredicate,
    BoundSpec,
    BoundTable,
    TimedMeasure,
)
from core.query.plan.nodes import (
    NOT_SNAPSHOT,
    Aggregate,
    Filter,
    GrainKey,
    InPeriod,
    Output,
    Project,
    Scan,
    SemiJoin,
    TimedAgg,
    Within,
)
from core.query.plan.render import Said, _one_cover, _population_notes, derive_notes

START, END = date(2026, 7, 1), date(2026, 7, 31)


def _table(name, columns, *, role="dimension", partitions=(), keys=(), newest=END):
    known = TableKnowledge(
        id=f"render.{name}",
        source_id="synthetic",
        database="render",
        name=name,
        label=name,
        role=role,
        columns=[
            ColumnKnowledge(
                name=column,
                type=kind,
                label=column,
                role="time" if kind == "date" else "other",
                partition_key=column in partitions,
            )
            for column, kind in columns
        ],
        temporal_partition_keys=list(partitions),
        latest_partition={key: str(newest) for key in partitions},
        key_columns=list(keys),
        key_verified=bool(keys),
        newest_date=str(newest),
        earliest_date=str(START),
    )
    return BoundTable(
        id=known.id,
        database=known.database,
        name=known.name,
        role=known.role,
        label=known.label,
        partition_keys=tuple(partitions),
        latest=tuple(known.latest_partition.items()),
        newest=newest,
        earliest=START,
        knowledge=known,
    )


def _column(table, name):
    known = next(column for column in table.knowledge.columns if column.name == name)
    return BoundColumn(
        table=table,
        name=name,
        type=known.type,
        label=known.label,
        form=None,
        nullable=name not in (*table.partition_keys, *table.knowledge.key_columns),
        partition_key=name in table.partition_keys,
    )


def _snapshot_plan(column, grain, *, newest=END, agg="sum"):
    table = _table(
        "balances",
        (
            ("snapshot_day", "date"),
            ("event_day", "date"),
            ("segment", "string"),
            ("balance", "bigint"),
        ),
        role="snapshot",
        partitions=("snapshot_day",),
        newest=newest,
    )
    day, grouped = _column(table, "snapshot_day"), _column(table, column)
    period = BoundPeriod(START, END, None, END, newest, column=day)
    measure = TimedMeasure(
        label="balance",
        agg=agg,
        target=_column(table, "balance") if agg != "count" else None,
        filters=(),
        table=table,
        time=day,
        additivity=Additivity("semi_additive", day.name),
        source="measures[0]",
    )
    plan = Project(
        input=Aggregate(
            input=Filter(
                input=Scan(table=table, days=Within(START, END)),
                predicate=InPeriod(day, START, END),
                scope="partition",
                source=frozenset({"period"}),
            ),
            grain=(
                GrainKey(
                    name="d0",
                    label=column,
                    column=grouped,
                    grain=grain,
                    dimension=0,
                    source=frozenset({"dimensions[0]"}),
                ),
            ),
            measures=(
                TimedAgg(
                    name="m0", measure=measure, time_dim=day, source=frozenset({"measures[0]"})
                ),
            ),
        ),
        outputs=(
            Output(
                name="d0",
                label=column,
                sql_type="DATE" if grouped.type == "date" else "VARCHAR",
                value="d0",
                role="dimension",
            ),
            Output(name="m0", label=measure.label, sql_type="BIGINT", value="m0", role="measure"),
        ),
    )
    bound = BoundSpec(
        tables=(table,),
        measures=(measure,),
        dimensions=(
            BoundDimension(
                0, column, grouped, grain, column == day.name and grain is not None, "dimensions[0]"
            ),
        ),
        filters=(),
        period=period,
        rules=(),
        top=None,
        lowest=False,
        offset=0,
        set_fields=frozenset({"period", "dimensions[0]", "measures[0]"}),
    )
    return plan, bound


def _population(newest=END):
    subjects = _table("subjects", (("entity_id", "string"),), keys=("entity_id",))
    table = _table(
        "events",
        (("entity_id", "string"), ("event_day", "date"), ("country", "string")),
        role="event",
        newest=newest,
    )
    day = _column(table, "event_day")
    return SemiJoin(
        other=Filter(
            input=Scan(table=table, days=NOT_SNAPSHOT),
            predicate=InPeriod(day, START, END),
            scope="row",
        ),
        table=table,
        subject=subjects,
        mine=(_column(subjects, "entity_id"),),
        theirs=(_column(table, "entity_id"),),
        present=True,
        use="rows",
        period=BoundPeriod(START, END, None, END, newest, column=day),
    )


@pytest.mark.parametrize(
    ("replacement", "keep_coverage"), [("absent", True), ("other_date", True), ("same_date", False)]
)
def test_coverage_warning_is_removed_only_when_a_matching_warning_replaces_it(
    replacement, keep_coverage
):
    newest = END - timedelta(days=2)
    plan, _ = _snapshot_plan("snapshot_day", "day", newest=newest)
    covered = note("period.covered_until", newest=str(newest), start=str(START), end=str(END))
    after = (
        []
        if replacement == "absent"
        else [
            note(
                "empty.after_newest",
                table="balances",
                newest=str(newest if replacement == "same_date" else newest - timedelta(days=1)),
            )
        ]
    )
    said = Said(head=[covered], notes=list(after))
    _one_cover(said, plan)
    assert (covered in said.head) is keep_coverage
    assert said.notes == after


@pytest.mark.parametrize("newest, incomplete", [(END, False), (END - timedelta(days=1), True)])
def test_population_coverage_reaching_the_period_end_is_complete(newest, incomplete):
    population = _population(newest)
    notes = _population_notes(population, [], None)
    partial = [item for item in notes if item.code == "rows_in.period_partial"]
    assert bool(partial) is incomplete
    if partial:
        assert partial[0].params["newest"] == str(newest)
        assert partial[0].params["end"] == str(END)


@pytest.mark.parametrize(
    ("column", "grain", "adds_days"),
    [("snapshot_day", "day", False), ("segment", None, True), ("event_day", "day", True)],
)
def test_snapshot_sum_warning_uses_its_own_day_not_any_local_or_dated_key(column, grain, adds_days):
    plan, bound = _snapshot_plan(column, grain)
    notes = derive_notes(plan, bound).notes
    assert ("period.snapshot" in {item.code for item in notes}) is adds_days


@pytest.mark.parametrize("agg", ["count", "count_distinct"])
def test_a_count_over_a_snapshot_s_days_adds_no_day_s_state_up(agg):
    """period.snapshot is a sum's (or another figure's of the rows' values) over several of
    a snapshot's days: a count of its rows, or of its distinct values, says none."""
    plan, bound = _snapshot_plan("segment", None, agg=agg)
    assert "period.snapshot" not in {item.code for item in derive_notes(plan, bound).notes}


def test_population_notes_join_each_condition_of_the_other_rows():
    population = _population()
    for column, op, value in (("country", "=", "KR"), ("entity_id", "!=", "x")):
        population = replace(
            population,
            other=Filter(
                input=population.other,
                predicate=BoundPredicate(_column(population.table, column), op, (value,)),
                scope="row",
            ),
        )
    [conditions] = [
        item.params["conditions"]
        for item in _population_notes(population, [], None)
        if item.code == "rows_in.conditions"
    ]
    assert conditions == "events.entity_id != x, events.country = KR"


def test_population_notes_preserve_the_referenced_code_set():
    population = _population()
    dictionary = _table("country_sets", (("set_id", "string"), ("code", "string")))
    codes = BoundCodeSet(
        id="render.country_sets#set_id=selected",
        dictionary=dictionary,
        code=_column(dictionary, "code"),
        key=((_column(dictionary, "set_id"), "selected"),),
        newest=(),
        rules=(),
        valid=None,
        day=None,
    )
    population = replace(
        population,
        other=Filter(
            input=population.other,
            predicate=BoundPredicate(_column(population.table, "country"), "in", (), codes),
            scope="row",
        ),
    )
    [conditions] = [
        item.params["conditions"]
        for item in _population_notes(population, [], None)
        if item.code == "rows_in.conditions"
    ]
    assert codes.id in conditions
