"""A figure cut at a threshold its catalog does not state: its other readings beside it,
from the knowledge's own words and the literal one, a pair, and the question asked unless
the person's number says which ("지연된 항공편 비율" read at 0 minutes, where 15 reads
otherwise). Synthetic tables only."""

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
from core.query.spec import Measure, QuerySpec, Stated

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


def said(value, op, quote, of="figure"):
    """A number the intent read the question comparing the measure's column with."""
    return Stated(kind="number", value=value, op=op, quote=quote, of=of)


def numbered(written: QuerySpec, *numbers: Stated) -> QuerySpec:
    """`written` with `numbers` listed (QuerySpec.stated) as its first measure's, by their
    places (Measure.stated)."""
    first, *rest = written.measures
    places = list(range(len(numbers)))
    return written.model_copy(
        update={
            "stated": list(numbers),
            "measures": [first.model_copy(update={"stated": places}), *rest],
        }
    )


def spec(m, *quantities):
    return numbered(
        QuerySpec(
            answerable=True,
            measures=[Measure(metric=m.id, label="지연 비율", divide_by=ALL.id)],
        ),
        *quantities,
    )


def by_threshold(sql: str) -> str:
    return "0.2" if "15" in sql else "0.4"


def test_the_person_s_number_picks_a_reading_else_the_question_is_asked():
    known = readings(LATE)
    fifteen = next(m for m in known.metrics if m.name == "late_trips_at_15")
    out, asked = threshold_choice(known, spec(LATE), "지연된 운행 비율은?")
    assert asked is not None and not out.answerable
    assert [o.label for o in asked.options] == ["지연 0 초과 비율", "지연 15 초과 비율"]
    out, asked = threshold_choice(
        known, spec(LATE, said(15, ">", "15분 넘게")), "15분 넘게 지연된 운행 비율은?"
    )
    assert asked is None and out.measures[0].metric == fifteen.id
    # A number quoted from words the question does not hold is none of its own.
    assert threshold_choice(known, spec(LATE, said(15, ">", "15분 넘게")), "지연 비율은?")[1]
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
    "15분 넘게" or "over 15 minutes" picks 15. Which a number is, the intent reads (a date's
    is no quantity it writes, QuerySpec.stated); a quantity whose quote holds no such
    number is none."""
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
    # A quote not holding the number it says is no quantity.
    assert threshold_choice(known, spec(seven, said(7, ">", "지연")), "7월 지연 비율은?")[1]
    for question, quote in (
        ("7분 넘게 지연된 운행 비율은?", "7분 넘게"),
        ("지연 7 초과 비율은?", "7 초과"),
    ):
        out, asked = threshold_choice(known, spec(seven, said(7, ">", quote)), question)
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
    out, asked = threshold_choice(
        timed, spec(seven, said(7, ">", "over 7 minutes")), "Share of trips late over 7 minutes?"
    )
    assert asked is None and out.measures[0].metric == at_seven.id
    assert threshold_choice(timed, spec(seven), "Share late in the last 7 days?")[1] is not None


def test_a_published_threshold_metric_a_reanalysis_kept_is_read_at_its_readings_too():
    """A re-analysis that does not write the delay count again keeps the published one
    (merge), and its readings are made from it as from a new one;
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


DELAYS = {"d.trips": [("a", 0, 1), ("b", 5, 1), ("c", 15, 1), ("d", 30, 1)]}


def ran(known, spec_, question):
    from test_query_semantics import _ran, loaded

    from core.query.plan import compile_plan

    compiled = compile_plan(known, spec_, question=question)
    [[value]] = _ran(loaded(known, DELAYS), compiled.sql)
    return value


def test_a_reading_picked_by_a_quantity_keeps_the_question_s_own_comparison():
    """The words "15분 이상" (>= 15) are not the "> 15" reading (50%, not 25%). Readings are
    values: a plan comparing the column itself is as written; a quantity said with another
    comparison than a reading's keeps the question's beside the metric."""
    from core.query.spec import Condition

    known = readings(LATE)
    question = "15분 이상 지연된 운행 비율은?"
    stated = spec(LATE).model_copy(
        update={
            "measures": [
                spec(LATE)
                .measures[0]
                .model_copy(
                    update={
                        "filters": [Condition(table="d.trips", column="late", op=">=", value="15")]
                    }
                )
            ]
        }
    )
    out, asked = threshold_choice(known, stated, question)
    assert asked is None and out == stated
    assert ran(known, out, question) == 0.5
    out, asked = threshold_choice(known, spec(LATE, said(15, ">=", "15분 이상")), question)
    assert asked is None and out.measures[0].metric == LATE.id
    assert [(c.column, c.op, c.value) for c in out.measures[0].filters] == [("late", ">=", "15")]
    assert ran(known, out, question) == 0.5
    # "15분 넘게" is the "> 15" reading itself.
    out, _ = threshold_choice(
        known, spec(LATE, said(15, ">", "15분 넘게")), "15분 넘게 지연된 운행 비율은?"
    )
    assert out.measures[0].metric.endswith("late_trips_at_15") and ran(known, out, "") == 0.25


def test_the_metric_a_measure_divides_by_is_read_at_the_said_threshold_too():
    """A denominator at the model's 0 where the question says 15."""
    known = readings(LATE)
    over = numbered(
        QuerySpec(
            answerable=True,
            measures=[Measure(metric=ALL.id, label="비", divide_by=LATE.id)],
        ),
        said(15, ">", "15분 넘게", "denominator"),
    )
    out, asked = threshold_choice(
        known, over, "전체 운행 수를 15분 넘게 지연된 운행 수로 나눈 비율은?"
    )
    assert asked is None and out.measures[0].divide_by.endswith("late_trips_at_15")
    assert out.measures[0].metric == ALL.id


def test_each_side_of_a_share_reads_the_quantity_said_of_it():
    """The words "15분 초과 … 수를 0분 초과 … 수로 나눈" are not 15 on both sides (1/3, not 1). A
    quantity is the side's it qualifies; never carried to the other."""
    known = readings(LATE)
    fifteen = next(m for m in known.metrics if m.name == "late_trips_at_15")
    question = "15분 초과 지연된 운행 수를 0분 초과 지연된 운행 수로 나눈 비율은?"
    # The intent read which side each number is of ("…로 나눈": the denominator's).
    sides = [said(15, ">", "15분 초과"), said(0, ">", "0분 초과", "denominator")]
    share = numbered(
        QuerySpec(
            answerable=True,
            measures=[Measure(metric=fifteen.id, label="비율", divide_by=LATE.id)],
        ),
        *sides,
    )
    out, asked = threshold_choice(known, share, question)
    assert asked is None and out == share
    assert round(ran(known, out, question), 4) == round(1 / 3, 4)
    # The model's 0 on the numerator: the numerator alone read at 15.
    wrong = share.model_copy(
        update={
            "measures": [Measure(metric=LATE.id, label="비율", divide_by=LATE.id, stated=[0, 1])]
        }
    )
    out, asked = threshold_choice(known, wrong, question)
    assert asked is None
    assert (out.measures[0].metric, out.measures[0].divide_by) == (fifteen.id, LATE.id)
    # "0분 넘게 지연된 운행 중 15분 넘게": the 0 is the denominator's, by its "중".
    among = [said(0, ">", "0분 넘게", "denominator"), said(15, ">", "15분 넘게")]
    wrong = numbered(wrong, *among)
    out, _ = threshold_choice(known, wrong, "0분 넘게 지연된 운행 중 15분 넘게 지연된 비율은?")
    assert (out.measures[0].metric, out.measures[0].divide_by) == (fifteen.id, LATE.id)
    # Two numbers said of one side: asked.
    plain = spec(LATE, said(0, ">", "0분이나"), said(15, ">", "15분 넘게"))
    assert threshold_choice(known, plain, "0분이나 15분 넘게 지연된 비율은?")[1] is not None


def test_a_column_s_readings_are_every_figure_s_comparing_it():
    """A new rate at 0, beside a count of the same column at 15, gets a 15 reading of its
    own: never answered with no threshold asked."""
    over_15 = count("long_late", "긴 지연 건수", Filter(column="late", op=">", value="15"))
    rate = count("late_rate", "지연 비율", Filter(column="late", op=">", value="0")).model_copy(
        update={"divide_by": ALL.id}
    )
    known = readings(over_15, rate)
    made = {m.name: m.filters[0].value for m in known.metrics if "_at_" in m.name}
    assert made["late_rate_at_15"] == "15"
    _, asked = threshold_choice(
        known,
        QuerySpec(answerable=True, measures=[Measure(metric=rate.id, label="지연 비율")]),
        "지연된 운행 비율은?",
    )
    assert asked is not None
