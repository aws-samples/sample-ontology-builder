"""A "recently" that says no length: how far back it goes is the person's to say
(relative_days.recent_days). It is asked back with a few lengths and their days, counted back from
the data's newest day where the data ends before them all; the days picked, or the length replied,
are the ones counted; and a question after it is of the same days."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.engines import ReplayEngine
from core.query.previous_answer import PreviousAnswer, following
from core.query.relative_days import picked_days, recent_days, resolved
from core.query.spec import Clarification, Option, Period, QuerySpec, Stated
from core.query.told_parts import told_with

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel, answer, by_country, result_rows
from test_relative_days import SNAPSHOT, _held, rel

TODAY = date(2026, 12, 3)
D = date

# The data ends five months before today, or the day before it.
ENDED, CURRENT = _held("2026-01-01", "2026-06-30"), _held("2026-01-01", "2026-12-02")
UNMEASURED = SNAPSHOT.model_copy(
    update={"tables": [t.model_copy(update={"latest_partition": {}}) for t in SNAPSHOT.tables]}
)


def recently(quote: str = "최근", **more) -> QuerySpec:
    """The writer's reading of a question that says "recently" alone."""
    return by_country(
        period_relative=more.pop("said", rel("last_n_days")),
        stated=[Stated(kind="period", quote=quote)],
        **more,
    )


def asked(question: str, spec: QuerySpec, snapshot=ENDED, **more):
    ran: list[str] = []
    model = FakeModel(spec.model_dump(mode="json", exclude_defaults=True) | {"answerable": True})
    found = answer(
        question,
        snapshot,
        client=model,
        model_id="m",
        run_sql=lambda *a, **k: ran.append(a[1]) or result_rows(),
        today=TODAY,
        **more,
    )
    return found, ran


@pytest.mark.parametrize(
    ("language", "question", "quote", "said", "label"),
    [
        ("ko", "최근 국가별 매출", "최근", "데이터는 2026-06-30까지", "최근 {}일"),
        ("ko", "요즘 국가별 매출", "요즘", "데이터는 2026-06-30까지", "최근 {}일"),
        ("en", "Sales by country recently", "recently", "The data runs to", "Last {} days"),
        ("en", "How are sales going lately?", "lately", "The data runs to", "Last {} days"),
        ("ja", "最近の国別売上", "最近", "データは2026-06-30まで", "直近{}日間"),
    ],
)
def test_a_recently_alone_is_asked_back_with_the_days_it_may_be(
    language, question, quote, said, label
):
    found, ran = asked(question, recently(quote), response_language=language)
    assert found.status == "needs_clarification" and ran == []
    asking = found.clarification
    assert (asking.kind, asking.term) == ("choice", quote)
    assert asking.question.startswith(said) and quote in asking.question
    assert [o.label for o in asking.options] == [label.format(n) for n in (7, 30, 90)]
    # Counted back from the data's newest day: from today every one of them would be empty.
    days = [(D(2026, 6, 24)), D(2026, 6, 1), D(2026, 4, 2)]
    assert [o.days for o in asking.options] == [(first, D(2026, 6, 30)) for first in days]
    assert "2026-06-01~2026-06-30" in asking.options[1].description
    assert all(o.description in asking.question for o in asking.options)


@pytest.mark.parametrize("snapshot", [CURRENT, UNMEASURED, _held("2026-01-01", "2026-11-26")])
def test_days_the_data_reaches_are_counted_back_from_today(snapshot):
    """Data to yesterday, of no measured end, or a week late: the shortest of them holds some."""
    found, _ = asked("최근 국가별 매출", recently(), snapshot)
    assert found.clarification.question.startswith("'최근'")
    assert [o.days for o in found.clarification.options] == [
        (D(2026, 11, 26), D(2026, 12, 2)),
        (D(2026, 11, 3), D(2026, 12, 2)),
        (D(2026, 9, 4), D(2026, 12, 2)),
    ]


def test_no_length_of_empty_days_is_offered():
    """Data that ended within the longest of them, and before the shortest began."""
    late = _held("2026-01-01", "2026-11-25")
    found, _ = asked("최근 국가별 매출", recently(), late)
    assert {o.days[1] for o in found.clarification.options} == {D(2026, 11, 25)}


def test_the_days_picked_are_the_ones_counted():
    first, _ = asked("최근 국가별 매출", recently())
    option = first.clarification.options[1]
    # As stored with the question and read back.
    option = Clarification.model_validate_json(first.clarification.model_dump_json()).options[1]
    mark = picked_days(option)
    assert mark == "days:2026-06-01~2026-06-30"
    told = [{"term": "최근", "meaning": option.meaning, "asked": "meaning"}]
    for written in (
        recently(),
        recently(said=rel("last_n_days", 30, length="30일")),
        recently(said=rel("last_n_days", 30, length="최근 30일")),
    ):
        found, ran = asked("최근 국가별 매출", written, answered=told, chosen=[mark])
        assert found.status == "answered", written
        assert "2026-06-01" in ran[0] and "2026-11-03" not in ran[0]
        assert (found.spec.period.start, found.spec.period.end) == (D(2026, 6, 1), D(2026, 6, 30))
        [note] = [n for n in found.notes if n.code == "period.relative"]
        assert "2026-06-01~2026-06-30" in note.text
    # The latest pick of the conversation; and an option of another kind is none.
    read, _ = recent_days(
        ENDED, recently(), "최근 매출", TODAY, [mark, "days:2026-06-24~2026-06-30"]
    )
    assert read.period.start == D(2026, 6, 24)
    assert picked_days(Option(label="2025년", year=2025)) is None


def test_the_model_issues_no_days_of_an_option():
    from pydantic import ValidationError

    given = {"label": "최근 30일", "days": ["2026-06-01", "2026-06-30"]}
    with pytest.raises(ValidationError):
        Option.model_validate(given, context={"model": True})
    assert "days" not in json.dumps(QuerySpec.model_json_schema()["$defs"]["Option"])
    assert "days" not in Option(label="A").model_dump()


@pytest.mark.parametrize(
    ("n", "kind", "length", "reply", "first"),
    [
        (90, "last_n_days", "90일", "90일이요", D(2026, 4, 2)),
        (3, "last_n_months", "3개월", "3개월", D(2026, 4, 1)),
    ],
)
def test_a_length_replied_is_counted_back_from_the_data_s_end(n, kind, length, reply, first):
    """Asked with the data's newest day said, a length replied is of the data's last days, as the
    ones offered were; one the question itself says is of today."""
    told = [{"term": "최근", "meaning": reply, "asked": "meaning"}]
    written = recently(said=rel(kind, n, length=length))
    found, ran = asked("최근 국가별 매출", written, answered=told)
    assert found.status == "answered" and str(first) in ran[0]
    assert "데이터 최신일 2026-06-30 기준" in found.notes[0].text
    with told_with(told, [f"{length} 매출"]):
        read, _ = resolved(ENDED, written, TODAY, f"{length} 매출")
    assert read.period.end == D(2026, 12, 2)
    # Data that reaches the length's days: of today.
    found, ran = asked("최근 국가별 매출", written, CURRENT, answered=told)
    assert "2026-12-0" in ran[0] and "데이터 최신일" not in found.notes[0].text


def shown(start: date, end: date, question: str = "최근 매출", **on) -> PreviousAnswer:
    before = by_country(period=Period(start=start, end=end, **on))
    return PreviousAnswer(question=question, engine="queryspec", sql="SELECT 1", spec=before)


def test_a_question_after_it_is_of_the_same_days():
    """ "Which three had the most?" after an answer of recent days: its writer says "recently" of
    the question before it."""
    before = shown(D(2026, 6, 1), D(2026, 6, 30))
    for said in (rel("last_n_days"), rel("last_n_days", 30, length="30일")):
        with following(before):
            read, notes = resolved(
                ENDED, recently(said=said), TODAY, "제일 많았던 세 곳은?", edits=True, asks=True
            )
        assert (read.period.start, read.period.end) == (D(2026, 6, 1), D(2026, 6, 30)), said
        assert read.period_relative is None and read.period.quote is None
        assert all("2026-11" not in n.text for n in notes)
    # As long as an answer of days of its own, before the data's end: of today, as asked.
    with following(shown(D(2026, 5, 2), D(2026, 5, 31), "2026년 5월 2일~31일 매출")):
        said = recently(said=rel("last_n_days", 30, length="30일"))
        read, _ = resolved(ENDED, said, TODAY, "나라별로는?", edits=True)
    assert read.period.end == D(2026, 12, 2)
    # On the date the answer before was read on, unless its writer names another.
    told_on, sold_on = ({"table": "dw.sales", "column": c} for c in ("told_on", "sold_on"))
    dated = shown(D(2026, 6, 1), D(2026, 6, 30), column=told_on)
    for own, column in ((None, told_on), (sold_on, sold_on)):
        with following(dated):
            said = recently(said=rel("last_n_days", column=own))
            read, _ = resolved(ENDED, said, TODAY, "제일 많았던 세 곳은?", edits=True)
        assert read.period.column.model_dump(include={"table", "column"}) == column
    # One that says "recently" itself of an answer of another month is asked, and a question of its
    # own is.
    from core.query.relative_days import PeriodAsked

    july = shown(D(2026, 7, 1), D(2026, 7, 31), "2026년 7월 매출")
    for question, edits in (("최근에는?", True), ("제일 많았던 세 곳은?", False)):
        with following(july), pytest.raises(PeriodAsked):
            resolved(ENDED, recently(), TODAY, question, edits=edits, asks=True)
    # An answer of every day has no days to keep.
    with following(shown(D(2026, 1, 1), date.max)), pytest.raises(PeriodAsked):
        resolved(ENDED, recently(), TODAY, "제일 많았던 세 곳은?", edits=True, asks=True)


def test_nothing_is_asked_where_no_one_is_there_or_the_answer_waits_on_something_else():
    # A spec run again: read as it was.
    found = answer(
        "최근 국가별 매출", CURRENT, engine=ReplayEngine(recently()), model_id="m",
        client=FakeModel({}), run_sql=lambda *a, **k: result_rows(), today=TODAY,
    )  # fmt: skip
    assert found.status == "answered"
    assert "period.recent_default" in {n.code for n in found.notes}
    # The writer asks another word first, or says the data has not what is asked.
    clarify = Clarification(term="우량 고객", question="우량 고객은 누구인가요?")
    for unread in (
        recently(clarify=clarify).model_copy(update={"answerable": False}),
        recently(refused_for="data", lacks=["환불"]).model_copy(update={"answerable": False}),
    ):
        read, _ = resolved(ENDED, unread, TODAY, "최근 우량 고객 매출", asks=True)
        assert read.period is not None


def test_an_answer_counted_to_the_data_s_end_keeps_the_days_it_counted():
    """The days asked hold no data and the same figure is counted to its newest day: what is kept
    with the answer are those days, for the question after it is of them."""
    from test_query_semantics import column, snapshot, table

    from core.query.spec import Measure

    faults = table(
        "net.faults",
        [column("fault_id", "string", "identifier"), column("told_on", "date", "time")],
        newest_date="2026-06-30",
        earliest_date="2026-01-01",
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="net.faults", column="fault_id", aggregation="count_distinct", label="건수"
            )
        ],
        period_relative=rel("last_n_days", 30, length="30일"),
    )

    def run(_table, sql, *checked, **options):
        return QueryResult(["m0"], [["76"] if "2026-06-" in sql else [None]], 0)

    found = answer(
        "최근 30일 건수", snapshot([faults]), client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=run, today=TODAY, check=False, count_to_the_data=True,
    )  # fmt: skip
    assert found.rows == [["76"]] and "period.data_clock" in {n.code for n in found.notes}
    kept = found.spec.period
    assert (kept.start, kept.end, kept.quote) == (D(2026, 6, 1), D(2026, 6, 30), None)
    assert str(kept.start) in found.sql


def _by_the_time(column: str):
    """The data with a time of day in `column`, whose last day is kept by the day after it."""

    def timed(table):
        columns = [
            c.model_copy(update={"type": "timestamp"} if c.name == column else {})
            for c in table.columns
        ]
        return table.model_copy(update={"columns": columns})

    return ENDED.model_copy(update={"tables": [timed(t) for t in ENDED.tables]})


def _unheld(found) -> list[str]:
    return [n.params["number"] for n in found.notes if n.code == "told.number_unheld"]


MAY_AND_JUNE = {"month": 5, "day": 1, "to_month": 6, "to_day": 30}


@pytest.mark.parametrize(
    ("reply", "days", "missing"),
    [
        # What its SQL writes of June 30 is the day after it: no month and no day is missing.
        ("5월이랑 6월.", MAY_AND_JUNE, []),
        ("5月と6月。", MAY_AND_JUNE, []),
        ("May and June.", MAY_AND_JUNE, []),
        ("5월 1일부터 6월 30일까지", MAY_AND_JUNE, []),
        ("5月1日から6月30日まで", MAY_AND_JUNE, []),
        ("From May 1 to June 30", MAY_AND_JUNE, []),
        ("1 May to 30 June", MAY_AND_JUNE, []),
        ("5/1 ~ 6/30", MAY_AND_JUNE, []),
        ("2026-05-01~2026-06-30", MAY_AND_JUNE, []),
        # What is told of something else beside them is still said to be missing.
        ("5월이랑 6월, 77건 넘는 나라만", MAY_AND_JUNE, ["77"]),
        ("5월이랑 6월에 6건 넘는 나라만", MAY_AND_JUNE, ["6"]),
        ("5월이랑 6월에 매출이 30 넘는 나라만", MAY_AND_JUNE, ["30"]),
        ("in May and June, countries with over 30 orders", MAY_AND_JUNE, ["30"]),
    ],
)
def test_a_reply_s_months_and_days_are_held_by_the_period_they_say(reply, days, missing):
    said = rel("named_range", **days)
    found, ran = asked(
        "최근 국가별 매출",
        recently(said=said),
        _by_the_time("payment_time"),
        answered=[{"term": "최근", "meaning": reply, "asked": "meaning"}],
    )
    assert found.status == "answered" and "2026-06-30" not in ran[0] and "2026-07-01" in ran[0]
    assert _unheld(found) == missing


def test_a_number_told_is_no_day_of_the_period_the_question_itself_says():
    spec = by_country(
        period=Period(start=D(2026, 5, 1), end=D(2026, 6, 30), quote="2026년 5월과 6월"),
        used_terms=["큰손"],
    )
    told = [{"term": "큰손", "meaning": "6건 넘게 산 나라", "asked": "meaning"}]
    data = _by_the_time("payment_time")
    found, _ = asked("2026년 5월과 6월 큰손 나라별 매출", spec, data, answered=told)
    assert _unheld(found) == ["6"]


def test_a_day_a_condition_compares_with_is_held_by_the_day_after_it():
    till = {"table": "dw.sales", "column": "payment_time", "op": "<=", "value": "2026-05-31"}
    for reply in ("5월 31일까지 낸 주문", "paid by May 31", "5月31日までの支払い"):
        told = [{"term": "old orders", "meaning": reply, "asked": "meaning"}]
        found, ran = asked(
            "Sales of old orders by country",
            by_country(filters=[till]),
            _by_the_time("payment_time"),
            answered=told,
        )
        assert found.status == "answered" and "2026-05-31" not in ran[0] and "2026-06-01" in ran[0]
        assert _unheld(found) == []
