"""A period said relative to now is found by code, never written by the model (days the
model wrote came out a week early for "지난주", a day late for "최근 2주"): the model
names its kind (period_relative), relative_days.resolved finds the days from the question's
calendar day, before the compiler. Data freshness only describes availability. A spec writing
days for a question that says a relative period is read once more, to name the kind."""

import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.documents.evidence import GivenRule
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer, StatedPeriod
from core.query.plan.periods import relative_days
from core.query.previous_answer import PreviousAnswer, following
from core.query.relative_days import (
    _months_alone,
    as_carried,
    as_named,
    carried,
    carried_said,
    clock_of,
    data_clock,
    days_not_stated,
    others_said,
    resolved,
    said_once,
    told_lengths,
)
from core.query.spec import (
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Stated,
)
from core.query.spec_edit import edit_of
from core.query.told_parts import beside, told_with

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, answer, by_country, result_rows
from test_query_semantics import compiled

from core.query.plan import PlanRefusal

WED, MON, JUL_END, FEB_END = (
    date(2026, 7, 29),
    date(2026, 7, 27),
    date(2026, 7, 31),
    date(2026, 2, 28),
)
D = date


def rel(kind: str, n: int | None = None, **said) -> RelativePeriod:
    return RelativePeriod(relative=kind, n=n, **said)  # type: ignore[arg-type]


def last_week_of(month: int, **said) -> RelativePeriod:
    """A month's last week as the writer reads "N월 마지막 주" (2026-12-03, hardcoding audit
    A27: the words are the writer's to read, never matched by code)."""
    return RelativePeriod(relative="month_last_week", month=month, **said)


@pytest.mark.parametrize(
    ("kind", "n", "clock", "days"),
    [
        ("yesterday", None, WED, (D(2026, 7, 28), D(2026, 7, 28))),
        ("yesterday", None, MON, (D(2026, 7, 26), D(2026, 7, 26))),
        ("this_week", None, WED, (D(2026, 7, 27), WED)),
        ("this_week", None, MON, (MON, MON)),
        # The previous calendar week, Monday to Sunday (not 07-13..07-19).
        ("last_week", None, WED, (D(2026, 7, 20), D(2026, 7, 26))),
        ("last_week", None, MON, (D(2026, 7, 20), D(2026, 7, 26))),
        ("this_month", None, JUL_END, (D(2026, 7, 1), JUL_END)),
        ("last_month", None, WED, (D(2026, 6, 1), D(2026, 6, 30))),
        ("last_month", None, FEB_END, (D(2026, 1, 1), D(2026, 1, 31))),
        # T-n..T-1 (최근 2주 = 14 days: not 07-16..07-29).
        ("last_n_days", 14, WED, (D(2026, 7, 15), D(2026, 7, 28))),
        ("last_n_days", 7, MON, (D(2026, 7, 20), D(2026, 7, 26))),
        # Today shifted back n months, its day clamped, to the day before today.
        ("last_n_months", 3, WED, (D(2026, 4, 29), D(2026, 7, 28))),
        ("last_n_months", 5, JUL_END, (D(2026, 2, 28), D(2026, 7, 30))),
        ("last_n_months", 1, FEB_END, (D(2026, 1, 28), D(2026, 2, 27))),
        ("last_n_months", 12, WED, (D(2025, 7, 29), D(2026, 7, 28))),
        ("this_year", None, WED, (D(2026, 1, 1), WED)),
    ],
)
def test_each_relative_period_is_its_days_on_the_data_clock(kind, n, clock, days):
    assert relative_days(rel(kind, n), clock) == days


def test_relative_period_uses_the_question_day_and_reports_missing_data():
    spec = by_country(period_relative=rel("last_week"))
    assert data_clock(SNAPSHOT, spec, date(2026, 9, 24)) == WED  # dw.sales holds to 07-29
    found, said = resolved(SNAPSHOT, spec, date(2026, 9, 24))
    assert found.period == Period(start=D(2026, 9, 14), end=D(2026, 9, 20))
    assert found.period_relative is None
    assert said[0].text == "지난주(2026-09-14~2026-09-20) 기준입니다."
    assert said[1].code == "period.no_data"
    assert said[1].params == {"newest": "2026-07-29", "start": "2026-09-14", "end": "2026-09-20"}


def test_a_relative_period_said_from_a_stated_day_is_found_from_that_day():
    """Definition table period.from_day: "2026년 6월 22일 기준 최근 2주" is the 14 days
    before that day, whatever today or the data's newest day is; the day is the question's
    words."""
    asked = "2026년 6월 22일 기준 최근 2주 국가별 매출"
    day = Period(start=D(2026, 6, 22), end=D(2026, 6, 22), quote="2026년 6월 22일")
    spec = by_country(period_relative=RelativePeriod(relative="last_n_days", n=14, from_day=day))
    found, said = resolved(SNAPSHOT, spec, date(2026, 9, 24), asked)
    assert found.period == Period(start=D(2026, 6, 8), end=D(2026, 6, 21))
    assert [n.text for n in said] == [
        "2026-06-22로부터 최근 14일(2026-06-08~2026-06-21) 기준입니다."
    ]
    with pytest.raises(PlanRefusal) as unasked:
        resolved(SNAPSHOT, spec, date(2026, 9, 24), "최근 2주 국가별 매출")
    assert unasked.value.code == "period.quote_not_asked"


def test_a_spec_writing_days_for_a_relative_phrase_is_read_once_more():
    """Days written for "지난주" quote no words of the question naming their year: read again.
    The words are never read as relative here (2026-12-03, hardcoding audit A25): a relative
    period is the writer's kind, checked against the question's words."""
    written = by_country(period=Period(start=D(2026, 7, 13), end=D(2026, 7, 19)))
    assert days_not_stated("지난주 국가별 매출", written)
    quoted = written.model_copy(
        update={"period": written.period.model_copy(update={"quote": "지난주"})}
    )
    assert days_not_stated("지난주 국가별 매출", quoted)
    assert not days_not_stated("지난주 국가별 매출", by_country(period_relative=rel("last_week")))


def test_neither_compiler_reads_a_relative_period_it_was_not_given_the_days_of():
    with pytest.raises(PlanRefusal) as refused:
        compiled(SNAPSHOT, by_country(period_relative=rel("last_week")))
    assert refused.value.code == "period.relative_unresolved"


class Readings(FakeModel):
    """Each call answers the next spec of `specs` (the last again after that)."""

    def __init__(self, *specs):
        super().__init__(specs[0])
        self.specs = list(specs)

    def converse(self, **request):
        self.spec = self.specs.pop(0) if len(self.specs) > 1 else self.specs[0]
        return super().converse(**request)


def test_the_answer_path_asks_for_the_kind_then_finds_its_days_in_code():
    written = by_country(period=Period(start=D(2026, 7, 13), end=D(2026, 7, 19)))
    named = by_country(period_relative=rel("last_week"))
    model = Readings(written.model_dump(mode="json"), named.model_dump(mode="json"))
    ran: list[str] = []

    def run_sql(base_table, sql, *checked):
        ran.append(sql)
        return result_rows()

    found = answer(
        "지난주 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 9, 24),
    )
    assert found.status == "answered"
    assert found.spec.period == Period(start=D(2026, 9, 14), end=D(2026, 9, 20))
    codes = [n.code for n in found.notes]
    assert "answer.retried_relative_days" in codes and "period.relative" in codes
    asked_again = json.dumps(model.calls[1]["messages"], ensure_ascii=False)
    assert "period_relative" in asked_again
    assert "2026-09-14" in ran[-1] or "20260914" in ran[-1]
    assert "period.no_data" in codes


def _later_after(question: str, spec, run_sql, today=None):
    """The QuerySpec path reading `spec`; the periods the later path is then told."""
    told: list = []

    def later(text, snapshot, periods):
        told.append(periods)
        return PathAnswer(status="not_answerable", message="-")

    answer(
        question,
        SNAPSHOT,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=today or D(2026, 9, 24),
        later=[LaterPath("direct", later)],
    )
    return told


def _empty(*_):
    """The QuerySpec's figures all empty: the question goes on to the later paths."""
    return QueryResult(columns=["d0", "m0"], rows=[["KR", None]], scanned_bytes=0)


def test_a_later_path_is_told_the_days_code_found_for_the_question_s_relative_period():
    """An unexpectedly empty result may use a later path, with the same calendar days."""
    told = _later_after(
        "지난주 국가별 매출", by_country(period_relative=rel("last_week")), _empty, today=WED
    )
    assert told == [(StatedPeriod("지난주", D(2026, 7, 20), D(2026, 7, 26)),)]
    # Without a relative period read, they are told none: they read dates by their rule.
    asked = "2026년 7월 13일부터 19일까지"
    stated = by_country(period=Period(start=D(2026, 7, 13), end=D(2026, 7, 19), quote=asked))
    assert _later_after(f"{asked} 국가별 매출", stated, _empty) == [()]


def test_yesterday_without_loaded_data_keeps_the_empty_result_and_still_reviews_its_meaning(
    monkeypatch,
):
    import importlib

    from core.query.review import Review

    reviewed = []

    def review(*args, **kwargs):
        reviewed.append(args)
        return Review(answers=True), {}

    monkeypatch.setattr(importlib.import_module("core.query.answer"), "review", review)
    spec = by_country(dimensions=[], period_relative=rel("yesterday"))
    model = FakeModel(spec.model_dump(mode="json"))
    queries = []
    later = []

    def query(*args):
        queries.append(args)
        return QueryResult(columns=["m0"], rows=[[None]], scanned_bytes=0)

    found = answer(
        "어제 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=query,
        today=D(2026, 10, 11),
        check=True,
        later=[LaterPath("direct", lambda *args: later.append(args))],
    )
    # Said in words, not a blank figure nor a 0 it is not known to be, and not
    # answerable: no figure is known for those days.
    assert found.status == "not_answerable" and found.rows == []
    assert found.message.startswith("요청 기간(2026-10-10~2026-10-10)에는 데이터가 없습니다.")
    assert found.spec.period == Period(start=D(2026, 10, 10), end=D(2026, 10, 10))
    assert len(model.calls) == len(queries) == len(reviewed) == 1
    assert later == [] and found.fallthrough == []
    assert "period.no_data" in {n.code for n in found.notes}


def test_days_the_data_holds_none_of_are_refused_coded_and_said_in_the_reader_s_language(
    monkeypatch,
):
    import importlib

    from core.query.review import Review

    monkeypatch.setattr(
        importlib.import_module("core.query.answer"),
        "review",
        lambda *args, **kwargs: (Review(answers=True), {}),
    )
    spec = by_country(dimensions=[], period_relative=rel("yesterday"))
    told = {}
    for question in ("어제 매출", "What was the revenue yesterday?"):
        found = answer(
            question,
            SNAPSHOT,
            client=FakeModel(spec.model_dump(mode="json")),
            model_id="m",
            run_sql=lambda *args: QueryResult(columns=["m0"], rows=[[None]], scanned_bytes=0),
            today=D(2026, 10, 11),
            check=True,
        )
        assert found.status == "not_answerable" and found.rows == []
        assert found.refusal is not None and found.refusal.code == "period.no_data"
        assert found.refusal.params == {
            "newest": "2026-07-29",
            "start": "2026-10-10",
            "end": "2026-10-10",
        }
        told[question] = found.message
    # The Korean words as they were; an English question's in English, as the screen says
    # the note (BIRD-Interact 2026-12-08: English questions were told so in Korean).
    assert told == {
        "어제 매출": (
            "요청 기간(2026-10-10~2026-10-10)에는 데이터가 없습니다. "
            "최신 데이터는 2026-07-29까지입니다."
        ),
        "What was the revenue yesterday?": (
            "There is no data for 2026-10-10\u20132026-10-10. The newest data is from 2026-07-29."
        ),
    }


def test_the_sql_writer_is_given_the_stated_days_beside_the_question_and_never_without_them():
    from core.query.direct import write_sql

    written = {"answerable": True, "sql": "SELECT 1", "reason": ""}
    for periods, said in (((StatedPeriod("어제", WED, WED),), True), ((), False)):
        model = FakeModel(written)
        write_sql("어제 매출", SNAPSHOT, model, "m", date(2026, 10, 3), periods=periods)
        payload = json.loads(model.calls[0]["messages"][-1]["content"][0]["text"])
        assert payload["question"] == "어제 매출"
        if said:
            assert payload["periods"] == [
                {"said": "어제", "start": "2026-07-29", "end": "2026-07-29"}
            ]
        else:
            assert "periods" not in payload


def test_the_sparql_writer_is_given_the_stated_days_too():
    from core.query.sparql import to_sparql

    model = FakeModel({"answerable": False, "reason": "-", "sparql": ""})
    to_sparql(
        "어제 매출",
        SNAPSHOT,
        model,
        "m",
        date(2026, 10, 3),
        periods=(StatedPeriod("어제", WED, WED),),
    )
    payload = json.loads(model.calls[0]["messages"][0]["content"][0]["text"])
    assert payload["periods"] == [{"said": "어제", "start": "2026-07-29", "end": "2026-07-29"}]


def test_stated_days_are_the_question_s_words_naming_their_year():
    """A spec's "7월" written as 07-01..07-29, the data's days: stated days carry the question's
    words naming their year (Period.quote), checked as the plan checks them."""

    def said(question, quote):
        return by_country(period=Period(start=D(2026, 7, 1), end=D(2026, 7, 31), quote=quote))

    assert not days_not_stated("2026년 7월 매출", said("2026년 7월 매출", "2026년 7월"))
    # No quote, a quote the question does not say, a quote without its year: not stated.
    assert days_not_stated("7월 매출", said("7월 매출", None))
    assert days_not_stated("2026년 7월 매출", said("", "2025년 7월"))
    assert days_not_stated("7월 매출", said("", "7월"))
    # A relative phrase is the kind's, whatever the quote says.
    assert days_not_stated("작년 7월 매출", said("", "작년 7월"))  # 작년: a relative phrase
    assert days_not_stated("지난주 매출", said("", "2026년 7월"))
    # A relative period, or none: nothing stated to check.
    assert not days_not_stated(
        "7월 매출", by_country(period_relative=RelativePeriod(relative="named", month=7))
    )
    assert not days_not_stated("매출", by_country())


@pytest.mark.parametrize(
    ("question", "quote"),
    [
        ("어제(2026-07-31) 신규 등록 단말 수", "2026-07-31"),
        ("어제(2026-07-31) 신규 등록 단말 수", "어제(2026-07-31)"),
        ("어제 (2026년 7월 31일) 신규 등록 단말 수", "2026년 7월 31일"),
        ("2026.07.31(어제) 신규 등록 단말 수", "2026.07.31"),
        ("new devices yesterday (July 31, 2026)", "July 31, 2026"),
        ("昨日\uff082026年7月31日\uff09の新規端末", "2026年7月31日"),
        ("지난달(2026년 7월) 신규 등록 단말 수", "2026년 7월"),
    ],
)
def test_a_relative_word_beside_the_date_it_says_is_stated_by_that_date(question, quote):
    """The words "어제(2026-07-31)" are not refused as unstated days (period.unstated): the date
    beside the word states them."""
    spec = by_country(
        period=Period(start=JUL_END, end=JUL_END, quote=quote),
        stated=[Stated(kind="period", quote=quote)],
    )
    assert not days_not_stated(question, spec)


@pytest.mark.parametrize(
    ("question", "word", "quote"),
    [
        ("어제(2026-07-31) 신규 등록 단말 수", "어제", "2026-07-31"),
        ("2026.07.31(어제) 신규 등록 단말 수", "어제", "2026.07.31"),
        ("new devices yesterday (July 31, 2026)", "yesterday", "July 31, 2026"),
        ("昨日\uff082026年7月31日\uff09の新規端末", "昨日", "2026年7月31日"),
    ],
)
def test_a_relative_word_listed_apart_from_the_date_beside_it_is_that_date(question, word, quote):
    """The writer listing "어제" and "2026-07-31" as two periods of the question: side by side,
    brackets between them, they are one, held by the stated days."""
    spec = by_country(
        period=Period(start=JUL_END, end=JUL_END, quote=quote),
        stated=[Stated(kind="period", quote=word), Stated(kind="period", quote=quote)],
    )
    assert not days_not_stated(question, spec)


@pytest.mark.parametrize(
    ("question", "quote", "periods"),
    [
        # A relative word with no date beside it is still the kind's.
        ("어제 신규 등록 단말 수", "2026-07-31", ["어제"]),
        ("어제 신규 등록 단말 수", None, ["어제"]),
        # A second relative period, apart from the date: its days are not stated.
        (
            "어제(2026-07-31)와 지난주 신규 등록 단말 수",
            "2026-07-31",
            ["어제(2026-07-31)", "지난주"],
        ),
        ("어제 신규 등록, 2026-07-01 기준 비교", "2026-07-01", ["어제", "2026-07-01"]),
        # A date beside it without its year, or a year only as a relative word.
        ("어제(07-31) 신규 등록 단말 수", "07-31", ["어제(07-31)"]),
        ("작년 7월 매출", "작년 7월", ["작년 7월"]),
        # A quote the question does not say.
        ("어제(2026-07-31) 신규 등록 단말 수", "2026-07-30", ["어제(2026-07-31)"]),
    ],
)
def test_a_relative_word_without_its_date_beside_it_is_still_read_as_its_kind(
    question, quote, periods
):
    spec = by_country(
        period=Period(start=JUL_END, end=JUL_END, quote=quote),
        stated=[Stated(kind="period", quote=p) for p in periods],
    )
    assert days_not_stated(question, spec)


def test_a_population_s_own_stated_days_hold_the_period_listed_for_them():
    """ "2026년 6월 구매자의 2026년 7월 매출": the writer lists both periods; the population's
    own days (rows_in.period) hold the first, the figure's the second. Neither is unread."""
    question = "2026년 6월 구매자의 2026년 7월 국가별 매출"
    june = Period(start=D(2026, 6, 1), end=D(2026, 6, 30), quote="2026년 6월")
    spec = by_country(
        period=Period(start=D(2026, 7, 1), end=D(2026, 7, 31), quote="2026년 7월"),
        rows_in=[RowsIn(table="dw.sales", period=june)],
        stated=[
            Stated(kind="period", quote="2026년 6월"),
            Stated(kind="period", quote="2026년 7월"),
        ],
    )
    assert not days_not_stated(question, spec) and not others_said(question, spec)
    # Without the population's days no words of a period hold the June the writer listed: it is
    # looked for in the figures' own dates (period_coverage).
    alone = spec.model_copy(update={"rows_in": []})
    assert not days_not_stated(question, alone)
    assert others_said(question, alone) == ["2026년 6월"]


def test_days_the_question_does_not_state_are_read_again_then_not_answered_here():
    """Written as days twice, the QuerySpec path does not answer: the days would be the
    model's. The question goes on, coded."""
    written = by_country(period=Period(start=D(2026, 7, 1), end=D(2026, 7, 29)))
    model = FakeModel(written.model_dump(mode="json"))
    ran: list[str] = []
    found = answer(
        "7월 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *a: ran.append(a[1]) or result_rows(),
        today=D(2026, 10, 5),
    )
    assert ran == [] and len(model.calls) == 2
    assert [f.kind for f in found.fallthrough] == ["period.unstated"]
    assert "quote" in json.dumps(model.calls[1]["messages"], ensure_ascii=False)


JUNE = (D(2026, 6, 1), D(2026, 6, 30))
MAY = (D(2026, 5, 1), D(2026, 5, 31))
OF_JUNE = PreviousAnswer(
    question="2026년 6월 매출",
    engine="queryspec",
    sql="SELECT 1",
    spec=by_country(period=Period(start=JUNE[0], end=JUNE[1], quote="2026년 6월")),
)


def _follow_up(question, before, days, quote, stated=(), edit=None):
    """The answer to a follow-up written once over `days` quoting `quote`, with the writer's
    record of its `edit` of the answer before: the SQL that ran, the model's calls, the answer."""
    written = by_country(
        period=Period(start=days[0], end=days[1], quote=quote),
        stated=[Stated(kind="period", quote=q) for q in stated],
    )
    model, ran = FakeModel(written.model_dump(mode="json") | (edit or {})), []
    with following(before):
        found = answer(
            question,
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *a: ran.append(a[1]) or result_rows(),
            today=D(2026, 10, 5),
        )
    return ran, model.calls, found


@pytest.mark.parametrize(
    ("question", "quote"),
    [
        ("그 달 매출을 국가별로 나눠 줘", "그 달"),
        ("By country, what did we sell that month?", "that month"),
        ("その月の売上を国別に見せて", "その月"),
        # No period said again: the words of the question before it, or none.
        ("국가별로 나눠 줘", "2026년 6월"),
        ("국가별로 나눠 줘", None),
    ],
)
def test_the_days_of_the_answer_before_it_are_a_follow_up_s_own(question, quote):
    """Such a period, written right, was sent back for its words and then refused
    (period.unstated): the days are the conversation's, not the model's."""
    ran, calls, found = _follow_up(question, OF_JUNE, JUNE, quote)
    assert len(calls) == 1 and not found.fallthrough
    assert len(ran) == 1 and "2026-06-01" in ran[0] and "2026-06-30" in ran[0]
    # The same words with no answer before them say no days.
    ran, _, found = _follow_up(question, None, JUNE, quote)
    assert ran == [] and [f.kind for f in found.fallthrough] == ["period.unstated"]


def test_days_carried_are_those_of_the_answer_before_and_no_others():
    refused = ["period.unstated"]
    # Another month than the answer's is the writer's own.
    ran, _, found = _follow_up("그 달 매출", OF_JUNE, MAY, "그 달")
    assert ran == [] and [f.kind for f in found.fallthrough] == refused
    # A period this question says for itself is not the one before: no date is of it.
    ran, _, found = _follow_up("7월은 국가별로 어때?", OF_JUNE, JUNE, "2026년 6월", ["7월"])
    assert ran == [] and [f.kind for f in found.fallthrough] == ["period.unheld"]
    # An answer another path wrote holds no days here, but its question says them.
    elsewhere = replace(OF_JUNE, engine="direct", spec=None)
    ran, calls, found = _follow_up("국가별로 나눠 줘", elsewhere, JUNE, "2026년 6월")
    assert len(ran) == 1 and len(calls) == 1 and not found.fallthrough
    ran, _, found = _follow_up("그 달 매출", elsewhere, JUNE, "그 달")
    assert ran == [] and [f.kind for f in found.fallthrough] == refused


BY_COUNTRY = {"part": "grain", "previous": "", "now": "country"}
EDITS = {"edits_previous": True, "changed": [BY_COUNTRY]}
THAT_MONTH = [
    ("그 달 매출을 국가별로 나눠 줘", "그 달"),
    ("By country, what did we sell in that month?", "that month"),
    ("その月の売上を国別に見せて", "その月"),
]


@pytest.mark.parametrize(("question", "words"), THAT_MONTH)
def test_an_edit_that_lists_no_change_of_period_keeps_the_days_its_words_name(question, words):
    """The writer lists the question's words for a period and writes the days with the words of
    the question before: right, and read again for the words nothing holds (2026-12-27)."""
    ran, calls, found = _follow_up(question, OF_JUNE, JUNE, "2026년 6월", [words], EDITS)
    assert len(calls) == 1 and not found.fallthrough
    assert len(ran) == 1 and "2026-06-01" in ran[0] and "2026-06-30" in ran[0]
    # What it says of nothing changed is no change of the period either.
    ran, calls, _ = _follow_up(
        question, OF_JUNE, JUNE, None, [words], {"edits_previous": True, "changed": []}
    )
    assert len(ran) == len(calls) == 1


@pytest.mark.parametrize(
    ("days", "words", "edit", "refused"),
    [
        # It lists a period among what it changed, and writes the one before.
        (
            JUNE,
            "그 다음 달",
            {**EDITS, "changed": [BY_COUNTRY, {"part": "period", "now": "그 다음 달"}]},
            "period.unstated",
        ),
        # Other days than the answer's are its own, a part of them too.
        (MAY, "그 달", EDITS, "period.unstated"),
        ((JUNE[0], D(2026, 6, 15)), "그 달", EDITS, "period.unstated"),
        ((D(2026, 6, 16), JUNE[1]), "그 달", EDITS, "period.unstated"),
        # Words that write a number say days of their own, and no date is of them.
        (JUNE, "7월", EDITS, "period.unheld"),
        (JUNE, "七月", EDITS, "period.unheld"),
        (JUNE, "July", EDITS, "period.unheld"),
        (JUNE, "in jul", EDITS, "period.unheld"),
        # A question of its own, or one whose writer does not say, keeps nothing.
        (JUNE, "그 달", {"edits_previous": False, "changed": []}, "period.unstated"),
        (JUNE, "그 달", None, "period.unstated"),
    ],
)
def test_no_other_words_for_a_period_are_taken_for_the_days_before(days, words, edit, refused):
    question = f"{words} 매출을 국가별로 나눠 줘"
    ran, calls, found = _follow_up(question, OF_JUNE, days, "2026년 6월", [words], edit)
    # An edit of other days is told first that it drops the answer's.
    assert ran == [] and len(calls) == (2 if days == JUNE else 3)
    assert [f.kind for f in found.fallthrough] == [refused]


def test_the_word_for_a_quarter_writes_no_number_of_its_own():
    """四半期 is written with a 四: "that quarter" was read as days of the question's own."""
    days, said = (D(2026, 4, 1), D(2026, 6, 30)), "2026年第2四半期"
    spring = replace(
        OF_JUNE,
        question=f"{said}の売上",
        spec=by_country(period=Period(start=days[0], end=days[1], quote=said)),
    )
    ran, calls, found = _follow_up(
        "その四半期の売上を国別に見せて", spring, days, said, ["その四半期"], EDITS
    )
    assert len(calls) == len(ran) == 1 and not found.fallthrough
    assert "2026-04-01" in ran[0] and "2026-06-30" in ran[0]
    # One it numbers is a quarter of its own.
    for words in ("第三四半期", "第3四半期"):
        ran, calls, found = _follow_up(f"{words}の売上は?", spring, days, said, [words], EDITS)
        assert ran == [] and [f.kind for f in found.fallthrough] == ["period.unheld"]


def test_an_agent_s_rewording_keeps_the_days_the_person_s_words_name():
    """An agent asking "그 달(30일간)" for a person who said "그 달": the length is its own."""
    from core.query.service_choice import asked_by_person

    spec = by_country(
        period=Period(start=JUNE[0], end=JUNE[1], quote="2026년 6월"),
        stated=[Stated(kind="period", quote=q) for q in ("그 달", "30일간")],
    )
    agent, edit = "그 달(30일간) 매출을 국가별로", edit_of(EDITS)
    with following(OF_JUNE):
        assert others_said(agent, spec) == ["30일간"]
        for person in ("그 달은 국가별로 어때?", "그 달(30일간)은 국가별로 어때?"):
            with asked_by_person(person):
                assert others_said(agent, spec) == (["30일간"] if "30" in person else [])
                assert not days_not_stated(agent, spec, edit)
                assert days_not_stated(agent, spec)


def test_an_answer_of_no_days_leaves_none_to_keep():
    for before in (None, replace(OF_JUNE, spec=by_country())):
        ran, _, _ = _follow_up("그 달 매출", before, JUNE, "2026년 6월", ["그 달"], EDITS)
        assert ran == []


def test_the_writer_of_the_days_before_is_told_to_keep_them_in_the_question_s_words():
    """Read again it says them with this question's own words, and is answered; days that are
    not that answer's are no days to keep."""
    question, words = THAT_MONTH[0]

    def reading(days, quote):
        return by_country(
            period=Period(start=days[0], end=days[1], quote=quote),
            stated=[Stated(kind="period", quote=words)],
        ).model_dump(mode="json")

    for first, quote, told in ((JUNE, "2026년 6월", True), (MAY, words, False)):
        model, ran = Readings(reading(first, quote), reading(JUNE, words)), []
        with following(OF_JUNE):
            found = answer(
                question,
                SNAPSHOT,
                client=model,
                model_id="m",
                run_sql=lambda *a, ran=ran: ran.append(a[1]) or result_rows(),
                today=D(2026, 10, 5),
            )
        assert len(model.calls) == 2 and len(ran) == 1 and not found.fallthrough
        again = json.dumps(model.calls[1]["messages"], ensure_ascii=False)
        assert ("날짜는 그대로 두고, quote에 이 질문이" in again) is told


def test_days_a_follow_up_says_itself_keep_its_words():
    """The plan holds a quote to the question's own words: days carried from the answer before
    have none, and days the question says are held to it, the same as that answer's or not."""
    said = "2026년 6월"
    ran, _, found = _follow_up(f"{said} 매출을 국가별로 나눠 줘", OF_JUNE, JUNE, said)
    assert len(ran) == 1 and found.spec.period.quote == said
    ran, _, found = _follow_up("국가별로 나눠 줘", OF_JUNE, JUNE, said)
    assert len(ran) == 1 and found.spec.period.quote is None
    # With no answer before it nothing is carried, nor where the spec is of no days.
    alone = by_country(period=Period(start=JUNE[0], end=JUNE[1], quote=said))
    assert as_carried("그 달 매출", alone) is alone
    with following(OF_JUNE):
        assert not carried(by_country())


def _days_told(found) -> list[tuple[str, str]]:
    return [(n.params["start"], n.params["end"]) for n in found.notes if n.code == "period.range"]


@pytest.mark.parametrize("asked", ["국가별로 나눠 줘", "7월은?", "What about July?", "7月は?"])
def test_the_days_of_the_answer_before_are_told_where_no_words_say_them(asked):
    """Asked "and July?" of June's, a spec written of June again gave June's figure, and nothing
    beside it said of which days it was (2026-12-27)."""
    ran, _, found = _follow_up(asked, OF_JUNE, JUNE, "2026년 6월")
    assert len(ran) == 1 and _days_told(found) == [("2026-06-01", "2026-06-30")]
    # Those of an answer another path wrote, which its question says.
    elsewhere = replace(OF_JUNE, engine="direct", spec=None)
    ran, _, found = _follow_up(asked, elsewhere, JUNE, "2026년 6월")
    assert len(ran) == 1 and _days_told(found) == [("2026-06-01", "2026-06-30")]


def test_days_a_question_says_itself_are_its_answer_s_read_alone():
    said = "2026년 6월"
    for before in (None, OF_JUNE):
        ran, _, found = _follow_up(f"{said} 매출을 국가별로 나눠 줘", before, JUNE, said)
        assert len(ran) == 1 and _days_told(found) == []


def _averaged(within: Period | None, **more) -> QuerySpec:
    """The average of the countries' sales: the days are of the rows counted within."""
    return QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(metric="dw.sales.revenue", label="매출")],
            dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
            period=within,
        ),
        measures=[Measure(aggregation="avg", table="over", column="m0", label="국가 평균 매출")],
        **more,
    )


def _asked_over(question, before, *readings):
    """The answer to a question whose writer reads it so, each reading in turn (a spec, or one
    with its record of an edit): the SQL that ran, the model's calls, the answer."""
    written = [
        spec.model_dump(mode="json") | edit
        for spec, edit in (r if isinstance(r, tuple) else (r, {}) for r in readings)
    ]
    model, ran = Readings(*written), []
    one = QueryResult(columns=["m0"], rows=[["12"]], scanned_bytes=0)
    with following(before):
        found = answer(
            question,
            SNAPSHOT,
            client=model,
            model_id="m",
            run_sql=lambda *a: ran.append(a[1]) or one,
            today=D(2026, 10, 5),
        )
    return ran, model.calls, found


def _of(days, quote: str | None) -> Period:
    return Period(start=days[0], end=days[1], quote=quote)


# The answer before, its days the question's or those of the rows it counts within.
WITHIN_JUNE = replace(OF_JUNE, spec=_averaged(_of(JUNE, "2026년 6월")))


@pytest.mark.parametrize("before", [OF_JUNE, WITHIN_JUNE], ids=["the question's", "within it"])
@pytest.mark.parametrize("quote", ["2026년 6월", "그 달", None])
def test_the_days_of_the_rows_counted_within_are_the_answer_s_before_too(before, quote):
    """Written so and right, they quoted words of the question before, which no check of the
    question's days read and the plan then refused (2026-12-27: a team's scores averaged for
    each person, asked of "that quarter")."""
    ran, calls, found = _asked_over("그 달 국가 평균 매출은?", before, _averaged(_of(JUNE, quote)))
    assert len(calls) == len(ran) == 1 and not found.fallthrough
    assert "2026-06-01" in ran[0] and "2026-06-30" in ran[0]
    assert found.spec.over.period == _of(JUNE, None)
    assert _days_told(found) == [("2026-06-01", "2026-06-30")]
    # A question of its own holds them to its own words, as it does its own days.
    ran, calls, found = _asked_over("그 달 국가 평균 매출은?", None, _averaged(_of(JUNE, quote)))
    assert ran == [] and len(calls) == 2
    assert [f.kind for f in found.fallthrough] == ["period.unstated"]


def test_days_of_the_rows_counted_within_are_held_to_the_question_s_words():
    own = _averaged(_of(JUNE, "2026년 6월"))
    for before in (None, OF_JUNE):
        ran, calls, found = _asked_over("2026년 6월 국가 평균 매출은?", before, own)
        assert len(calls) == len(ran) == 1 and found.spec.over.period.quote == "2026년 6월"
    # Other days than the answer's before are its writer's own.
    for quote in ("그 달", None):
        may = _averaged(_of(MAY, quote))
        ran, calls, found = _asked_over("그 달 국가 평균 매출은?", OF_JUNE, may)
        assert ran == [] and len(calls) == 2, quote
        assert [f.kind for f in found.fallthrough] == ["period.unstated"]


def test_every_period_a_spec_counts_by_is_held():
    """The question's and the one within: one said and the other not is not said."""
    asked, said, unsaid = "2026년 6월 국가 평균 매출", _of(JUNE, "2026년 6월"), _of(MAY, None)
    for own, within, sent in (
        (said, None, False),
        (said, said, False),
        (said, unsaid, True),
        (unsaid, said, True),
        (None, unsaid, True),
        (None, None, False),
    ):
        assert days_not_stated(asked, _averaged(within, period=own)) is sent, (own, within)
    # One of no number is held by a figure of the rows within that is counted in it.
    listed = [Stated(kind="period", quote="그 전달")]
    against = _averaged(said, stated=listed)
    assert days_not_stated("2026년 6월과 그 전달의 국가 평균 매출", against)
    before = against.over.measures[0].model_copy(update={"period_shift": "previous"})
    against.over.measures.append(before)
    assert not days_not_stated("2026년 6월과 그 전달의 국가 평균 매출", against)
    # A period said relative to now is its kind, which code finds: nothing of it is held here.
    relative = _averaged(unsaid, period_relative=rel("last_month"))
    assert not days_not_stated(asked, relative)
    # As the answer's before, each of them is.
    with following(WITHIN_JUNE):
        assert carried(_averaged(_of(JUNE, None))) and not carried(_averaged(None))
        assert carried(_averaged(_of(JUNE, None), period=_of(JUNE, None)))
        assert not carried(_averaged(_of(JUNE, None), period=_of(MAY, None)))
        assert not carried(_averaged(_of(MAY, None), period=_of(JUNE, None)))


def test_a_period_listed_is_held_by_the_days_of_the_rows_counted_within():
    listed = {"stated": [Stated(kind="period", quote="그 달")]}
    within = _averaged(_of(JUNE, "2026년 6월"), **listed)
    # An edit that lists no change of the period keeps them, asked once.
    ran, calls, _ = _asked_over("그 달 국가 평균 매출은?", WITHIN_JUNE, (within, EDITS))
    assert len(ran) == len(calls) == 1
    # One that does not say so is asked for the question's words, told to keep the days.
    again = _averaged(_of(JUNE, "그 달"), **listed)
    ran, calls, found = _asked_over("그 달 국가 평균 매출은?", WITHIN_JUNE, within, again)
    assert len(calls) == 2 and len(ran) == 1 and not found.fallthrough
    told = json.dumps(calls[1]["messages"], ensure_ascii=False)
    assert "날짜는 그대로 두고, quote에 이 질문이" in told
    # Two periods listed and one of them held: the other is not, whichever holds the first.
    two = {"stated": [Stated(kind="period", quote=q) for q in ("2026년 6월", "2026년 5월")]}
    asked, june = "2026년 6월과 2026년 5월 국가 평균 매출", _of(JUNE, "2026년 6월")
    assert others_said(asked, _averaged(june, **two)) == ["2026년 5월"]
    # The days of a population counted within hold what is listed for them.
    counted = _averaged(june, **two)
    counted.over.rows_in = [RowsIn(table="dw.sales", period=_of(MAY, "2026년 5월"))]
    assert others_said(asked, counted) == []
    of_a_figure = _averaged(june, **two)
    of_a_figure.over.measures[0].rows_in = counted.over.rows_in
    assert others_said(asked, of_a_figure) == []
    of_a_class = _averaged(june, **two)
    of_a_class.over.dimensions[0].rows_in = counted.over.rows_in[0]
    assert others_said(asked, of_a_class) == []


def test_the_words_kept_name_the_days_before_beside_others_the_question_says():
    """ "그 달" is the month of the answer before, wherever the spec counts by it; the other
    period is held to the question's own words all the same."""
    words = {"stated": [Stated(kind="period", quote="그 달")]}
    june, edit = _of(JUNE, "2026년 6월"), edit_of(EDITS)
    with following(OF_JUNE):
        for quote, sent in (("2026년 5월", False), ("그 달", True)):
            spec = _averaged(_of(MAY, quote), period=june, **words)
            assert days_not_stated("그 달과 2026년 5월의 평균 매출", spec, edit) is sent, quote


def test_only_the_words_of_days_carried_are_left_out():
    said, kept = _of(JUNE, "2026년 6월"), _of(JUNE, None)
    with following(OF_JUNE):
        both = as_carried("국가 평균 매출", _averaged(said, period=said))
        assert (both.period, both.over.period) == (kept, kept)
        # The question's and those within, the same days: told once, and each that is another.
        assert len(carried_said("국가 평균 매출", _averaged(said, period=said))) == 1
        assert carried_said("2026년 6월 국가 평균 매출", _averaged(said, period=said)) == []
        assert carried_said("국가 평균 매출", _averaged(_of(MAY, "2026년 5월"))) == []
        assert as_carried("국가 평균 매출", _averaged(None, period=said)).period == kept
        # Those the question says for itself, those of no words, and none: as they were.
        for asked, spec in (
            ("2026년 6월 국가 평균 매출", _averaged(said, period=said)),
            ("국가 평균 매출", _averaged(kept)),
            ("국가 평균 매출", _averaged(None)),
            ("국가 평균 매출", _averaged(_of(MAY, "2026년 5월"))),
        ):
            assert as_carried(asked, spec) is spec


def _sales(**days) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")], **days
    )


SALES_OF_JUNE = replace(OF_JUNE, spec=_sales(period=_of(JUNE, "2026년 6월")))
MOVED = {"edits_previous": True, "changed": [{"part": "period", "previous": "6월", "now": "7월"}]}
KEPT = {"edits_previous": True, "changed": []}


@pytest.mark.parametrize("asked", ["7월은?", "What about July?", "7月は?"])
def test_a_period_said_to_be_changed_and_left_as_it_was_is_sent_back_once(asked):
    """Asked "and July?" of June's, its writer said that it changed the period and wrote June
    again: June's figure was the answer."""
    june, july = _sales(period=_of(JUNE, None)), _sales(period_relative=rel("named", month=7))
    ran, calls, found = _asked_over(asked, SALES_OF_JUNE, (june, MOVED), (july, MOVED))
    assert len(calls) == 2 and len(ran) == 1 and "2026-07-01" in ran[0]
    assert "[edit.unmoved]" in json.dumps(calls[1]["messages"], ensure_ascii=False)
    assert found.status == "answered" and _days_told(found) == []
    # Written of June again, listed or not: June's, and the answer says so.
    for edit in (MOVED, KEPT):
        ran, calls, found = _asked_over(asked, SALES_OF_JUNE, (june, MOVED), (june, edit))
        assert found.status == "answered" and len(calls) == 2 and len(ran) == 1
        assert _days_told(found) == [("2026-06-01", "2026-06-30")]
    # Listed as the question's own too, it is told how to write one said with no year.
    listed = [Stated(kind="period", quote=asked.strip("은는は?"))]
    both = (june.model_copy(update={"stated": listed}), MOVED)
    _, calls, found = _asked_over(asked, SALES_OF_JUNE, both, (july, MOVED))
    told = json.dumps(calls[1]["messages"], ensure_ascii=False)
    assert found.status == "answered" and len(calls) == 2
    assert "연도 없는 날짜(7월, 7월 3일)는" in told and "[edit.unmoved]" not in told
    # Days of no one's after it are asked of once, and refused.
    may = _sales(period=_of(MAY, None))
    ran, calls, found = _asked_over(asked, SALES_OF_JUNE, (june, MOVED), (may, MOVED))
    assert ran == [] and len(calls) == 3
    assert [f.kind for f in found.fallthrough] == ["period.unstated"]


def test_a_period_said_to_be_given_to_an_answer_of_every_day_and_not_written_is_sent_back_once():
    """Of all there are, then "and July?", said to be changed and written with no period: told so
    once, whatever the reading after it is told of."""
    of_all, july = replace(OF_JUNE, spec=_sales()), _sales(period_relative=rel("named", month=7))
    listed = _sales(stated=[Stated(kind="period", quote="7월")])
    ran, calls, found = _asked_over(
        "7월은?", of_all, (_sales(), MOVED), (listed, MOVED), (july, MOVED)
    )
    assert found.status == "answered" and len(ran) == 1 and "2026-07-01" in ran[0]
    told = [json.dumps(c["messages"], ensure_ascii=False) for c in calls]
    assert ["[edit.unmoved]" in t for t in told] == [False, True, False]
    assert ["'7월'" in t for t in told] == [False, False, True]


TOLD_OF_DAYS = "질문이 연도와 함께 날짜로 말하지 않은 기간의 날짜를 period에 적었습니다"


def _june_s(quote: str | None, *words: str, **more) -> QuerySpec:
    return _sales(
        period=_of(JUNE, quote), stated=[Stated(kind="period", quote=w) for w in words], **more
    )


# Of a column there is none of: read again for that, and told nothing of its days.
MISNAMED = _june_s(None, filters=[Condition(table="dw.sales", column="nation", op="=", value="KR")])


@pytest.mark.parametrize("edit", [{}, KEPT | {"edits_previous": False}, KEPT], ids=str)
@pytest.mark.parametrize(("question", "words"), THAT_MONTH)
def test_days_are_asked_of_once_whichever_reading_writes_them(question, words, edit):
    """A second reading, the first sent back for something else, was refused for the days of the
    answer before under the words of the question before: its writer had been told nothing of
    them (2026-12-28: so had none of the 6 refused for it in 1,080 turns of business questions,
    2 of them left with no answer)."""
    quoted, said = _june_s("2026년 6월", words), _june_s(words, words)
    ran, calls, found = _asked_over(question, OF_JUNE, MISNAMED, (quoted, edit), (said, edit))
    # An edit that lists no change of period keeps them, and none is asked of.
    asked = [False, False] if edit == KEPT else [False, False, True]
    told = [json.dumps(c["messages"][-1], ensure_ascii=False) for c in calls]
    assert [TOLD_OF_DAYS in t for t in told] == asked
    assert found.status == "answered" and not found.fallthrough and len(ran) == 1
    assert "2026-06-01" in ran[0] and "2026-06-30" in ran[0]
    assert _days_told(found) == [("2026-06-01", "2026-06-30")]


@pytest.mark.parametrize(("question", "words"), THAT_MONTH)
def test_days_written_so_again_once_asked_of_are_not_answered(question, words):
    quoted = _june_s("2026년 6월", words)
    others = _june_s(None, words).model_copy(update={"period": _of(MAY, words)})
    for again in (quoted, others):
        for before, calls_made in (((MISNAMED,), 3), ((), 2)):
            ran, calls, found = _asked_over(question, OF_JUNE, *before, quoted, again)
            assert ran == [] and len(calls) == calls_made
            assert [f.kind for f in found.fallthrough] == ["period.unstated"]


def test_a_period_changed_or_not_said_to_be_is_not_sent_back_for_it():
    june, july = _of(JUNE, None), _of((D(2026, 7, 1), D(2026, 7, 31)), "2026년 7월")
    for asked, spec, edit in (
        ("2026년 7월은?", _sales(period=july), MOVED),
        ("7월은?", _sales(period_relative=rel("named", month=7)), MOVED),
        ("그 달 매출은?", _sales(period=june), KEPT),
        # The same days, said by this question itself in place of "last month".
        ("2026년 6월은?", _sales(period=_of(JUNE, "2026년 6월")), MOVED),
        # A question of its own is no edit of the answer before.
        ("그 달은?", _sales(period=june), MOVED | {"edits_previous": False}),
    ):
        ran, calls, found = _asked_over(asked, SALES_OF_JUNE, (spec, edit))
        assert found.status == "answered" and len(ran) == len(calls) == 1, asked


def test_a_relative_word_beside_its_date_is_answered_on_that_date_at_once():
    """The words "어제(2026-07-31)" written as that day with their quote are
    answered on it, not read again nor refused (period.unstated)."""
    written = by_country(period=Period(start=JUL_END, end=JUL_END, quote="2026-07-31"))
    model = FakeModel(written.model_dump(mode="json"))
    ran: list[str] = []
    found = answer(
        "어제(2026-07-31) 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *a: ran.append(a[1]) or result_rows(),
        today=D(2026, 10, 14),
    )
    assert len(model.calls) == 1 and not found.fallthrough
    assert len(ran) == 1 and "2026-07-31" in ran[0]


def test_a_range_of_days_without_its_year_is_named_and_found_by_code():
    found, said = resolved(
        SNAPSHOT,
        by_country(
            period_relative=RelativePeriod(
                relative="named_range", month=7, day=13, to_month=7, to_day=19
            )
        ),
        D(2026, 9, 24),
    )
    assert found.period == Period(start=D(2026, 7, 13), end=D(2026, 7, 19))
    assert [n.text for n in said] == ["7월 13일~7월 19일(2026-07-13~2026-07-19) 기준입니다."]


def test_a_spec_given_again_is_not_asked_its_days_again():
    """A replayed spec (written before, stored without a quote) is compiled as it was."""
    from core.query.engines import ReplayEngine

    stored = by_country(period=Period(start=D(2026, 7, 1), end=D(2026, 7, 29)))
    found = answer(
        "7월 국가별 매출",
        SNAPSHOT,
        client=None,
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
        engine=ReplayEngine(stored),
    )
    assert found.status == "answered" and found.fallthrough == []
    # Nor are they taken for those of the answer before it: words it quotes are its question's.
    quoted = by_country(period=Period(start=JUNE[0], end=JUNE[1], quote="2026년 6월"))
    with following(OF_JUNE):
        found = answer(
            "국가별로 나눠 줘",
            SNAPSHOT,
            client=None,
            model_id="m",
            run_sql=lambda *a: result_rows(),
            today=D(2026, 10, 5),
            engine=ReplayEngine(quoted),
        )
    assert [f.code for f in found.fallthrough] == ["period.quote_not_asked"]


@pytest.mark.parametrize(
    "kind, fields",
    [
        ("named", {"month": 7}),
        ("named", {"month": 7, "day": 3}),
        ("named_range", {"month": 7, "day": 1, "to_month": 7, "to_day": 15}),
        ("today", {}),
        ("yesterday", {}),
        ("this_week", {}),
        ("last_week", {}),
        ("this_month", {}),
        ("this_year", {}),
        ("last_year", {}),
        ("last_n_days", {"n": 7}),
        ("last_n_months", {"n": 3}),
    ],
)
def test_other_relative_periods_use_the_question_clock(kind, fields):
    asked = D(2026, 10, 5)
    r = RelativePeriod(relative=kind, **fields)
    found = clock_of(r, SNAPSHOT, by_country(period_relative=r), asked)
    assert found == asked  # dw.sales holds to 07-29; availability never changes the request


def test_a_month_by_name_past_the_data_is_its_whole_month_said_to_be_of_the_days_held():
    """The question "7월" asked on 10-05 is July whole, not the data's days 07-01..07-29 said as the
    month's; the answer says the part held."""
    july = by_country(period_relative=RelativePeriod(relative="named", month=7))
    found, said = resolved(SNAPSHOT, july, D(2026, 10, 5))
    assert found.period == Period(start=D(2026, 7, 1), end=D(2026, 7, 31))
    assert [n.text for n in said] == [
        "7월(2026-07-01~2026-07-31) 기준입니다.",
        "데이터가 2026-07-29까지만 있어 2026-07-01~2026-07-29의 값입니다.",
    ]
    # A day or a month the data holds whole says nothing more.
    day = by_country(period_relative=RelativePeriod(relative="named", month=7, day=29))
    assert [n.code for n in resolved(SNAPSHOT, day, D(2026, 10, 5))[1]] == ["period.relative"]
    june = by_country(period_relative=RelativePeriod(relative="named", month=6))
    assert [n.code for n in resolved(SNAPSHOT, june, D(2026, 10, 5))[1]] == ["period.relative"]
    # A month the data holds none of yet: none of its days.
    sept = by_country(period_relative=RelativePeriod(relative="named", month=9))
    assert [n.code for n in resolved(SNAPSHOT, sept, D(2026, 10, 5))[1]] == [
        "period.relative",
        "period.no_data",
    ]


def test_the_answer_says_the_part_held_once():
    july = by_country(period_relative=RelativePeriod(relative="named", month=7))
    found = answer(
        "7월 국가별 매출",
        SNAPSHOT,
        client=FakeModel(july.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
    )
    assert found.status == "answered"
    assert [n.code for n in found.notes].count("period.covered_until") == 1


def test_a_stale_hint_of_the_newest_data_never_moves_the_days_code_finds():
    """Freshness can change the coverage note, never the period the person asked."""
    import json as _json

    def held_until(day: str):
        tables = [
            t.model_copy(update={"latest_partition": {k: day for k in t.latest_partition}})
            if t.latest_partition
            else t
            for t in SNAPSHOT.tables
        ]
        return SNAPSHOT.model_copy(update={"tables": tables})

    hinted, measured = held_until("2026-07-20"), held_until("2026-07-29")
    yesterday = by_country(period_relative=RelativePeriod(relative="yesterday"))
    model = FakeModel(yesterday.model_dump(mode="json"))
    found = answer(
        "어제 국가별 매출",
        hinted,
        client=model,
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
        fresh=lambda over: measured,
    )
    assert found.status == "answered"
    assert found.spec.period == Period(start=D(2026, 10, 4), end=D(2026, 10, 4))
    assert (
        next(n for n in found.notes if n.code == "period.no_data").params["newest"] == "2026-07-29"
    )
    # The model was asked with the hint, the data's last day as kept.
    payload = _json.loads(model.calls[0]["messages"][-1]["content"][0]["text"])
    assert payload["data_until"] == "2026-07-20"
    # Without a fresh measurement, yesterday stays yesterday.
    alone = answer(
        "어제 국가별 매출",
        hinted,
        client=FakeModel(yesterday.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
    )
    assert alone.spec.period == found.spec.period


def test_a_month_by_name_with_a_stale_hint_says_the_part_held_on_the_measured_day():
    """The question "7월" asked on 10-05, the model shown 07-20 as the data's
    last day, the data measured to 07-29: July whole, said held to 07-29, never 07-20."""

    def held_until(day: str):
        tables = [
            t.model_copy(update={"latest_partition": {k: day for k in t.latest_partition}})
            if t.latest_partition
            else t
            for t in SNAPSHOT.tables
        ]
        return SNAPSHOT.model_copy(update={"tables": tables})

    hinted, measured = held_until("2026-07-20"), held_until("2026-07-29")
    july = by_country(period_relative=RelativePeriod(relative="named", month=7))
    found = answer(
        "7월 국가별 매출",
        hinted,
        client=FakeModel(july.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
        fresh=lambda over: measured,
    )
    assert found.spec.period == Period(start=D(2026, 7, 1), end=D(2026, 7, 31))
    covered = [n.text for n in found.notes if n.code == "period.covered_until"]
    assert covered == ["데이터가 2026-07-29까지만 있어 2026-07-01~2026-07-29의 값입니다."]


ON_PAID = Period(
    start=D(2026, 7, 1),
    end=D(2026, 7, 15),
    quote="2026년 7월 1일~15일",
    column={"table": "dw.sales", "column": "payment_time"},
)


def _held_on(column: str):
    """A later path whose SQL holds `column` to the period's days."""
    told: list = []

    def later(text, snapshot, periods):
        told.append(periods)
        return PathAnswer(
            status="answered",
            sql=(
                f"SELECT country_cd, SUM(amt) FROM dw.sales WHERE {column} >= '2026-07-01' "
                f"AND {column} < '2026-07-16' GROUP BY 1"
            ),
            columns=["국가", "매출"],
            rows=[["KR", "10"]],
        )

    return later, told


def test_a_later_path_holds_the_period_on_the_column_the_question_s_spec_stated():
    """The spec stated its period on the payment time; a later path holding the partition
    day to those days instead passes to the next, which holds the column it was told;
    the answer says the column its SQL read (not a due date's count explained as one of
    order dates)."""
    wrong, told_wrong = _held_on("base_dt")
    right, told_right = _held_on("payment_time")
    found = answer(
        "2026년 7월 1일~15일 국가별 매출",
        SNAPSHOT,
        client=FakeModel(by_country(period=ON_PAID).model_dump(mode="json")),
        model_id="m",
        run_sql=_empty,
        today=D(2026, 9, 24),
        later=[LaterPath("ontop", wrong), LaterPath("direct", right)],
    )
    [(stated,)] = told_wrong
    assert told_right == told_wrong  # the next path is told the same column
    assert stated.column == "dw.sales.payment_time" and stated.payload()["column"]
    assert (stated.start, stated.end) == (D(2026, 7, 1), D(2026, 7, 15))
    assert found.engine == "direct" and found.rows == [["KR", "10"]]
    assert ("ontop", "period.column_differs") in [(f.engine, f.kind) for f in found.fallthrough]
    on = [n.text for n in found.notes if n.code == "period.on"]
    assert on and "payment_time" in on[0]
    # The last path holding another column is kept, its column said, not the stated one.
    kept = answer(
        "2026년 7월 1일~15일 국가별 매출",
        SNAPSHOT,
        client=FakeModel(by_country(period=ON_PAID).model_dump(mode="json")),
        model_id="m",
        run_sql=_empty,
        today=D(2026, 9, 24),
        later=[LaterPath("direct", _held_on("base_dt")[0])],
    )
    assert kept.engine == "direct"
    assert [n.text for n in kept.notes if n.code == "period.on"] == [
        "기간은 sales.base_dt 기준으로 셌습니다."
    ]


def test_the_period_columns_are_read_off_the_sql_that_ran():
    from core.query.period_columns import period_columns

    ontop = (
        'SELECT r3."name" FROM (SELECT t0."due_date" AS "due_date" FROM d.detail AS t0) AS r1 '
        "WHERE (CAST(REPLACE(CAST(r1.\"due_date\" AS VARCHAR), 'T', ' ') AS TIMESTAMP) >= "
        "CAST('2025-04-01 00:00:00' AS TIMESTAMP)) AND (CAST(r1.\"due_date\" AS TIMESTAMP) < "
        "CAST('2025-07-01 00:00:00' AS TIMESTAMP)) AND r1.\"qty\" > 5"
    )
    assert period_columns(ontop, D(2025, 4, 1), D(2025, 6, 30)) == {("d.detail", "due_date")}
    between = "SELECT 1 FROM t WHERE order_date BETWEEN DATE '2025-04-01' AND DATE '2025-06-30'"
    assert period_columns(between, D(2025, 4, 1), D(2025, 6, 30)) == {("t", "order_date")}
    assert period_columns("SELECT 1", D(2025, 4, 1), D(2025, 6, 30)) == set()


@pytest.mark.parametrize(
    ("question", "asked", "week"),
    [
        # 2026-09-30 is a Wednesday: the week from Monday 09-28 to Sunday 10-04.
        ("9월 마지막 주 업데이트 오류 수", last_week_of(9), (D(2026, 9, 28), D(2026, 10, 4))),
        ("9월의 마지막 주 업데이트 오류 수", last_week_of(9), (D(2026, 9, 28), D(2026, 10, 4))),
        # A month whose last week has not begun this year: last year's.
        ("12월 마지막 주 매출", last_week_of(12), (D(2025, 12, 29), D(2026, 1, 4))),
    ],
)
def test_a_month_s_last_week_is_the_calendar_week_holding_its_last_day(question, asked, week):
    """The words "9월 마지막 주" are the month's last week, not the last seven days."""
    spec = by_country(period_relative=asked)
    read, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), question)
    assert (read.period.start, read.period.end) == week and read.period_relative is None
    assert [n.code for n in said] == ["period.month_last_week"]
    assert f"{week[0]}~{week[1]}" in said[0].text


def test_the_week_before_a_month_s_last_week_is_said_too():
    spec = by_country(period_relative=last_week_of(9, week_before=True))
    _, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), "9월 마지막 주와 그 전주 오류 수 비교")
    assert [n.code for n in said] == ["period.month_last_week", "period.week_before"]
    assert "2026-09-21~2026-09-27" in said[1].text


def test_a_month_s_last_week_is_compiled_as_the_calendar_week_whatever_the_model_wrote():
    """Its own days for it are read again (they quote no year), then its kind is the week."""
    ran: list[str] = []

    def run(*args):
        ran.append(args[1])
        return result_rows()

    written = by_country(period=Period(start=D(2026, 9, 24), end=D(2026, 9, 30)))
    found = answer(
        "9월 마지막 주 국가별 매출",
        SNAPSHOT,
        client=Readings(
            written.model_dump(mode="json"),
            by_country(period_relative=last_week_of(9)).model_dump(mode="json"),
        ),
        model_id="m",
        run_sql=run,
        today=D(2026, 10, 8),
    )
    assert ran and ("2026-09-28" in ran[0] or "20260928" in ran[0])
    assert "period.month_last_week" in {n.code for n in found.notes}


def test_a_same_named_date_of_another_table_is_another_column():
    """The period stated on the headers' created_at, the SQL holding
    the details' created_at to its days: another column, passed on."""
    from test_query_semantics import column, snapshot, table

    from core.query.answer import Answer, _period_column_read, _periods_on
    from core.query.spec import ColumnRef, QuerySpec

    known = snapshot(
        [
            table(
                name,
                [column("id", "string", "identifier"), column("created_at", "timestamp", "time")],
            )
            for name in ("db.headers", "db.details")
        ]
    )
    period = Period(
        start=D(2025, 4, 1),
        end=D(2025, 6, 30),
        column=ColumnRef(table="db.headers", column="created_at"),
    )
    first = Answer(
        question="q", status="not_answerable", knowledge_version=1,
        spec=QuerySpec(answerable=True, period=period),
    )  # fmt: skip
    _, stated = _periods_on(known, first)

    def held(alias: str) -> PathAnswer:
        return PathAnswer(
            status="answered",
            sql=(
                "SELECT count(*) FROM db.headers h JOIN db.details d ON h.id = d.id "
                f"WHERE {alias}.created_at >= TIMESTAMP '2025-04-01 00:00:00' "
                f"AND {alias}.created_at < TIMESTAMP '2025-07-01 00:00:00'"
            ),
            columns=["n"],
            rows=[["51"]],
        )

    _, wrong = _period_column_read(known, held("d"), period, stated)
    assert wrong is not None and "details" in wrong
    _, right = _period_column_read(known, held("h"), period, stated)
    assert right is None


def test_a_date_column_is_followed_through_star_derived_tables_and_unions():
    """The details' created_at read through `(SELECT * ...)` or a UNION keeps its table:
    not a column of no table, taken for the headers' created_at stated."""
    from test_query_semantics import column, snapshot, table

    from core.query.answer import Answer, _period_column_read, _periods_on
    from core.query.period_columns import period_columns
    from core.query.spec import ColumnRef, QuerySpec

    names = ("db.headers", "db.details", "db.old_details")
    known = snapshot(
        [
            table(
                name,
                [
                    column("id", "string", "identifier"),
                    column("header_id", "string", "identifier"),
                    column("created_at", "timestamp", "time"),
                ],
            )
            for name in names
        ]
    )
    columns = {"db": {n.split(".")[1]: ["id", "header_id", "created_at"] for n in names}}
    period = Period(
        start=D(2025, 4, 1),
        end=D(2025, 6, 30),
        column=ColumnRef(table="db.headers", column="created_at"),
    )
    first = Answer(
        question="q", status="not_answerable", knowledge_version=1,
        spec=QuerySpec(answerable=True, period=period),
    )  # fmt: skip
    _, stated = _periods_on(known, first)
    held = " WHERE d.created_at BETWEEN DATE '2025-04-01' AND DATE '2025-06-30'"
    star = (
        "SELECT count(*) FROM db.headers h JOIN (SELECT * FROM db.details) d ON h.id = d.header_id"
    )
    union = (
        "SELECT count(*) FROM db.headers h JOIN (SELECT header_id, created_at FROM db.details"
        " UNION ALL SELECT header_id, created_at FROM db.old_details) d ON h.id = d.header_id"
    )
    cte = (
        "WITH d AS (SELECT * FROM db.details)"
        " SELECT count(*) FROM db.headers h JOIN d ON h.id = d.header_id"
    )
    days = (D(2025, 4, 1), D(2025, 6, 30))
    assert period_columns(star + held, *days, columns) == {("db.details", "created_at")}
    assert period_columns(cte + held, *days, columns) == {("db.details", "created_at")}
    assert period_columns(union + held, *days) == {
        ("db.details", "created_at"),
        ("db.old_details", "created_at"),
    }

    def read(sql: str) -> str | None:
        got = PathAnswer(status="answered", sql=sql, columns=["n"], rows=[["1"]])
        return _period_column_read(known, got, period, stated)[1]

    for wrong in (star, union, cte):
        assert read(wrong + held) is not None, wrong
    # The headers' own created_at through a star stays confirmed.
    mine = "SELECT count(*) FROM (SELECT * FROM db.headers) d"
    assert read(mine + held) is None
    # A created_at no table is told of (two tables have one) confirms nothing.
    bare = (
        "SELECT count(*) FROM db.headers h JOIN db.details d ON h.id = d.id"
        " WHERE created_at BETWEEN DATE '2025-04-01' AND DATE '2025-06-30'"
    )
    assert period_columns(bare, *days, columns) == {("", "created_at")}
    assert read(bare) is not None and "확인하지 못했습니다" in read(bare)


def test_a_month_s_last_week_of_a_year_the_question_states_keeps_that_year():
    """The words "2025년 9월 마지막 주" asked in 2026 are 2025's, not 2026's; a year the
    question does not write is not its."""
    stated = by_country(period_relative=last_week_of(9, year=2025))
    read, said = resolved(SNAPSHOT, stated, D(2026, 10, 22), "2025년 9월 마지막 주 주문 수")
    assert (read.period.start, read.period.end) == (D(2025, 9, 29), D(2025, 10, 5))
    assert "2025-09-29~2025-10-05" in said[0].text
    with pytest.raises(PlanRefusal) as unasked:
        resolved(SNAPSHOT, stated, D(2026, 10, 22), "9월 마지막 주 주문 수")
    assert unasked.value.code == "period.quote_not_asked"


def _weekly(*ranges: tuple[str, str], grain: bool = False, before: bool = True):
    """Two figures of dw.sales, each on its own range of base_dt as the model wrote it, of
    September's last week (and the week before it, `before`)."""
    from core.query.spec import Condition, Dimension, Measure

    measures = [
        Measure(
            metric="dw.sales.revenue",
            label=f"매출{i}",
            filters=[Condition(table="dw.sales", column="base_dt", op="between", value=list(r))],
        )
        for i, r in enumerate(ranges)
    ]
    dims = [Dimension(table="dw.sales", column="base_dt", label="주", time_grain="week")]
    return by_country(
        measures=measures,
        period_relative=last_week_of(9, week_before=before),
        **({"dimensions": dims} if grain else {}),
    )


def test_a_month_s_last_week_moves_the_measures_own_ranges_with_the_period():
    """The measures' own 09-24~30 and 09-17~23 do not stay beside the period 09-28~10-04,
    ANDed, which made the week before always 0."""
    asked = "9월 마지막 주 대비 그 전주 매출 증감"
    spec = _weekly(("2026-09-24", "2026-09-30"), ("2026-09-17", "2026-09-23"))
    read, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), asked)
    assert (read.period.start, read.period.end) == (D(2026, 9, 28), D(2026, 10, 4))
    assert [m.filters for m in read.measures] == [[], []]
    assert [m.period_shift for m in read.measures] == [None, "previous"]
    assert [n.code for n in said] == ["period.month_last_week", "period.week_before"]
    # A range far from the weeks is a condition of its own, kept.
    from core.query.spec import Condition

    since = Condition(table="dw.sales", column="base_dt", op=">=", value="2026-01-01")
    cohort = spec.model_copy(
        update={"measures": [m.model_copy(update={"filters": [*m.filters, since]})
                             for m in spec.measures]}
    )  # fmt: skip
    kept, _ = resolved(SNAPSHOT, cohort, D(2026, 10, 8), asked)
    assert [m.filters for m in kept.measures] == [[since], [since]]
    # Compiled, no measure holds the model's days.
    sql = compiled(SNAPSHOT, read).sql
    assert "2026-09-17" not in sql and "2026-09-24" not in sql


def test_a_month_s_last_week_says_its_days_in_the_labels_that_wrote_the_model_s():
    """The model's 9/24~9/30 and 9/17~9/23 do not stay in its measures' labels when the
    period moves to the calendar weeks, the columns naming days they do not read.
    A label with no range, or with two (a comparison's), is as the model wrote it."""
    from core.query.spec import Derived, Measure

    asked = "9월 마지막 주 대비 그 전주 매출 증감"
    labels = ["매출(9/24~9/30)", "직전 주 매출(2026-09-17~2026-09-23)", "매출 증감률"]
    spec = by_country(
        period_relative=last_week_of(9, week_before=True),
        measures=[
            Measure(metric="dw.sales.revenue", label=labels[0]),
            Measure(metric="dw.sales.revenue", label=labels[1], period_shift="previous"),
            Measure(label=labels[2], derive=Derived(op="change_rate", of=0, other=1)),
        ],
    )
    read, _ = resolved(SNAPSHOT, spec, D(2026, 10, 8), asked)
    assert [m.label for m in read.measures] == [
        "매출(9/28~10/4)", "직전 주 매출(9/21~9/27)", "매출 증감률",
    ]  # fmt: skip
    # The week before not asked: the shifted measure's label is left as it was.
    alone = spec.model_copy(update={"period_relative": last_week_of(9)})
    alone, _ = resolved(SNAPSHOT, alone, D(2026, 10, 8), "9월 마지막 주 매출")
    assert [m.label for m in alone.measures][1] == labels[1]
    for kept in ("매출 9월 24일~30일 대비 9월 17일~23일", "주간 매출"):
        one = spec.model_copy(update={"measures": [Measure(metric="dw.sales.revenue", label=kept)]})
        assert resolved(SNAPSHOT, one, D(2026, 10, 8), asked)[0].measures[0].label == kept
    # A measure keeping days of its own (the person's "9월 29일부터"): its label too.
    from core.query.spec import Condition

    own = Condition(table="dw.sales", column="base_dt", op=">=", value="2026-09-29")
    since = spec.model_copy(
        update={"measures": [Measure(metric="dw.sales.revenue", label=labels[0], filters=[own])]}
    )
    held, _ = resolved(SNAPSHOT, since, D(2026, 10, 8), "9월 마지막 주 9월 29일부터 매출")
    assert held.measures[0].filters == [own] and held.measures[0].label == labels[0]
    korean = spec.model_copy(
        update={"measures": [Measure(metric="dw.sales.revenue", label="매출 9월 24일~30일")]}
    )
    assert resolved(SNAPSHOT, korean, D(2026, 10, 8), asked)[0].measures[0].label == (
        "매출 9/28~10/4"
    )


def test_ranges_that_map_onto_no_week_pair_keep_the_spec_as_written():
    three = _weekly(
        ("2026-09-24", "2026-09-30"), ("2026-09-17", "2026-09-23"), ("2026-09-10", "2026-09-16")
    )
    two = _weekly(("2026-09-24", "2026-09-30"), ("2026-09-17", "2026-09-23"), before=False)

    def also(place: int, **moved) -> QuerySpec:
        """Two weeks of two figures, the one at `place` counted in a period moved so too."""
        spec = _weekly(("2026-09-24", "2026-09-30"), ("2026-09-17", "2026-09-23"))
        measures = [m.model_copy(update=moved if i == place else {})
                    for i, m in enumerate(spec.measures)]  # fmt: skip
        return spec.model_copy(update={"measures": measures})

    for spec, asked in (
        # The day a week opens with, or a year before: no week of the pair is its period.
        (also(0, opening=True), "9월 마지막 주와 그 전주 매출"),
        (also(1, opening=True), "9월 마지막 주와 그 전주 매출"),
        (also(1, period_shift="year_ago"), "9월 마지막 주와 그 전주 매출"),
        (three, "9월 마지막 주와 그 전주 매출"),  # three weeks: two to move them onto
        (two, "9월 마지막 주 매출"),  # two weeks, the week before not said
        (
            _weekly(("2026-09-24", "2026-09-30"), ("2026-09-17", "2026-09-23"), grain=True),
            "9월 마지막 주와 그 전주 주별 매출",
        ),  # a breakdown by week beside them: period_shift is not read with it
    ):
        read, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), asked)
        # The writer's own ranges as it wrote them: the week is never laid over them.
        assert read == spec.model_copy(update={"period_relative": None}) and said == [], asked
    # Said to be of the week before beside the days of it: once is enough.
    for place, shift in ((1, "previous"), (0, None), (0, "year_ago")):
        spec = also(place, period_shift=shift)
        read, _ = resolved(SNAPSHOT, spec, D(2026, 10, 8), "9월 마지막 주와 그 전주 매출")
        assert [m.filters for m in read.measures] == [[], []]
        first = shift if place == 0 else None
        assert [m.period_shift for m in read.measures] == [first, "previous"]


def test_a_later_path_is_told_a_month_s_last_week_and_the_week_before():
    """The direct SQL, fallen through to, reads the calendar weeks, not seven-day weeks of
    its own."""
    asked = "6월 마지막 주 대비 그 전주 국가별 매출"  # dw.sales holds to 07-29
    weeks = (
        StatedPeriod("6월 마지막 주", D(2026, 6, 29), D(2026, 7, 5)),
        StatedPeriod("그 전주", D(2026, 6, 22), D(2026, 6, 28)),
    )
    spec = by_country(period_relative=last_week_of(6, week_before=True))
    assert _later_after(asked, spec, _empty, today=WED) == [weeks]
    # A spec whose shape the fields cannot say: the later path is told the weeks too.
    refused = by_country(
        answerable=False,
        reason="-",
        unsupported="집계 후 재집계",
        period_relative=spec.period_relative,
    )
    assert _later_after(asked, refused, _empty, today=WED) == [weeks]


def test_a_date_condition_off_the_period_s_column_is_kept():
    """A signup-date bound near the week is not taken for one of the weeks and dropped
    (which turned one row into two)."""
    from core.query.spec import ColumnRef, Condition, Measure

    joined = Condition(table="dw.sales", column="payment_time", op=">=", value="2026-09-20")
    spec = by_country(
        measures=[Measure(metric="dw.sales.revenue", label="매출", filters=[joined])],
        period_relative=last_week_of(9, column=ColumnRef(table="dw.sales", column="base_dt")),
    )
    read, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), "9월 20일부터 결제한 9월 마지막 주 매출")
    assert read.measures[0].filters == [joined]
    assert (read.period.start, read.period.end) == (D(2026, 9, 28), D(2026, 10, 4)) and said


def test_a_relative_year_before_the_month_is_its_year():
    """The words "작년 9월 마지막 주" are read in last year, not this year: so many years
    back as the writer reads them (years_back)."""
    for question, back, monday in (
        ("작년 9월 마지막 주 매출", 1, D(2025, 9, 29)),
        ("지난해 9월 마지막 주 매출", 1, D(2025, 9, 29)),
        ("올해 9월 마지막 주 매출", 0, D(2026, 9, 28)),
        ("재작년 9월 마지막 주 매출", 2, D(2024, 9, 30)),
    ):
        spec = by_country(period_relative=last_week_of(9, years_back=back))
        read, _ = resolved(SNAPSHOT, spec, D(2026, 10, 22), question)
        assert read.period.start == monday, question


def test_a_restriction_the_question_states_on_the_period_s_column_is_kept():
    """The words "9월 29일부터" on the period's own column are not taken for the model's week and
    erased (which turned one row into two)."""
    from core.query.spec import ColumnRef, Condition, Measure

    since = Condition(table="dw.sales", column="base_dt", op=">=", value="2026-09-29")
    spec = by_country(
        measures=[Measure(metric="dw.sales.revenue", label="매출", filters=[since])],
        period_relative=last_week_of(9, column=ColumnRef(table="dw.sales", column="base_dt")),
    )
    for asked in (
        "9월 마지막 주 매출 중 9월 29일부터의 매출",
        "9월 마지막 주 중 2026-09-29 이후 매출",
    ):
        read, said = resolved(SNAPSHOT, spec, D(2026, 10, 8), asked)
        assert read.measures[0].filters == [since], asked
        assert (read.period.start, read.period.end) == (D(2026, 9, 28), D(2026, 10, 4)) and said


def _held(first: str | None, newest: str):
    """SNAPSHOT with dw.sales holding `first`..`newest` (its dated partitions)."""
    tables = [
        t.model_copy(
            update={
                "latest_partition": {"base_dt": newest},
                "earliest_partition": {"base_dt": first} if first else {},
            }
        )
        if t.id == "dw.sales"
        else t
        for t in SNAPSHOT.tables
    ]
    return SNAPSHOT.model_copy(update={"tables": tables})


def test_a_month_said_without_a_year_is_read_in_the_year_the_data_holds():
    """nycflights13: "7월 평균 도착 지연" over data of 2013 alone is July 2013, as the gold
    reads it, not July 2026 and unanswerable."""
    july = RelativePeriod(relative="named", month=7)
    read, said = resolved(_held("2013-01-01", "2013-12-31"), by_country(period_relative=july),
                          D(2026, 10, 28), "7월 국가별 매출")  # fmt: skip
    assert (read.period.start, read.period.end) == (D(2013, 7, 1), D(2013, 7, 31))
    assert [n.code for n in said][:2] == ["period.data_year", "period.relative"]
    assert "2013년" in said[0].text
    # A day, and a range of days, likewise.
    day = RelativePeriod(relative="named", month=7, day=4)
    read, _ = resolved(_held("2013-01-01", "2013-12-31"), by_country(period_relative=day),
                       D(2026, 10, 28), "7월 4일 매출")  # fmt: skip
    assert read.period.start == read.period.end == D(2013, 7, 4)


def test_several_years_ask_which_and_a_pick_is_read():
    """A concrete either-or ask on a real ambiguity is wanted: several years of July are
    asked, latest first; the year picked is read."""
    from core.query.relative_days import YEAR_PICKED, PeriodAsked, picked_year

    july = RelativePeriod(relative="named", month=7)
    spec = by_country(period_relative=july)
    held = _held("2011-03-01", "2013-12-31")
    with pytest.raises(PeriodAsked) as asked:
        resolved(held, spec, D(2026, 10, 28), "7월 매출")
    asking = asked.value.asking
    assert asking.kind == "choice" and asking.term == "7월"
    assert [o.label for o in asking.options] == ["2013년 7월", "2012년 7월", "2011년 7월"]
    assert [picked_year(o) for o in asking.options] == [2013, 2012, 2011]
    read, said = resolved(held, spec, D(2026, 10, 28), "7월 매출", [f"{YEAR_PICKED}2012"])
    assert (read.period.start, read.period.end) == (D(2012, 7, 1), D(2012, 7, 31))
    assert said[0].code == "period.data_year" and "2012년" in said[0].text
    # A pick of a year the data does not hold is no pick: asked again.
    with pytest.raises(PeriodAsked):
        resolved(held, spec, D(2026, 10, 28), "7월 매출", [f"{YEAR_PICKED}2009"])


@pytest.mark.parametrize(
    ("language", "label", "opening"),
    [("en", "July, 2013", "The data holds July"), ("ja", "2013年7月", "データには")],
)
def test_year_choices_use_the_reader_language_without_changing_the_saved_choice(
    language, label, opening
):
    from core.query.asked_words import READER
    from core.query.relative_days import PeriodAsked, picked_year

    token = READER.set(language)
    try:
        with pytest.raises(PeriodAsked) as asked:
            resolved(
                _held("2011-03-01", "2013-12-31"),
                by_country(period_relative=RelativePeriod(relative="named", month=7)),
                D(2026, 10, 28),
                "7월 매출",
            )
    finally:
        READER.reset(token)
    assert asked.value.asking.question.startswith(opening)
    assert asked.value.asking.term == "7월"
    assert asked.value.asking.options[0].label == label
    assert [picked_year(o) for o in asked.value.asking.options] == [2013, 2012, 2011]


def test_the_calendar_s_year_stands_when_the_data_reaches_it_or_holds_no_such_days():
    july = RelativePeriod(relative="named", month=7)
    spec = by_country(period_relative=july)
    # The data reaches this year: the calendar's July, as before (lagging data is said).
    read, said = resolved(_held("2025-01-01", "2026-06-30"), spec, D(2026, 10, 28), "7월 매출")
    assert read.period.start == D(2026, 7, 1) and "period.data_year" not in {n.code for n in said}
    # The data holds no July: the calendar's, its coverage said.
    read, said = resolved(_held("2013-01-01", "2013-05-31"), spec, D(2026, 10, 28), "7월 매출")
    assert read.period.start == D(2026, 7, 1)
    # No span measured: the calendar's.
    read, _ = resolved(SNAPSHOT, spec, D(2026, 10, 28), "7월 매출")
    assert read.period.start == D(2026, 7, 1)


def test_a_bare_recent_drops_the_model_s_words_for_another_length():
    """A bare 최근 is the code's 30 days: the model's words assuming another length
    ("최근 7일로 가정") are dropped, so the answer does not say both."""
    from core.query.spec import AssumedTerm

    spec = by_country(
        period_relative=rel("last_n_days", 7, length="7일"),
        reason="실패 업로드 수로 셌습니다. '최근'은 최근 7일로 가정했습니다.",
        assumed_terms=[AssumedTerm(term="최근", meaning="최근 7일(일주일)로 읽었다")],
    )
    read, said = resolved(SNAPSHOT, spec, D(2026, 7, 29), "최근 실패 업로드 국가별")
    assert read.reason == "실패 업로드 수로 셌습니다."
    assert read.assumed_terms[0].meaning == said[0].text and "30" in said[0].text
    # The writer's words for its length, in its language: 2026-12-03 (hardcoding audit
    # B24), read as the words it quoted, no list of lengths in words.
    for written, length in (
        ("Assumed the last 7 days.", "7 days"),
        ("直近7日間と仮定しました。", "7日間"),
        ("2주로 봤습니다.", "2주"),
    ):
        asked = spec.model_copy(
            update={"reason": written, "period_relative": rel("last_n_days", 7, length=length)}
        )
        read, _ = resolved(SNAPSHOT, asked, D(2026, 7, 29), "최근 실패 업로드")
        assert read.reason == "", written
    # The code's own length, or none, stays.
    kept = "최근 30일 기준으로 셌습니다."
    read, _ = resolved(SNAPSHOT, spec.model_copy(update={"reason": kept}), D(2026, 7, 29),
                       "최근 실패 업로드")  # fmt: skip
    assert read.reason == kept


ASKED_BACK = "최근 실패 업로드 국가별"
YEAR = (D(2025, 7, 29), D(2026, 7, 28))


@pytest.mark.parametrize(
    ("asked", "length", "reply", "days"),
    [
        # As the person said it, beside what else they answered in the same reply.
        (("last_n_months", 12), "past 1 year", "4. Recently: the past 1 year.", YEAR),
        (("last_n_months", 12), "지난 1년", "실패는 FAILED입니다. 지난1년으로 봐 주세요.", YEAR),
        (("last_n_days", 90), "90日間", "直近90日間です", (D(2026, 4, 30), D(2026, 7, 28))),
        # Numbered as an answer to several words: no date ("1. 90").
        (("last_n_days", 90), "90일", "1. 90일", (D(2026, 4, 30), D(2026, 7, 28))),
        (("last_n_months", 12), "12개월", "1. 12개월\n2. 취소 제외", YEAR),
        (("last_n_days", 90), "90 days", "1. 90 days 2. exclude the cancelled ones",
         (D(2026, 4, 30), D(2026, 7, 28))),
        # Told, then told of again: both replies are the person's.
        (("last_n_days", 90), "90일",
         beside("최근 90일을 뜻한다", "90일로요") + " · " + beside("올린 날로 센다", "올린 날이요"),
         (D(2026, 4, 30), D(2026, 7, 28))),
    ],
)  # fmt: skip
def test_a_length_told_when_recent_was_asked_back_is_the_person_s(asked, length, reply, days):
    """Asked how far back "recently" goes, a person answered a year; the question, recorded
    as first asked, says no length, and was answered over 30 days (BIRD-Interact vaccine_1)."""
    spec = by_country(period_relative=rel(*asked, length=length))
    with told_with(
        [{"term": "실패", "meaning": "상태가 FAILED"}, {"term": "최근", "meaning": reply}],
        [ASKED_BACK],
    ):
        read, said = resolved(SNAPSHOT, spec, WED, ASKED_BACK)
    assert (read.period.start, read.period.end) == days
    assert "period.recent_default" not in {n.code for n in said}
    # A length nobody said is still the writer's own.
    for answered in (None, [], [{"term": "최근", "meaning": "가장 가까운 기간"}, {"term": "실패"}]):
        with told_with(answered, [ASKED_BACK]):
            read, said = resolved(SNAPSHOT, spec, WED, ASKED_BACK)
        assert (read.period.end - read.period.start).days == 29
        assert said[0].code == "period.recent_default"


@pytest.mark.parametrize(
    ("proposed", "length", "reply"),
    [
        ("최근은 올린 날 기준 지난 90일로 보겠습니다. 맞나요?", "90일", "네"),
        ("2) I would read recently as the last 90 days.", "90 days", "yes, all as you say"),
        ("最近は直近90日間として数えます。よろしいですか。", "90日間", "はい"),
    ],
)
def test_a_length_agreed_to_is_the_person_s(proposed, length, reply):
    """Asked whether "recently" is the last 90 days, a person said yes: over 30 days, the
    answer was not what they had agreed to."""
    spec = by_country(period_relative=rel("last_n_days", 90, length=length))
    answered = {"term": "실패", "meaning": beside("상태가 FAILED", reply)}
    with told_with([answered | {"replies_to": proposed}], [ASKED_BACK]):
        read, said = resolved(SNAPSHOT, spec, WED, ASKED_BACK)
    assert (read.period.start, read.period.end) == (D(2026, 4, 30), D(2026, 7, 28))
    assert "period.recent_default" not in {n.code for n in said}
    # Another length than the one proposed, or one proposed of another question's word.
    for asked, before in ((proposed.replace("90", "60"), []), (proposed, ["실패"])):
        with told_with([answered | {"replies_to": asked}], ["국가별 매출"], earlier=before):
            read, said = resolved(SNAPSHOT, spec, WED, "국가별 매출")
        assert (read.period.end - read.period.start).days == 29, asked
        assert said[0].code == "period.recent_default"


def test_days_and_a_year_told_in_a_reply_are_stated():
    july = by_country(period=Period(start=D(2026, 7, 1), end=JUL_END, quote="2026년 7월"))
    december = by_country(period_relative=last_week_of(12, year=2025))
    assert days_not_stated("국가별 매출", july)
    with pytest.raises(PlanRefusal):
        resolved(SNAPSHOT, december, WED, "12월 마지막 주 매출")
    with told_with([{"term": "기간", "meaning": "2026년 7월로 해 주세요"}]):
        assert not days_not_stated("국가별 매출", july)
        # Another month than the one they told is not theirs.
        june = july.period.model_copy(update={"quote": "2026년 6월"})
        assert days_not_stated("국가별 매출", july.model_copy(update={"period": june}))
        with pytest.raises(PlanRefusal):
            resolved(SNAPSHOT, december, WED, "12월 마지막 주 매출")
    with told_with([{"term": "12월", "meaning": "2025년입니다"}]):
        read, _ = resolved(SNAPSHOT, december, WED, "12월 마지막 주 매출")
    assert read.period.start == D(2025, 12, 29)
    # Agreed to, where they were asked whether it is so.
    asked = {"term": "12월", "meaning": "네", "replies_to": "2025년 12월을 말씀하시나요?"}
    with told_with([asked]):
        read, _ = resolved(SNAPSHOT, december, WED, "12월 마지막 주 매출")
    assert read.period.start == D(2025, 12, 29)


@pytest.mark.parametrize(
    ("term", "meaning", "length", "earlier"),
    [
        # A word told before this question, that it does not say.
        ("활성 고객", "최근 7일 안에 로그인한 고객", "7일", True),
        # The model's reading of a reply that says no length.
        ("최근", beside("최근 7일로 읽었다", "잘 모르겠어요, 알아서 해 주세요"), "7일", False),
        # Another number's tail, and the day of a date.
        ("신규 고객", "2026년 7월 27일 이후 가입", "7일", False),
        ("신규 고객", "2026년 7월 7일 이후 가입", "7일", False),
        ("구형 모델", "2021년 이전에 나온 모델", "1년", False),
        # A reading beside each of two replies that say no length.
        ("최근", beside("최근 7일로 읽었다", "알아서요") + " · " + beside("올린 날", "올린 날이요"),
         "7일", False),
    ],
)  # fmt: skip
def test_a_length_is_told_by_the_person_of_this_question_whole(term, meaning, length, earlier):
    asked = ("last_n_months", 12) if length == "1년" else ("last_n_days", 7)
    spec = by_country(period_relative=rel(*asked, length=length))
    with told_with(
        [{"term": term, "meaning": meaning}], [ASKED_BACK], earlier=[term] if earlier else []
    ):
        read, said = resolved(SNAPSHOT, spec, WED, ASKED_BACK)
    assert (read.period.start, read.period.end) == (D(2026, 6, 29), D(2026, 7, 28))
    assert said[0].code == "period.recent_default" and not told_lengths(said)


def test_a_length_told_before_is_read_again_of_the_word_it_was_told_of():
    spec = by_country(period_relative=rel("last_n_days", 90, length="90일"))
    told = [{"term": "최근", "meaning": beside("지난 90일의 기간", "90일 정도요")}]
    for question, days in ((ASKED_BACK, 89), ("국가별 매출", 29)):
        with told_with(told, [question], earlier=["최근"]):
            read, said = resolved(SNAPSHOT, spec, WED, question)
        assert (read.period.end - read.period.start).days == days, question
        assert told_lengths(said) == (["90일"] if days == 89 else [])
    # One the question itself says is not the reply's.
    with told_with(told, ["최근 90일 매출"]):
        _, said = resolved(SNAPSHOT, spec, WED, "최근 90일 매출")
    assert not told_lengths(said)


def test_a_number_told_is_no_condition_of_the_question():
    """What a definition told counts by is held where it is told (told_parts.spec_unheld): the
    question's own conditions are its words."""
    from core.query.condition_coverage import dropped

    spec = by_country(stated=[Stated(kind="number", quote="30 이상", value=30, op=">=")])
    with told_with([{"term": "우수 고객", "meaning": "점수가 30 이상"}], ["우수 고객 국가별 매출"]):
        assert dropped("우수 고객 국가별 매출", spec) == []
    assert dropped("점수 30 이상 국가별 매출", spec) == ["30 이상"]


@pytest.mark.parametrize(
    ("asked", "length", "reply", "first"),
    [
        (("last_n_days", 90), "90일", "최근 90일", "2026-04-30"),
        (("last_n_days", 14), "2주", "2주요", "2026-07-15"),
        (("last_n_months", 12), "past 1 year", "4. Recently: the past 1 year.", "2025-07-29"),
    ],
)
def test_a_reply_s_length_reaches_the_sql_that_runs(asked, length, reply, first):
    written = by_country(period_relative=rel(*asked, length=length))
    ran: list[str] = []
    found = answer(
        ASKED_BACK,
        SNAPSHOT,
        client=FakeModel(written.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: ran.append(a[1]) or result_rows(),
        answered=[{"term": "최근", "meaning": reply, "asked": "meaning"}],
        today=WED,
    )
    assert found.status == "answered" and len(ran) == 1
    assert first in ran[0] and "2026-06-29" not in ran[0]
    assert not any("30일" in n.text for n in found.notes)
    # The number told is the period's: no word that the SQL holds none of it.
    assert "told.number_unheld" not in {n.code for n in found.notes}


@pytest.mark.parametrize(
    ("reply", "number"),
    [
        ("최근 90일이고, 77건이 넘는 나라만요", "77"),
        # The same number as the length's, of something else.
        ("최근 90 일이고, 90건이 넘는 나라만요", "90"),
    ],
)
def test_a_number_told_beside_the_length_is_still_said_unheld(reply, number):
    written = by_country(period_relative=rel("last_n_days", 90, length="90일"))
    found = answer(
        ASKED_BACK,
        SNAPSHOT,
        client=FakeModel(written.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        answered=[{"term": "최근", "meaning": reply, "asked": "meaning"}],
        today=WED,
    )
    unheld = [n for n in found.notes if n.code == "told.number_unheld"]
    assert [n.params["number"] for n in unheld] == [number]


def test_a_question_changing_an_answer_keeps_the_length_it_was_over():
    """The words for its length are the question's before it, not this one's."""
    before = by_country(period=Period(start=D(2026, 4, 30), end=D(2026, 7, 28)))
    shown = PreviousAnswer(
        question="최근 90일 매출", engine="queryspec", sql="SELECT 1", spec=before
    )
    for asked, clock, days in (
        (rel("last_n_days", 90, length="90일"), WED, (D(2026, 4, 30), D(2026, 7, 28))),
        # Asked again the day after, it is as long, not the same days.
        (rel("last_n_days", 90, length="90일"), D(2026, 7, 30), (D(2026, 5, 1), D(2026, 7, 29))),
        # Another length than the answer's is the writer's own: the question says none, so it is
        # of that answer's days.
        (rel("last_n_days", 60, length="60일"), WED, (D(2026, 4, 30), D(2026, 7, 28))),
        (rel("last_n_months", 3, length="3개월"), WED, (D(2026, 4, 30), D(2026, 7, 28))),
    ):
        written = by_country(period_relative=asked)
        with following(shown):
            read, _ = resolved(SNAPSHOT, written, clock, "국가별로 나눠줘", edits=True)
            # A question of its own is not over the length of the answer before it.
            own, _ = resolved(SNAPSHOT, written, clock, "최근 가입한 나라")
        assert (read.period.start, read.period.end) == days, asked
        assert (own.period.end - own.period.start).days == 29
    # With no answer before it, or one over no days, nothing is carried.
    asked = by_country(period_relative=rel("last_n_days", 90, length="90일"))
    ever = by_country(period=Period(start=D(2026, 4, 30), end=D(9999, 12, 31)))
    for spec in (None, by_country(), ever):
        with following(replace(shown, spec=spec)):
            read, _ = resolved(SNAPSHOT, asked, WED, "국가별로 나눠줘", edits=True)
        assert (read.period.end - read.period.start).days == 29
    with following(None):
        read, _ = resolved(SNAPSHOT, asked, WED, "국가별로 나눠줘", edits=True)
        assert (read.period.end - read.period.start).days == 29


def test_a_reason_s_dates_are_no_length():
    spec = by_country(period_relative=rel("last_n_days", 7, length="7일"))
    for kept in (
        "2026년 7월 29일까지 셌습니다.",
        "7月29日までを数えました。",
        "데이터는 2026-07-29까지입니다.",
    ):
        read, _ = resolved(SNAPSHOT, spec.model_copy(update={"reason": kept}), D(2026, 7, 29),
                           "최근 실패 업로드")  # fmt: skip
        assert read.reason == kept, kept


def test_the_answer_asks_the_year_and_reads_the_one_picked():
    held = _held("2012-01-01", "2013-12-31")
    july = by_country(period_relative=RelativePeriod(relative="named", month=7))
    model = FakeModel(july.model_dump(mode="json"))
    asked = answer("7월 국가별 매출", held, client=model, model_id="m",
                   run_sql=lambda *a: result_rows(), today=D(2026, 10, 28))  # fmt: skip
    assert asked.status == "needs_clarification"
    assert [o.label for o in asked.clarification.options] == ["2013년 7월", "2012년 7월"]
    ran: list[str] = []

    def run(*args):
        ran.append(args[1])
        return result_rows()

    picked = answer("7월 국가별 매출", held, client=FakeModel(july.model_dump(mode="json")),
                    model_id="m", run_sql=run, today=D(2026, 10, 28),
                    chosen=["year:2012"])  # fmt: skip
    assert picked.status != "needs_clarification" and ran
    assert "2012-07-01" in ran[0] or "20120701" in ran[0]


def test_an_agent_s_rewording_states_the_days_the_person_s_words_state():
    """Asked "어제(2026-07-31) 새로 등록된 단말", an agent asking its calculation as "어제
    새로 등록된 단말": the person's date is the day, not a relative one to find."""
    from core.query.plan.errors import ResolveError
    from core.query.plan.periods import check_quote
    from core.query.service_choice import asked_by_person

    spec = by_country(period=Period(start=JUL_END, end=JUL_END, quote="2026-07-31"))
    agent = "어제 새로 등록된 단말 목록"
    assert days_not_stated(agent, spec)
    with asked_by_person("어제(2026-07-31) 새로 등록된 단말 목록을 보여줘"):
        assert not days_not_stated(agent, spec)
        check_quote(spec.period, agent)
    # A person saying only "어제" states no day for the agent's rewording either.
    with asked_by_person("어제 새로 등록된 단말 목록을 보여줘"):
        assert days_not_stated(agent, spec)
        with pytest.raises(ResolveError):
            check_quote(spec.period, agent)


def test_a_relative_word_quoted_with_the_code_s_own_days_for_it_is_read_as_the_word():
    """ "어제(2026-09-23)" for a question saying 어제, on 2026-09-24: the model's reading is the
    code's, so the period is the word (asked nothing again); days the code does not find
    for the word stay the model's, sent back as before."""
    from core.query.relative_days import as_said

    today = date(2026, 9, 24)
    own = by_country(
        period=Period(start=D(2026, 9, 23), end=D(2026, 9, 23), quote="어제(2026-09-23)")
    )
    read = as_said("이 게임의 어제 국가별 매출", own, today)
    assert read.period is None and read.period_relative == rel("yesterday")
    other = own.model_copy(
        update={"period": Period(start=D(2026, 9, 22), end=D(2026, 9, 22), quote="어제(9/22)")}
    )
    assert as_said("어제 국가별 매출", other, today) == other
    # A word the question does not say, or a date with no relative word, is not read so.
    assert as_said("국가별 매출", own, today) == own
    dated = own.model_copy(
        update={"period": Period(start=D(2026, 9, 23), end=D(2026, 9, 23), quote="9월 23일(화)")}
    )
    assert as_said("9월 23일(화) 국가별 매출", dated, today) == dated

    model = Readings(own.model_dump(mode="json"))
    found = answer(
        "어제 국가별 매출", SNAPSHOT, client=model, model_id="m",
        run_sql=lambda *_: result_rows(), today=today,
    )  # fmt: skip
    assert found.status == "answered" and len(model.calls) == 1
    assert found.spec.period == Period(start=D(2026, 9, 23), end=D(2026, 9, 23))


ALL_JUNE = {"start": D(2026, 6, 1), "end": D(2026, 6, 30)}


@pytest.mark.parametrize(
    ("quote", "question"),
    [
        ("June", "Sales by country in June"),
        ("in June", "Sales by country in June"),
        ("6월", "6월 국가별 매출"),
        ("6 월", "6월 국가별 매출"),
        ("6月", "6月の国別売上"),
        ("06월", "06월 국가별 매출"),
    ],
)
def test_a_month_written_as_the_days_code_finds_for_it_is_that_month(quote, question):
    """Its writer read the year code reads it in: naming the month again gives the same days, and
    took one more call of the model."""
    today = D(2026, 7, 29)
    own = by_country(period=Period(**ALL_JUNE, quote=quote))
    read = as_named(SNAPSHOT, question, own, today)
    assert read.period is None and read.period_relative == RelativePeriod(relative="named", month=6)
    model = Readings(own.model_dump(mode="json"))
    found = answer(
        question, SNAPSHOT, client=model, model_id="m",
        run_sql=lambda *_: result_rows(), today=today,
    )  # fmt: skip
    assert found.status == "answered" and len(model.calls) == 1
    assert (found.spec.period.start, found.spec.period.end) == (ALL_JUNE["start"], ALL_JUNE["end"])
    # As where it was written by its name.
    named = by_country(period_relative=RelativePeriod(relative="named", month=6))
    again = answer(
        question, SNAPSHOT, client=FakeModel(named.model_dump(mode="json")), model_id="m",
        run_sql=lambda *_: result_rows(), today=today,
    )  # fmt: skip
    assert found.sql == again.sql and found.notes == again.notes


def test_the_date_a_month_was_read_on_stays_with_it():
    on = Period(**ALL_JUNE, quote="June", column={"table": "dw.sales", "column": "base_dt"})
    read = as_named(SNAPSHOT, "Sales in June", by_country(period=on), D(2026, 7, 29))
    assert read.period_relative.column == on.column


@pytest.mark.parametrize(
    ("period", "question"),
    [
        # The year before, as "last June" is: the days are not those code finds.
        ({"start": D(2025, 6, 1), "end": D(2025, 6, 30), "quote": "June"}, "Sales last June"),
        # Not the whole month, or more than it.
        ({"start": D(2026, 6, 1), "end": D(2026, 6, 29), "quote": "June"}, "Sales in June"),
        ({"start": D(2026, 6, 2), "end": D(2026, 6, 30), "quote": "June"}, "Sales in June"),
        ({"start": D(2026, 4, 1), "end": D(2026, 6, 30), "quote": "April"}, "Sales April to June"),
        ({**ALL_JUNE, "quote": "May"}, "Sales in May"),
        ({**ALL_JUNE, "quote": "지난달"}, "지난달 국가별 매출"),
        ({**ALL_JUNE, "quote": "2분기"}, "2분기 국가별 매출"),
        ({**ALL_JUNE, "quote": "6월 첫 주"}, "6월 첫 주 국가별 매출"),
        ({**ALL_JUNE, "quote": "June 2026 and May"}, "Sales in June 2026 and May"),
        ({**ALL_JUNE, "quote": "June"}, "Sales by country"),
        ({**ALL_JUNE, "quote": "13월"}, "13월 국가별 매출"),
        (ALL_JUNE, "Sales in June"),
    ],
)
def test_days_that_are_not_a_month_s_own_are_sent_back_as_before(period, question):
    spec = by_country(period=Period(**period))
    assert as_named(SNAPSHOT, question, spec, D(2026, 7, 29)) == spec


def test_a_month_beside_another_period_of_the_question_is_sent_back_as_before():
    listed = [Stated(kind="period", quote="June"), Stated(kind="period", quote="the week before")]
    spec = by_country(period=Period(**ALL_JUNE, quote="June"), stated=listed)
    question = "Sales in June and in the week before"
    assert as_named(SNAPSHOT, question, spec, D(2026, 7, 29)) == spec
    alone = spec.model_copy(update={"stated": listed[:1]})
    assert as_named(SNAPSHOT, question, alone, D(2026, 7, 29)) != alone


IN_JUNE = {**ALL_JUNE, "quote": "June"}


def named_months(first: int, last: int | None = None) -> RelativePeriod:
    """The months of a year from the first to the last, named."""
    if last is None:
        return RelativePeriod(relative="named", month=first)
    end = {"to_month": last, "to_day": 30 if last in (4, 6) else 31}
    return RelativePeriod(relative="named_range", month=first, day=1, **end)


Q1, Q2 = (D(2026, 1, 1), D(2026, 3, 31)), (D(2026, 4, 1), D(2026, 6, 30))
Q4, MAY_JUNE = (D(2025, 10, 1), D(2025, 12, 31)), (D(2026, 5, 1), D(2026, 6, 30))


def _of_months(days: tuple[date, date], quote: str | None, listed: list[str]) -> QuerySpec:
    """The sales by country of some days, those words listed as the question's periods."""
    stated = [Stated(kind="period", quote=words) for words in listed]
    return by_country(period=Period(start=days[0], end=days[1], quote=quote), stated=stated)


@pytest.mark.parametrize(
    ("days", "quote", "listed", "question", "months"),
    [
        # Two of them side by side, each listed alone; one of them in the words of its period.
        (MAY_JUNE, None, ["June", "May"], "June's sales and May's", (5, 6)),
        (MAY_JUNE, None, ["6월", "5월"], "6월은 5월보다 얼마나 늘었어?", (5, 6)),
        (MAY_JUNE, "5月", ["6月", "5月"], "6月は5月よりいくら多い", (5, 6)),
        # A quarter of the year.
        (Q1, "the first quarter", [], "In the first quarter?", (1, 3)),
        (Q2, "Q2", ["Q2"], "Sales in Q2", (4, 6)),
        (Q2, "the second quarter", [], "Sales in the second quarter", (4, 6)),
        (Q4, "the fourth quarter", [], "Sales in the fourth quarter", (10, 12)),
        (Q1, "1분기", [], "1분기 국가별 매출", (1, 3)),
        (Q1, "第1四半期", [], "第1四半期の国別売上", (1, 3)),
        # Beside a month in it, which is a figure's own to hold (period_coverage).
        (Q2, "2분기", ["6월"], "2분기와 그 가운데 6월 매출", (4, 6)),
    ],
)
def test_months_side_by_side_and_a_quarter_are_read_so_too(days, quote, listed, question, months):
    spec = _of_months(days, quote, listed)
    assert days_not_stated(question, spec)
    read = as_named(SNAPSHOT, question, spec, D(2026, 7, 29))
    assert (read.period, read.period_relative) == (None, named_months(*months))


@pytest.mark.parametrize(
    ("days", "quote", "listed", "question"),
    [
        # Months apart, with one between them no one said; one said that the days are not of.
        (Q2, None, ["June", "April"], "June's sales and April's"),
        (MAY_JUNE, None, ["June"], "June's sales and those before"),
        ((D(2026, 5, 1), D(2026, 5, 31)), "May", ["June", "May"], "June's sales and May's"),
        # Another quarter, the quarter of another year, or part of it.
        (Q2, "1분기", [], "1분기 국가별 매출"),
        ((D(2025, 1, 1), D(2025, 3, 31)), "1분기", [], "1분기 국가별 매출"),
        ((D(2026, 1, 1), D(2026, 3, 30)), "1분기", [], "1분기 국가별 매출"),
        # So many quarters back from today.
        (Q2, "최근 1분기", [], "최근 1분기 국가별 매출"),
        (Q1, "last quarter", [], "Sales last quarter"),
        # From the end of a year into the next.
        ((D(2025, 12, 1), D(2026, 1, 31)), None, ["12월", "1월"], "12월과 1월 매출"),
    ],
)
def test_days_of_other_months_than_are_said_are_sent_back_as_before(days, quote, listed, question):
    spec = _of_months(days, quote, listed)
    assert as_named(SNAPSHOT, question, spec, D(2026, 7, 29)) == spec


@pytest.mark.parametrize(
    ("words", "months"),
    [
        ("first quarter", {1, 2, 3}),
        ("In the second quarter", {4, 5, 6}),
        ("the THIRD quarter", {7, 8, 9}),
        (" Q3 ", {7, 8, 9}),
        ("fourth quarter", {10, 11, 12}),
        ("during May", {5}),
        # Of more than its months, or of no quarter of a year.
        ("the first quarter of sales", set()),
        ("Q2 target", set()),
        ("the fifth quarter", set()),
        ("the first week of May", set()),
        ("", set()),
    ],
)
def test_the_months_some_words_are_and_say_nothing_else_of(words, months):
    assert _months_alone(words) == months


def test_days_of_two_periods_or_of_none_are_read_as_no_month():
    question = "What does a country sell on average in June?"
    june, may = Period(**IN_JUNE), _of(MAY, "May")
    for spec in (
        by_country(),
        _averaged(june, period=may),
        # Named already: its days are said once by said_once, or are its writer's to take away.
        _averaged(june, period_relative=named_months(6)),
    ):
        assert as_named(SNAPSHOT, question, spec, D(2026, 7, 29)) == spec
    # Of the inner query's rows alone they are that month, and are left there no more.
    read = as_named(SNAPSHOT, question, _averaged(june), D(2026, 7, 29))
    assert read == _averaged(None, period_relative=named_months(6))


def test_a_quarter_of_a_calendar_the_data_defines_is_that_definition_s():
    spec = _of_months(Q1, "1분기", [])
    spec.period.calendar = "defined"
    assert as_named(SNAPSHOT, "1분기 국가별 매출", spec, D(2026, 7, 29)) == spec


def test_the_days_of_an_inner_query_are_read_as_the_month_they_are():
    """Its writer's year is code's: read as the month, and nothing is asked of it again."""
    question = "What does a country sell on average in June?"
    named, _, _ = _asked_over(question, None, _averaged(None, period_relative=named_months(6)))
    ran, calls, _ = _asked_over(question, None, _averaged(Period(**IN_JUNE)))
    assert (ran, len(calls)) == (named, 1) and len(ran) == 1


def test_its_writer_is_told_where_the_kind_of_an_inner_query_s_period_goes():
    question, short = "What does a country sell on average in June?", D(2026, 6, 29)
    named = _averaged(None, period_relative=named_months(6))
    ran, calls, _ = _asked_over(
        question, None, _averaged(Period(**{**IN_JUNE, "end": short})), named
    )
    assert (len(ran), len(calls)) == (1, 2)
    told = "안쪽 질의의 것(over.period)"
    assert told in json.dumps(calls[1]["messages"], ensure_ascii=False)
    # Of the days of the question itself it is not.
    days = by_country(period=Period(**{**IN_JUNE, "end": short}))
    _, calls, _ = _asked_over("Sales by country in June", None, days, named)
    assert told not in json.dumps(calls[1]["messages"], ensure_ascii=False)


def test_a_period_the_inner_query_says_again_is_said_once():
    """Told that the days are code's to find, a writer names the month and leaves its days where
    they were: one period, where they are the same days of one date."""
    on = {"table": "dw.sales", "column": "base_dt"}
    own, said = Period(**ALL_JUNE), Period(**IN_JUNE, column=on)
    once = said_once(_averaged(said, period=own))
    assert once.over.period is None and once.period == own.model_copy(
        update={"column": said.column}
    )
    # By the date the question's names, where the inner one names none.
    dated = own.model_copy(update={"column": said.column})
    once = said_once(_averaged(Period(**IN_JUNE), period=dated))
    assert (once.period, once.over.period) == (dated, None)
    # By another date, of other days, or said by one of them alone: as it is.
    other = said.model_copy(update={"end": D(2026, 6, 29)})
    elsewhere = own.model_copy(update={"column": said.column.model_copy(update={"column": "sold"})})
    for spec in (
        _averaged(said, period=elsewhere),
        _averaged(other, period=own),
        _averaged(said),
        _averaged(None, period=own),
        by_country(period=own),
    ):
        assert said_once(spec) == spec
    # As it is read: the month named beside the days is the month alone.
    question = "What does a country sell on average in June?"
    named = _averaged(None, period_relative=named_months(6))
    twice = _averaged(Period(**IN_JUNE), period_relative=named_months(6))
    ran, calls, _ = _asked_over(question, None, twice)
    assert (ran, len(calls)) == (_asked_over(question, None, named)[0], 1) and len(ran) == 1


def test_a_month_of_several_years_of_the_data_is_the_person_s_to_say():
    held = _held("2012-01-01", "2013-12-31")
    spec = by_country(period=Period(start=D(2013, 7, 1), end=D(2013, 7, 31), quote="7월"))
    assert as_named(held, "7월 국가별 매출", spec, D(2026, 10, 28)) == spec
    # Said earlier in the conversation, it is the year that was said.
    of_2013 = as_named(held, "7월 국가별 매출", spec, D(2026, 10, 28), ["year:2013"])
    assert of_2013.period_relative == RelativePeriod(relative="named", month=7)
    assert as_named(held, "7월 국가별 매출", spec, D(2026, 10, 28), ["year:2012"]) == spec


def test_previous_month_uses_the_report_data_and_preserves_an_explicit_anchor():
    view = SNAPSHOT.model_copy(deep=True)
    sales = view.table("dw.sales")
    sales.latest_partition = {"base_dt": "2026-10-28"}
    sales.temporal_partition_keys = ["base_dt"]
    asked = D(2026, 12, 15)
    spec = by_country(period_relative=rel("last_month"))
    found, notes = resolved(view, spec, asked, "Revenue last month")
    assert found.period == Period(start=D(2026, 9, 1), end=D(2026, 9, 30))
    assert notes[0].params["asked"].code == "relative.data_month"
    assert "2026-10-28" in notes[0].text

    for words in ("the previous calendar month from today", "지금 기준 지난달 매출"):
        stated_today, _ = resolved(view, spec, asked, words)
        assert stated_today.period == Period(start=D(2026, 11, 1), end=D(2026, 11, 30))
    view._document_rules = [{"says": "Last month means the previous calendar month."}]
    assert resolved(view, spec, asked, "Revenue last month")[0].period == found.period
    # Carried out where it is known to be of the question's tables alone.
    [rule] = view._document_rules = [GivenRule(says="Calculate last month from today.")]
    assert resolved(view, spec, asked, "Revenue last month")[0].period.start == D(2026, 11, 1)
    rule.of_tables = False
    assert resolved(view, spec, asked, "Revenue last month")[0].period == found.period
    rule.of_tables = True
    assert (
        resolved(view, spec, asked, "last month relative to the latest data")[0].period
        == found.period
    )
    view._document_rules = []
    calendar_question = "Revenue last month relative to today"
    calendar_answer = answer(
        calendar_question,
        view,
        client=FakeModel(
            by_country(dimensions=[], period_relative=rel("last_month")).model_dump(mode="json")
        ),
        model_id="m",
        today=asked,
        run_sql=lambda *a: QueryResult(["m0"], [[None]], 0),
        count_to_the_data=True,
    )
    assert calendar_answer.status == "not_answerable"
    assert calendar_answer.spec.period.start == D(2026, 11, 1)
    assert all(f.kind != "period.data_clock" for f in calendar_answer.fallthrough)

    fixed = D(2026, 12, 2)
    stated = RelativePeriod(
        relative="last_month", from_day=Period(start=fixed, end=fixed, quote="2026-12-02")
    )
    found, _ = resolved(
        view, by_country(period_relative=stated), asked, "last month as of 2026-12-02"
    )
    assert found.period == Period(start=D(2026, 11, 1), end=D(2026, 11, 30))

    sales.latest_partition = {}
    sales.temporal_partition_keys = []
    sales.newest_date = None
    assert clock_of(rel("last_month"), view, spec, asked) == asked


def test_month_clock_needs_measurements_for_the_readers_rows_and_date_column():
    from core.knowledge.model import ColumnKnowledge
    from core.query.firewall import DataScope, visible
    from core.query.row_scope import RowScope

    data = SNAPSHOT.model_copy(deep=True)
    sales = data.table("dw.sales")
    sales.temporal_partition_keys = []
    sales.latest_partition = {}
    sales.newest_date = "2026-10-28"
    sales.columns.append(ColumnKnowledge(name="paid_at", type="date", role="time"))
    data.metrics = [
        m.model_copy(update={"time_column": "paid_at"}) if m.table == sales.id else m
        for m in data.metrics
    ]
    month = rel("last_month")
    spec = by_country(period_relative=month)
    asked = D(2026, 12, 15)
    for scope in (
        DataScope(rows=(RowScope(table=sales.id, column="country_cd", values=frozenset({"US"})),)),
        DataScope(denied_columns=frozenset({"dw.sales.paid_at"})),
    ):
        seen = visible(data, scope)
        assert seen.table(sales.id)._month_clock_hidden
        assert clock_of(month, seen, spec, asked) == asked
    # A table-level grant still sees every row of that table.
    seen = visible(data, DataScope(tables=frozenset({sales.id})))
    assert clock_of(month, seen, spec, asked) == D(2026, 10, 28)
