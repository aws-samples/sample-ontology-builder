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

from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan.periods import relative_days
from knoria_core.query.relative_days import data_clock, resolved, stated_for_relative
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
