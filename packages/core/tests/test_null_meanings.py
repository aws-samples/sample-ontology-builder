"""What an empty value means, as the interpretation read it, a figure of its own
(knowledge/null_meanings.py; without it "취소된 항공편" was read by dep_time IS NULL on
some runs and asked back on another, the same knowledge). Synthetic tables only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.analysis.interpret import EmptyMeaning
from core.knowledge.model import MetricKnowledge
from core.knowledge.null_meanings import with_null_readings
from core.query.plan import compile_plan
from core.query.spec import Measure, QuerySpec

CANCELLED = EmptyMeaning(rows="취소된 운행", count_label="취소된 운행 수")


def trips(empty=None):
    return table(
        "d.trips",
        [
            column("id", "string", "identifier"),
            column("left_at", "bigint", "attribute", empty_means=empty),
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


def test_an_empty_value_the_analysis_gave_a_meaning_is_counted_as_that_figure():
    rides = count("trips", "운행 건수")
    known = with_null_readings(snapshot([trips(CANCELLED)], metrics=[rides]))
    [made] = known.metrics[1:]
    assert (made.label, made.synonyms) == ("취소된 운행 수", ["취소된 운행"])
    assert [(f.column, f.op) for f in made.filters] == [("left_at", "is null")]
    compiled = compile_plan(
        known, QuerySpec(answerable=True, measures=[Measure(metric=made.id, label="x")])
    )
    rows = {"d.trips": [("a", 900, 1000), ("b", None, None), ("c", 930, None)]}
    assert _ran(loaded(known, rows), compiled.sql) == [(1,)]
    # From the version kept, when this analysis says nothing; once only.
    plain = snapshot([trips()], metrics=[rides])
    assert (
        len(with_null_readings(plain, snapshot([trips(CANCELLED)], metrics=[rides])).metrics) == 2
    )
    assert with_null_readings(known) == known


def test_no_figure_without_a_reading_or_of_a_name_already_held():
    # The words of a metric's caveat are not read: only the analysis's reading counts.
    said = count("trips", "운행 건수", unknowns=["취소된 운행(left_at 없음)은 제외된다."])
    assert len(with_null_readings(snapshot([trips()], metrics=[said])).metrics) == 1
    held = count("trips", "취소된 운행")
    assert len(with_null_readings(snapshot([trips(CANCELLED)], metrics=[held])).metrics) == 1
