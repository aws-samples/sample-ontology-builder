"""One measure of two sides (departure and arrival delay): a figure on one read on the
other where the knowledge compares it so, and a question naming no side asked which, in
one question with the thresholds (2026-10-25 flights v7: "지연된 항공편 비율" read as the
departure's, 0.3909, never asked). Synthetic tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.knowledge.thresholds import parallel, with_parallel_readings, with_threshold_readings
from core.query.metric_choice import threshold_choice
from core.query.spec import Measure, QuerySpec

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("out_late", "bigint", "measure", label="출발 지연"),
        column("in_late", "bigint", "measure", label="도착 지연"),
        column("air", "bigint", "measure", label="비행 시간"),
        column("far", "bigint", "measure", label="비행 거리"),
    ],
    key_columns=["id"],
    key_verified=True,
)


def count(name, label, *filters, over=None, unknowns=()):
    return MetricKnowledge(
        id=f"d.trips.{name}", name=name, label=label, table="d.trips", aggregation="count",
        target_column=None, filters=list(filters), time_column=None,
        divide_by=f"d.trips.{over}" if over else None, unknowns=list(unknowns),
    )  # fmt: skip


ALL = count("trips", "운행 건수")
OUT_RATE = count(
    "out_rate", "출발 지연 비율", Filter(column="out_late", op=">", value="0"), over="trips"
)
IN_COUNT = count(
    "in_late", "도착 지연 건수", Filter(column="in_late", op=">", value="0"),
    unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
)  # fmt: skip


def known():
    base = snapshot([TRIPS], metrics=[ALL, OUT_RATE, IN_COUNT])
    return with_threshold_readings(with_parallel_readings(base))


def test_parallel_columns_are_read_from_their_labels():
    assert parallel(TRIPS, "out_late", "in_late")
    assert not parallel(TRIPS, "air", "far")  # what they measure differs
    assert not parallel(TRIPS, "out_late", "air")


def test_a_figure_on_one_side_is_read_on_the_other_the_knowledge_compares_so():
    names = {m.name: m for m in known().metrics}
    made = names["out_rate_on_in_late"]
    assert made.label == "도착 지연 비율"
    assert [(f.column, f.op, f.value) for f in made.filters] == [("in_late", ">", "0")]
    assert "out_rate_on_in_late_at_15" in names and "out_rate_at_15" in names
    # No side the knowledge compares so: none.
    bare = snapshot([TRIPS], metrics=[ALL, OUT_RATE])
    assert with_parallel_readings(bare) == bare


def spec():
    return QuerySpec(answerable=True, measures=[Measure(metric=OUT_RATE.id, label="지연 비율")])


def test_a_question_naming_no_side_is_asked_once_with_the_readings():
    data = known()
    by = {m.id: m for m in data.metrics}
    _, asked = threshold_choice(data, spec(), "지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 4
    _, asked = threshold_choice(data, spec(), "출발 지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 2
    assert all("출발" in o.label for o in asked.options)
    out, asked = threshold_choice(data, spec(), "도착이 15분 넘게 지연된 운행 비율은?")
    assert asked is None and by[out.measures[0].metric].name == "out_rate_on_in_late_at_15"
    _, asked = threshold_choice(data, spec(), "15분 넘게 지연된 운행 비율은?")
    assert asked is not None and len(asked.options) == 2
