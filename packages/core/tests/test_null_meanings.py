"""What an empty value means, as the interpretation wrote it, a figure of its own
(knowledge/null_meanings.py; 2026-10-24 flights: "취소된 항공편" read by dep_time IS NULL
on some runs and asked back on another, the same knowledge). Synthetic tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.knowledge.null_meanings import with_null_readings
from core.query.plan import compile_plan
from core.query.spec import Measure, QuerySpec

TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("left_at", "bigint", "attribute"),
        column("came_at", "bigint", "attribute"),
    ],
    key_columns=["id"],
    key_verified=True,
)


def count(name, label, unknowns=(), description=""):
    return MetricKnowledge(
        id=f"d.trips.{name}",
        name=name,
        label=label,
        table="d.trips",
        aggregation="count",
        target_column=None,
        time_column=None,
        unknowns=list(unknowns),
        description=description,
    )


def test_an_empty_value_the_words_give_a_meaning_is_counted_as_that_figure():
    trips = count(
        "trips", "운행 건수", unknowns=["취소된 운행(left_at 없음)이 포함되는지는 확인되지 않았다."]
    )
    known = with_null_readings(snapshot([TRIPS], metrics=[trips]))
    [made] = known.metrics[1:]
    assert (made.label, made.synonyms) == ("취소된 운행 수", ["취소된 운행"])
    assert [(f.column, f.op) for f in made.filters] == [("left_at", "is null")]
    compiled = compile_plan(
        known, QuerySpec(answerable=True, measures=[Measure(metric=made.id, label="x")])
    )
    rows = {"d.trips": [("a", 900, 1000), ("b", None, None), ("c", 930, None)]}
    assert _ran(loaded(known, rows), compiled.sql) == [(1,)]
    # From the version kept, when this analysis's words say nothing; once only.
    plain = snapshot([TRIPS], metrics=[count("trips", "운행 건수")])
    assert len(with_null_readings(plain, snapshot([TRIPS], metrics=[trips])).metrics) == 2
    assert with_null_readings(known) == known


def test_no_figure_from_a_column_the_table_lacks_or_a_name_already_held():
    elsewhere = count("trips", "운행 건수", unknowns=["취소된 운행(dep_time 없음)"])
    assert len(with_null_readings(snapshot([TRIPS], metrics=[elsewhere])).metrics) == 1
    held = count("trips", "취소된 운행", description="취소된 운행(left_at 없음)의 수")
    assert len(with_null_readings(snapshot([TRIPS], metrics=[held])).metrics) == 1
