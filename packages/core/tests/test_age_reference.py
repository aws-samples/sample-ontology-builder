"""An age or a tenure asked of a period's subjects is held on the period's last day,
code's pick and said, never the model's (the model counted "65세 이상 환자의 2025년 진료"
from today in one run, from 2025-12-31 in another). Synthetic tables."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, TermKnowledge, TermRef
from core.query.age_reference import age_reference
from core.query.answer import answer
from core.query.spec import AssumedTerm, Condition, Measure, Period, QuerySpec, Stated

PEOPLE = table(
    "h.people",
    [
        column("person_id", "string", "identifier"),
        column("born", "date", "time", label="생년월일"),
        column("joined", "date", "time", label="가입일"),
    ],
    role="dimension",
    grain_columns=["person_id"],
)
VISITS = table(
    "h.visits",
    [
        column("visit_id", "string", "identifier"),
        column("person_id", "string", "identifier"),
        column("started", "timestamp", "time"),
    ],
)
VISITS_COUNT = MetricKnowledge(
    id="h.visits.count", name="visits", label="방문 수", table="h.visits",
    aggregation="count_distinct", target_column="visit_id", filters=[], time_column="started",
)  # fmt: skip
KNOWN = snapshot(
    [PEOPLE, VISITS],
    joins=[join("h.visits", "h.people", ("person_id", "person_id"))],
    metrics=[VISITS_COUNT],
)
TODAY = date(2026, 10, 23)
YEAR = Period(start=date(2025, 1, 1), end=date(2025, 12, 31), quote="2025년")
ASKED = "65세 이상 환자의 2025년 방문 수는?"


def ages(*quotes: str, day: str | None = None) -> list[Stated]:
    """The question's ages and tenures as the writer lists them, and the day said for them
    (2026-12-03, hardcoding audit A30: the words are the writer's to read, never matched)."""
    return [Stated(kind="age", quote=q) for q in quotes] + (
        [Stated(kind="age_day", quote=day)] if day else []
    )


def spec(value, op="<=", col="born", said=("65세 이상",), **extra):
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric=VISITS_COUNT.id, label="방문 수")],
        filters=[Condition(table="h.people", column=col, op=op, value=value)],
        period=YEAR,
        stated=ages(*said),
        **extra,
    )


def bound(found: QuerySpec):
    return found.filters[0].value


def test_a_bound_counted_from_today_is_moved_to_the_period_s_last_day():
    written = spec(
        "1961-10-23",
        reason="방문 수로 셌습니다. 65세 이상은 오늘 기준, 곧 1961-10-23 이전 출생으로 읽었습니다.",
        assumed_terms=[AssumedTerm(term="65세 이상", meaning="1961-10-23 이전 출생")],
    )
    found, said = age_reference(KNOWN, written, ASKED, TODAY)
    assert bound(found) == "1960-12-31"
    assert [n.code for n in said] == ["condition.age_reference"]
    assert "생년월일" in said[0].text and "2025-12-31" in said[0].text
    # The model's words for the day it picked go with it.
    assert "1961-10-23" not in found.reason and found.reason == "방문 수로 셌습니다."
    assert "1961-10-23" not in found.assumed_terms[0].meaning


def test_every_run_gives_one_bound_whichever_day_the_model_counted_from():
    reads = ["1961-10-23", "1961-10-22", "1960-12-31", "1960-01-01"]
    assert {bound(age_reference(KNOWN, spec(v), ASKED, TODAY)[0]) for v in reads} == {"1960-12-31"}
    # An exclusive bound keeps its day off the end: births before the day after.
    assert bound(age_reference(KNOWN, spec("1961-10-24", op="<"), ASKED, TODAY)[0]) == (
        "1961-01-01"
    )
    # A range of ages ("65~74세") moves both ends; a tenure in years too.
    ranged = spec(["1951-10-24", "1961-10-23"], op="between", said=("65~74세",))
    assert bound(age_reference(KNOWN, ranged, "65~74세 환자의 2025년 방문 수", TODAY)[0]) == [
        "1951-01-01",
        "1960-12-31",
    ]
    tenure = spec("2023-10-23", col="joined", said=("가입 3년 이상",))
    assert bound(age_reference(KNOWN, tenure, "가입 3년 이상 회원의 2025년 방문 수", TODAY)[0]) == (
        "2022-12-31"
    )


def test_a_day_the_question_or_the_knowledge_says_is_kept():
    written = spec("1961-10-23")
    for question, stated in (
        ("현재 65세 이상 환자의 2025년 방문 수", ages("65세 이상", day="현재")),  # its day
        ("2025년 방문 수", []),  # no age said
        ("2025년 방문 수", ages("65세 이상")),  # an age listed the question does not say
        ("3세대 환자의 2025년 방문 수", []),  # no age: a generation
    ):
        listed = written.model_copy(update={"stated": stated})
        found, said = age_reference(KNOWN, listed, question, TODAY)
        assert found == listed and said == [], question
    # No period: no period's last day to hold it on.
    unperiod = written.model_copy(update={"period": None})
    assert age_reference(KNOWN, unperiod, ASKED, TODAY) == (unperiod, [])
    # A term of the project defining the age: its day is the knowledge's.
    term = TermKnowledge(
        term="65세 이상", meaning="방문일 기준 나이", source="test", added_by="u",
        refers=[TermRef(table="h.people", column="born")], added_at=datetime.now(UTC),
    )  # fmt: skip
    defined = KNOWN.model_copy(update={"terms": [term]})
    assert age_reference(defined, written, ASKED, TODAY) == (written, [])
    # A bound on another kind of condition (a code) is no age.
    other = spec("1961-10-23").model_copy(
        update={"filters": [Condition(table="h.people", column="born", op="=", value="x")]}
    )
    assert age_reference(KNOWN, other, ASKED, TODAY) == (other, [])


def test_the_answer_runs_the_bound_on_the_period_s_last_day_and_says_it():
    ran: list[str] = []

    def run(*args):
        ran.append(args[1])
        return QueryResult(columns=["m0"], rows=[["5"]], scanned_bytes=0)

    found = answer(
        ASKED, KNOWN, client=FakeModel(spec("1961-10-23").model_dump(mode="json")),
        model_id="m", run_sql=run, today=TODAY,
    )  # fmt: skip
    assert ran and "1960-12-31" in ran[0] and "1961-10-23" not in ran[0]
    assert "condition.age_reference" in {n.code for n in found.notes}


_ = Filter  # the metric's filters type, kept for the fixture's shape


def test_a_date_the_question_states_is_never_moved():
    """A contract date the question wrote does not move with the tenure bound beside it
    (moved, 2023-06-01 became 2023-01-01, one row none)."""
    asked = "가입 3년 이상 회원의 2025년 방문 중 가입일이 2023-06-01 이전인 수"
    for written in ("2023-06-01", "2023-06-01 00:00:00"):
        stated = spec(written, op="<", col="joined", said=("가입 3년 이상",))
        assert age_reference(KNOWN, stated, asked, TODAY) == (stated, []), written
    in_words = spec("2023-06-01", op="<", col="joined", said=("가입 3년 이상",))
    question = "가입 3년 이상 회원의 2025년 방문 중 2023년 6월 1일 전 가입자 수"
    assert age_reference(KNOWN, in_words, question, TODAY) == (in_words, [])
    # Beside it, the bound the model derived from "3년 이상" still moves.
    both = spec("2023-10-23", col="joined", said=("가입 3년 이상",)).model_copy(
        update={
            "filters": [
                Condition(table="h.people", column="joined", op="<=", value="2023-10-23"),
                Condition(table="h.people", column="born", op="<", value="2023-06-01"),
            ]
        }
    )
    moved, _ = age_reference(KNOWN, both, asked, TODAY)
    assert [c.value for c in moved.filters] == ["2022-12-31", "2023-06-01"]


def test_a_stated_day_in_any_bound_form_is_never_moved():
    """A stated "2023-06-01까지" written as < 2023-06-02 (the day after, exclusive) is not
    moved with the tenure bound."""
    asked = "가입 3년 이상 회원의 2025년 방문 중 가입일이 2023-06-01까지인 수"
    for op, value in (("<", "2023-06-02"), ("<=", "2023-06-01")):
        stated = spec(value, op=op, col="joined", said=("가입 3년 이상",))
        assert age_reference(KNOWN, stated, asked, TODAY) == (stated, []), op
    after = "가입 3년 이상 회원의 2025년 방문 중 2023년 6월 1일부터 가입한 수"
    stated = spec("2023-05-31", op=">", col="joined", said=("가입 3년 이상",))
    assert age_reference(KNOWN, stated, after, TODAY) == (stated, [])


def test_a_bound_of_one_figure_is_held_on_the_period_s_last_day_too():
    """The question "2025년 전체 방문 수와 65세 이상 환자의 방문 수" writes the age on the second
    measure's own filters, counted from today; it moves as the same bound on the spec
    does (not moved, 0 rows read as 1)."""
    asked = "2025년 전체 방문 수와 65세 이상 환자의 방문 수를 각각 알려줘"
    bound = Condition(table="h.people", column="born", op="<=", value="1961-10-23")
    written = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=VISITS_COUNT.id, label="전체 방문 수"),
            Measure(metric=VISITS_COUNT.id, label="65세 이상 방문 수", filters=[bound]),
        ],
        period=YEAR,
        stated=ages("65세 이상"),
    )
    found, said = age_reference(KNOWN, written, asked, TODAY)
    assert found.measures[0].filters == []
    assert [c.value for c in found.measures[1].filters] == ["1960-12-31"]
    assert [n.code for n in said] == ["condition.age_reference"]
    # A day the question states stays, on a measure as on the spec.
    stated = "2025년 전체 방문 수와 65세 이상(1961-10-23까지 출생) 환자의 방문 수"
    assert age_reference(KNOWN, written, stated, TODAY) == (written, [])
