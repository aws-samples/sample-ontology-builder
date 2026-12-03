"""A sum of a measure over a count of the rows is their average, and a rate the spec
divides by its own denominator again is the rate ("항공사별 평균 출발 지연은?" and "풍속이
20 이상일 때 평균 출발 지연은?" are not asked which of the delays' average and their sum
per flight, one figure; "지연된 항공편 비율은?" is not answered one side at one threshold,
never asked). Synthetic tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.forms import asked_in
from core.knowledge.model import MetricKnowledge, NameCollision
from core.knowledge.name_collisions import name_collisions
from core.knowledge.namesakes import one_per_definition, per_row
from core.knowledge.thresholds import with_parallel_readings, with_threshold_readings
from core.query.answer import early_choice
from core.query.metric_choice import metric_choice, threshold_choice
from core.query.spec import Condition, Measure, QuerySpec

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("line", "string", "code", label="운영사"),
        column("out_late", "bigint", "measure", label="출발 지연"),
        column("in_late", "bigint", "measure", label="도착 지연"),
        column("wind", "double", "measure", label="풍속"),
    ],
    key_columns=["id"],
    key_verified=True,
)


def metric(name, label, aggregation, target=None, *filters, over=None, synonyms=(), unknowns=()):
    return MetricKnowledge(
        id=f"d.trips.{name}", name=name, label=label, table="d.trips", aggregation=aggregation,
        target_column=target, filters=list(filters), time_column=None, synonyms=list(synonyms),
        divide_by=f"d.trips.{over}" if over else None, unknowns=list(unknowns),
    )  # fmt: skip


ALL = metric("trips", "운행 건수", "count")
MEAN = metric("out_mean", "평균 출발 지연(건당)", "avg", "out_late", synonyms=["평균 출발 지연"])
PER = metric(
    "out_per", "운행당 평균 출발 지연", "sum", "out_late", over="trips", synonyms=["평균 출발 지연"]
)
LATE = Filter(column="out_late", op=">", value="0")
OUT_RATE = metric("out_rate", "출발 지연 비율", "count", None, LATE, over="trips")
IN_COUNT = metric(
    "in_late", "도착 지연 건수", "count", None, Filter(column="in_late", op=">", value="0"),
    unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
)  # fmt: skip


def known():
    # The collision as a publish before per_row stored it.
    base = snapshot(
        [TRIPS],
        metrics=[ALL, MEAN, PER, OUT_RATE, IN_COUNT],
        name_collisions=[NameCollision(word="평균 출발 지연", metrics=[MEAN.id, PER.id])],
    )
    return with_threshold_readings(with_parallel_readings(base))


def test_a_sum_over_the_rows_counted_is_their_average_one_figure():
    by = {m.id: m for m in [ALL, MEAN, PER]}
    assert per_row(PER, by, {TRIPS.id: TRIPS})
    # A condition on the sum, or a denominator saying every row, divides otherwise.
    assert not per_row(PER.model_copy(update={"filters": [LATE]}), by, {TRIPS.id: TRIPS})
    # Its definition read as every row's (MetricKnowledge.denominator_scope; 2026-12-03,
    # hardcoding audit A37: no longer its label's words).
    whole = ALL.model_copy(update={"label": "전체 운행 건수", "denominator_scope": "all_rows"})
    assert not per_row(PER, {**by, ALL.id: whole}, {TRIPS.id: TRIPS})
    fresh = snapshot([TRIPS], metrics=[ALL, MEAN, PER])
    assert "평균 출발 지연" not in [c.word for c in name_collisions(fresh)]
    assert [m.id for m in one_per_definition([ALL, MEAN, PER], [TRIPS])] == [ALL.id, MEAN.id]


def test_an_average_asked_with_no_threshold_is_never_asked_which():
    data = known()
    question = "운영사별 평균 출발 지연은?"
    assert early_choice(asked_in(data, question), question) is None
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=MEAN.id, label="평균 출발 지연")],
        dimensions=[{"table": "d.trips", "column": "line", "label": "운영사"}],
    )
    assert metric_choice(data, spec, question)[1] is None
    assert threshold_choice(data, spec, question)[1] is None


def test_a_quantity_said_of_another_measure_asks_nothing_of_the_average():
    data = known()
    question = "풍속이 20 이상일 때 평균 출발 지연은?"
    assert early_choice(asked_in(data, question), question) is None
    wind = Condition(table="d.trips", column="wind", op=">=", value="20")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=MEAN.id, label="평균 출발 지연")],
        filters=[wind],
    )
    assert metric_choice(data, spec, question)[1] is None
    out, asked = threshold_choice(data, spec, question)
    # 20 is the wind's: the delay read at no threshold, the condition as said.
    assert asked is None
    assert [m.metric for m in out.measures] == [MEAN.id] and out.filters == [wind]


def test_a_rate_divided_again_by_its_denominator_is_asked_its_side_and_threshold():
    """The rate published before its readings were made (no reading of its own), the
    spec reading it over its own denominator once more: the count's sides and readings."""
    out_count = metric(
        "out_late", "출발 지연 건수", "count", None, LATE,
        unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
    )  # fmt: skip
    counted = with_threshold_readings(snapshot([TRIPS], metrics=[ALL, out_count, IN_COUNT]))
    data = counted.model_copy(update={"metrics": [*counted.metrics, OUT_RATE]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=OUT_RATE.id, label="지연 비율", divide_by=ALL.id)],
    )
    out, asked = threshold_choice(data, spec, "지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 4
    assert out.measures[0].divide_by == ALL.id
