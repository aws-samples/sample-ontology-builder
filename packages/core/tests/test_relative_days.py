"""A period said relative to now is found by code, never written by the model (BRIEF; e5
2026-10-02, customer-004/-007: "지난주" a week early, "최근 2주" a day late): the model
names its kind (period_relative), relative_days.resolved finds the days from the data
clock (the newest day of the measure's table), before either compiler. A spec writing
days for a question that says a relative period is read once more, to name the kind."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.path import Path as LaterPath
from knoria_core.query.path import PathAnswer, StatedPeriod
from knoria_core.query.plan.periods import relative_days
from knoria_core.query.relative_days import (
    clock_of,
    data_clock,
    days_not_stated,
    resolved,
    stated_for_relative,
)
from knoria_core.query.spec import Period, RelativePeriod

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, answer, by_country, result_rows

WED, MON, JUL_END, FEB_END = (
    date(2026, 7, 29),
    date(2026, 7, 27),
    date(2026, 7, 31),
    date(2026, 2, 28),
)
D = date


def rel(kind: str, n: int | None = None) -> RelativePeriod:
    return RelativePeriod(relative=kind, n=n)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kind", "n", "clock", "days"),
    [
        ("yesterday", None, WED, (D(2026, 7, 28), D(2026, 7, 28))),
        ("yesterday", None, MON, (D(2026, 7, 26), D(2026, 7, 26))),
        ("this_week", None, WED, (D(2026, 7, 27), WED)),
        ("this_week", None, MON, (MON, MON)),
        # The previous calendar week, Monday to Sunday (customer-004: not 07-13..07-19).
        ("last_week", None, WED, (D(2026, 7, 20), D(2026, 7, 26))),
        ("last_week", None, MON, (D(2026, 7, 20), D(2026, 7, 26))),
        ("this_month", None, JUL_END, (D(2026, 7, 1), JUL_END)),
        ("last_month", None, WED, (D(2026, 6, 1), D(2026, 6, 30))),
        ("last_month", None, FEB_END, (D(2026, 1, 1), D(2026, 1, 31))),
        # T-n..T-1 (customer-007, 최근 2주 = 14 days: not 07-16..07-29).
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


def test_the_clock_is_the_newest_day_of_the_measure_s_table_not_today():
    spec = by_country(period_relative=rel("last_week"))
    assert data_clock(SNAPSHOT, spec, date(2026, 9, 24)) == WED  # dw.sales holds to 07-29
    found, said = resolved(SNAPSHOT, spec, date(2026, 9, 24))
    assert found.period == Period(start=D(2026, 7, 20), end=D(2026, 7, 26))
    assert found.period_relative is None
    assert [n.text for n in said] == ["지난주(2026-07-20~2026-07-26) 기준입니다."]


def test_a_spec_writing_days_for_a_relative_phrase_is_read_once_more():
    written = by_country(period=Period(start=D(2026, 7, 13), end=D(2026, 7, 19)))
    assert stated_for_relative("지난주 국가별 매출", written)
    assert not stated_for_relative("7월 13일부터 19일까지 국가별 매출", written)
    assert not stated_for_relative(
        "지난주 국가별 매출", by_country(period_relative=rel("last_week"))
    )


def test_neither_compiler_reads_a_relative_period_it_was_not_given_the_days_of():
    with pytest.raises(CompileError, match=r"^\[period\.relative_unresolved\]"):
        compile_spec(SNAPSHOT, by_country(period_relative=rel("last_week")))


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
    assert found.spec.period == Period(start=D(2026, 7, 20), end=D(2026, 7, 26))
    codes = [n.code for n in found.notes]
    assert "answer.retried_relative_days" in codes and "period.relative" in codes
    asked_again = json.dumps(model.calls[1]["messages"], ensure_ascii=False)
    assert "period_relative" in asked_again
    assert "2026-07-20" in ran[-1] or "20260720" in ran[-1]


@pytest.mark.parametrize(
    "relative",
    [
        RelativePeriod(relative="named", month=2, day=30),
        RelativePeriod(relative="last_n_days"),
    ],
)
def test_phase_1_refuses_a_relative_period_it_was_given_as_the_period_coded(relative):
    """4f, refusal-codes (2026-10-03): the plan's coverage specs (period.no_such_day,
    period.relative_fields) hold a RelativePeriod as their period; phase 1 read its start
    and raised AttributeError. No live path gives it one (QuerySpec's period is days); it
    refuses one, coded, as it refuses period_relative unresolved."""
    from knoria_core.query.spec import PlanSpec

    spec = PlanSpec(**by_country().model_dump(exclude={"period"}), period=relative)
    with pytest.raises(CompileError, match=r"^\[period\.relative_unresolved\]"):
        compile_spec(SNAPSHOT, spec)


def _later_after(question: str, spec, run_sql):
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
        today=date(2026, 9, 24),
        later=[LaterPath("direct", later)],
    )
    return told


def _empty(*_):
    """The QuerySpec's figures all empty: the question goes on to the later paths."""
    return QueryResult(columns=["d0", "m0"], rows=[["KR", None]], scanned_bytes=0)


def test_a_later_path_is_told_the_days_code_found_for_the_question_s_relative_period():
    """Live, 2026-10-04: the paths after the QuerySpec read "어제" as the real yesterday,
    before the data's newest day, and found nothing. The days code found are said to them
    as a fact (path.StatedPeriod), the question's words left as they are."""
    told = _later_after("지난주 국가별 매출", by_country(period_relative=rel("last_week")), _empty)
    assert told == [(StatedPeriod("지난주", D(2026, 7, 20), D(2026, 7, 26)),)]
    # Without a relative period read, they are told none: they read dates by their rule.
    asked = "2026년 7월 13일부터 19일까지"
    stated = by_country(period=Period(start=D(2026, 7, 13), end=D(2026, 7, 19), quote=asked))
    assert _later_after(f"{asked} 국가별 매출", stated, _empty) == [()]


def test_the_sql_writer_is_given_the_stated_days_beside_the_question_and_never_without_them():
    from knoria_core.query.direct import write_sql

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
    from knoria_core.query.sparql import to_sparql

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
    """2026-10-05: "7월" written as 07-01..07-29, the data's days: stated days carry the
    question's words naming their year (Period.quote), checked as the plan checks them."""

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
    from knoria_core.query.engines import ReplayEngine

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


@pytest.mark.parametrize(
    "kind, fields, clock",
    [
        ("named", {"month": 7}, "asked"),
        ("named", {"month": 7, "day": 3}, "asked"),
        ("named_range", {"month": 7, "day": 1, "to_month": 7, "to_day": 15}, "asked"),
        ("today", {}, "data"),
        ("yesterday", {}, "data"),
        ("this_week", {}, "data"),
        ("last_week", {}, "data"),
        ("this_month", {}, "data"),
        ("last_month", {}, "data"),
        ("this_year", {}, "data"),
        ("last_year", {}, "data"),
        ("last_n_days", {"n": 7}, "data"),
        ("last_n_months", {"n": 3}, "data"),
    ],
)
def test_a_period_by_name_is_found_on_the_asked_day_one_anchored_to_now_on_the_data_clock(
    kind, fields, clock
):
    asked = D(2026, 10, 5)
    r = RelativePeriod(relative=kind, **fields)
    found = clock_of(r, SNAPSHOT, by_country(period_relative=r), asked)
    assert found == {"asked": asked, "data": WED}[clock]  # dw.sales holds to 07-29


def test_a_month_by_name_past_the_data_is_its_whole_month_said_to_be_of_the_days_held():
    """2026-10-05, example: "7월" asked on 10-05 was 07-01..07-29, the data's days, said as the
    month's. On the asked day it is July whole, and the answer says the part held."""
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


@pytest.mark.parametrize("planned", [False, True])
def test_either_compiler_s_answer_says_the_part_held_once(planned):
    from knoria_core.query.plan.shadow import SHAPES, PlanUse

    july = by_country(period_relative=RelativePeriod(relative="named", month=7))
    found = answer(
        "7월 국가별 매출",
        SNAPSHOT,
        client=FakeModel(july.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
        plan=PlanUse(shapes=SHAPES) if planned else PlanUse(),
    )
    assert found.status == "answered"
    assert [n.code for n in found.notes].count("period.covered_until") == 1


def test_a_stale_hint_of_the_newest_data_never_moves_the_days_code_finds():
    """2026-10-05: the newest data is measured beside the model's reading (answer's
    `fresh`), so the model may be shown an older newest day. The days of a relative
    period are found on the measured one: what the model read only hinted."""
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
    assert found.spec.period == Period(start=D(2026, 7, 28), end=D(2026, 7, 28))
    # The model was asked with the hint, the data's last day as kept.
    payload = _json.loads(model.calls[0]["messages"][-1]["content"][0]["text"])
    assert payload["data_until"] == "2026-07-20"
    # Without the measured knowledge, the same reading falls on the hint's yesterday.
    alone = answer(
        "어제 국가별 매출",
        hinted,
        client=FakeModel(yesterday.model_dump(mode="json")),
        model_id="m",
        run_sql=lambda *a: result_rows(),
        today=D(2026, 10, 5),
    )
    assert alone.spec.period == Period(start=D(2026, 7, 19), end=D(2026, 7, 19))


def test_a_month_by_name_with_a_stale_hint_says_the_part_held_on_the_measured_day():
    """79's check (2026-10-05): "7월" asked on 10-05, the model shown 07-20 as the data's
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
