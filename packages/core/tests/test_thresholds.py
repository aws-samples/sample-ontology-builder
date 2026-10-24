"""A figure cut at a threshold its catalog does not state: its other readings beside it,
from the knowledge's own words and the literal one, a pair, and the question asked unless
the person's number says which (2026-10-23 flights: "지연된 항공편 비율" read at 0
minutes, where 15 reads otherwise). Synthetic tables only."""

import sys
from datetime import date
from pathlib import Path

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.definitions import threshold_pairs
from core.knowledge.model import DefinitionPair, MetricKnowledge
from core.knowledge.thresholds import with_threshold_readings
from core.query.answer import answer
from core.query.metric_choice import threshold_choice
from core.query.spec import Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, snapshot, table


def trips(source_description=""):
    return table(
        "d.trips",
        [
            column("id", "string", "identifier"),
            column(
                "late", "bigint", "measure", label="지연", source_description=source_description
            ),
            column("seats", "bigint", "attribute"),
        ],
        key_columns=["id"],
        key_verified=True,
    )


def count(name, label, *filters, unknowns=()):
    return MetricKnowledge(
        id=f"d.trips.{name}",
        name=name,
        label=label,
        table="d.trips",
        aggregation="count",
        target_column=None,
        filters=list(filters),
        time_column=None,
        unknowns=list(unknowns),
    )


ALL = count("trips", "운행 건수")
LATE = count(
    "late_trips",
    "지연 운행 건수",
    Filter(column="late", op=">", value="0"),
    unknowns=["지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다."],
)


def readings(*metrics, described=""):
    return with_threshold_readings(snapshot([trips(described)], metrics=[ALL, *metrics]))


def test_a_threshold_its_catalog_does_not_state_gets_its_other_readings():
    known = readings(LATE)
    [added] = [m for m in known.metrics if m.id not in {ALL.id, LATE.id}]
    assert [(f.column, f.op, f.value) for f in added.filters] == [("late", ">", "15")]
    assert added.label == "지연 운행 건수 (지연 > 15)" and "지연 운행 건수" in added.synonyms
    assert [(a.id, b.id) for a, b in threshold_pairs(known)] == [(LATE.id, added.id)]
    # Its words silent, a threshold not 0: the literal reading (the sign alone) beside it.
    ten = count("over_ten", "긴 지연 건수", Filter(column="late", op=">", value="10"))
    assert [
        m.filters[0].value for m in readings(ten).metrics if m.name.startswith("over_ten_at")
    ] == ["0"]
    # The catalog states its own number, or the column is no measure: as written. A
    # catalog stating another number gives that reading.
    assert len(readings(LATE, described="0분을 넘게 늦으면 지연").metrics) == 2
    stated = readings(ten, described="30분을 넘게 늦으면 지연").metrics
    assert [m.filters[0].value for m in stated if m.name.startswith("over_ten_at")] == ["30", "0"]
    big = count("big", "큰 운행", Filter(column="seats", op=">", value="1"))
    assert len(readings(big).metrics) == 2


def spec(m):
    return QuerySpec(
        answerable=True, measures=[Measure(metric=m.id, label="지연 비율", divide_by=ALL.id)]
    )


def by_threshold(sql: str) -> str:
    return "0.2" if "15" in sql else "0.4"


def test_the_person_s_number_picks_a_reading_else_the_question_is_asked():
    known = readings(LATE)
    fifteen = next(m for m in known.metrics if m.name == "late_trips_at_15")
    out, asked = threshold_choice(known, spec(LATE), "지연된 운행 비율은?")
    assert asked is not None and not out.answerable
    assert ["지연 > 0" in o.label for o in asked.options] == [True, False]
    assert ["지연 > 15" in o.label for o in asked.options] == [False, True]
    out, asked = threshold_choice(known, spec(LATE), "15분 넘게 지연된 운행 비율은?")
    assert asked is None and out.measures[0].metric == fifteen.id
    # A person's ruling on the pair reads theirs, the question saying no number.
    ruled = known.model_copy(
        update={
            "definition_pairs": [DefinitionPair(metrics=(LATE.id, fifteen.id), decided=fifteen.id)]
        }
    )
    out, asked = threshold_choice(ruled, spec(LATE), "지연된 운행 비율은?")
    assert asked is None and out.measures[0].metric == fifteen.id
    # On the answer path: asked back, not answered from the model's 0 (the readings
    # compared first give two figures).
    got = answer(
        "지연된 운행 비율은?", known, client=FakeModel(spec(LATE).model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [[by_threshold(a[1])]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "needs_clarification"


def test_a_number_picks_a_reading_only_said_as_the_measure_s_quantity():
    """A number of a date, a period or a count is no threshold: "7월" picks no 7 minutes,
    "15분 넘게" or "over 15 minutes" picks 15 (2026-10-24 review of 3d69e9376)."""
    seven = LATE.model_copy(
        update={"unknowns": ["지연의 기준(0분 초과 또는 7분 이상 등)은 확정되지 않았다."]}
    )
    known = readings(seven)
    at_seven = next(m for m in known.metrics if m.name == "late_trips_at_7")
    for question in (
        "7월 지연된 운행 비율은?",
        "2013년 지연 비율은?",
        "지연 상위 7개 노선 비율은?",
    ):
        out, asked = threshold_choice(known, spec(seven), question)
        assert asked is not None, question
    # The period the spec read from the question is no quantity either.
    from datetime import date as day

    from core.query.spec import Period

    july = spec(seven).model_copy(
        update={"period": Period(start=day(2026, 7, 1), end=day(2026, 7, 31), quote="7 월")}
    )
    assert threshold_choice(known, july, "7 월 지연 비율은?")[1] is not None
    for question in ("7분 넘게 지연된 운행 비율은?", "지연 7 초과 비율은?"):
        out, asked = threshold_choice(known, spec(seven), question)
        assert asked is None and out.measures[0].metric == at_seven.id, question
    # The column's unit as the knowledge writes it, in the question's language.
    timed = known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"unit": "minutes"}) if c.name == "late" else c
                            for c in t.columns
                        ]
                    }
                )
                for t in known.tables
            ]
        }
    )
    out, asked = threshold_choice(timed, spec(seven), "Share of trips late over 7 minutes?")
    assert asked is None and out.measures[0].metric == at_seven.id
    assert threshold_choice(timed, spec(seven), "Share late in the last 7 days?")[1] is not None


def test_a_published_threshold_metric_a_reanalysis_kept_is_read_at_its_readings_too():
    """2026-10-24 flights v4: a re-analysis that did not write the delay count again kept
    the published one (merge) and made none of its readings. Made from it as from a new one;
    none the published version holds already; a reading itself never read again."""
    fresh = snapshot([trips()], metrics=[ALL])
    published = snapshot([trips()], metrics=[ALL, LATE])
    assert len(with_threshold_readings(fresh).metrics) == 1
    [made] = with_threshold_readings(fresh, published).metrics[1:]
    assert made.name == "late_trips_at_15" and made.filters[0].value == "15"
    held = published.model_copy(update={"metrics": [ALL, LATE, made]})
    assert with_threshold_readings(fresh, held).metrics == [ALL]
    # Written again by this analysis: its own, read once.
    again = with_threshold_readings(snapshot([trips()], metrics=[ALL, LATE]), held)
    assert [m.name for m in again.metrics] == ["trips", "late_trips"]
    assert [
        m.name
        for m in with_threshold_readings(
            again.model_copy(update={"metrics": [ALL, LATE, made]})
        ).metrics
    ] == ["trips", "late_trips", "late_trips_at_15"]
