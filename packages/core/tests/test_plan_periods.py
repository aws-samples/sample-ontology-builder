"""Relative periods on the calendar and a stated period's quote (query-compiler.md):
each row of the definition table, today = T, a week starting on Monday."""

import calendar
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from core.knowledge.model import MODEL
from core.query.plan import periods
from core.query.plan.errors import ResolveError
from core.query.plan.periods import (
    bucket_start,
    check_quote,
    clock_from,
    month_end,
    relative_days,
    shifted_bucket,
    shifted_period,
    states_year,
)
from core.query.spec import Measure, Period, PlanSpec, QuerySpec, RelativePeriod

T = date(2026, 9, 27)  # a Sunday


def days(relative, today=T, **fields):
    return relative_days(RelativePeriod(relative=relative, **fields), today)


@pytest.mark.parametrize(
    "relative, fields, start, end",
    [
        ("today", {}, T, T),
        ("yesterday", {}, date(2026, 9, 26), date(2026, 9, 26)),
        ("this_week", {}, date(2026, 9, 21), T),
        ("last_week", {}, date(2026, 9, 14), date(2026, 9, 20)),
        ("this_month", {}, date(2026, 9, 1), T),
        ("last_month", {}, date(2026, 8, 1), date(2026, 8, 31)),
        ("this_year", {}, date(2026, 1, 1), T),
        ("last_year", {}, date(2025, 1, 1), date(2025, 12, 31)),
        ("last_n_days", {"n": 7}, date(2026, 9, 20), date(2026, 9, 26)),
        ("last_n_months", {"n": 3}, date(2026, 6, 27), date(2026, 9, 26)),
        ("named", {"month": 7}, date(2026, 7, 1), date(2026, 7, 31)),
        ("named", {"month": 9}, date(2026, 9, 1), T),
        ("named", {"month": 7, "day": 3}, date(2026, 7, 3), date(2026, 7, 3)),
        ("named", {"month": 9, "day": 27}, T, T),
    ],
)
def test_each_relative_period_is_the_days_the_definition_table_gives(relative, fields, start, end):
    assert days(relative, **fields) == (start, end)


def test_a_month_named_without_its_year_is_the_latest_one_passed_or_under_way():
    january_10 = date(2026, 1, 10)
    assert days("named", january_10, month=12) == (date(2025, 12, 1), date(2025, 12, 31))
    assert days("named", january_10, month=1) == (date(2026, 1, 1), january_10)


def test_a_day_named_without_its_year_is_the_latest_one_on_or_before_today():
    assert days("named", month=12, day=25) == (date(2025, 12, 25), date(2025, 12, 25))
    # A 29 February is the leap year's before.
    assert days("named", month=2, day=29) == (date(2024, 2, 29), date(2024, 2, 29))
    with pytest.raises(ResolveError) as refused:
        days("named", month=4, day=31)
    assert refused.value.code == "period.no_such_day"
    assert refused.value.params == {"month": 4, "day": 31}


def test_a_week_starts_on_monday_and_the_last_n_days_leave_today_out():
    monday = date(2026, 9, 21)
    assert days("this_week", monday) == (monday, monday)
    assert days("last_week", monday) == (date(2026, 9, 14), date(2026, 9, 20))
    assert days("last_n_days", monday, n=1) == (date(2026, 9, 20), date(2026, 9, 20))


def test_the_last_n_months_reach_back_across_years_from_a_day_clamped_to_its_month():
    january_31 = date(2026, 1, 31)
    # 31 November is its last day; 13 months back is a December two years before.
    assert days("last_n_months", january_31, n=2) == (date(2025, 11, 30), date(2026, 1, 30))
    assert days("last_n_months", january_31, n=13) == (date(2024, 12, 31), date(2026, 1, 30))


def test_a_relative_period_of_no_kind_the_table_has_is_a_bug_naming_it():
    with pytest.raises(AssertionError) as bug:
        relative_days(RelativePeriod.model_construct(relative="fortnight"), T)
    assert str(bug.value) == "fortnight"


@pytest.mark.parametrize(
    "relative, fields, needs, extra",
    [
        ("last_n_days", {}, "n", "day, month, to_day, to_month"),
        ("named", {}, "month", "n, to_day, to_month"),
        ("named", {"day": 3}, "month", "n, to_day, to_month"),
        ("today", {"n": 3}, "없음", "day, month, n, to_day, to_month"),
        # A range needs both its ends, and takes no count.
        ("named_range", {"month": 7, "day": 1}, "month, day, to_month, to_day", "n"),
        ("named", {"month": 7, "to_month": 7, "to_day": 15}, "month", "n, to_day, to_month"),
    ],
)
def test_a_relative_period_missing_or_holding_the_wrong_fields_is_refused(
    relative, fields, needs, extra
):
    with pytest.raises(ResolveError) as refused:
        days(relative, **fields)
    assert refused.value.code == "period.relative_fields"
    assert refused.value.params == {"relative": relative, "needs": needs, "extra": extra}


def test_today_is_seoul_s_day_whatever_the_machine_s_zone(monkeypatch):
    """One clock for every project (LOCAL_ZONE): 16:00 UTC is the next day in Seoul."""
    instant = datetime(2026, 9, 27, 16, 0, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    monkeypatch.setattr(periods, "datetime", Clock)
    assert periods.today() == date(2026, 9, 28)


def test_a_month_ends_on_its_last_day_in_every_month_of_a_leap_year_and_another():
    for year in (2024, 2026):
        for month in range(1, 13):
            last = calendar.monthrange(year, month)[1]
            assert month_end(date(year, month, 1)) == date(year, month, last)


@pytest.mark.parametrize(
    "grain, start, n, shifted",
    [
        ("day", date(2026, 9, 27), -2, date(2026, 9, 25)),
        ("week", date(2026, 9, 21), -2, date(2026, 9, 7)),
        ("month", date(2026, 9, 1), -9, date(2025, 12, 1)),
        ("year", date(2026, 1, 1), -2, date(2024, 1, 1)),
    ],
)
def test_a_bucket_starts_on_its_grain_s_first_day_and_shifts_by_whole_buckets(
    grain, start, n, shifted
):
    assert bucket_start(date(2026, 9, 27), grain) == start  # a Sunday
    assert shifted_bucket(start, grain, n) == shifted


@pytest.mark.parametrize(
    "start, end, shift, before",
    [
        # A year before: a leap day's month ends on its last day.
        (date(2024, 2, 1), date(2024, 2, 29), "year_ago", (date(2023, 2, 1), date(2023, 2, 28))),
        # From a month's first day: as many months before, across a year.
        (
            date(2025, 11, 1),
            date(2026, 1, 31),
            "previous",
            (date(2025, 8, 1), date(2025, 10, 31)),
        ),
        # Any other: as many days just before.
        (date(2026, 7, 10), date(2026, 7, 16), "previous", (date(2026, 7, 3), date(2026, 7, 9))),
        # What it opens with: the one day before, however long it is.
        (date(2026, 3, 1), date(2026, 5, 31), "opening", (date(2026, 2, 28), date(2026, 2, 28))),
        (date(2026, 1, 1), date(2026, 1, 1), "opening", (date(2025, 12, 31), date(2025, 12, 31))),
        # And what the one before it opens with, or the same a year before.
        (
            date(2026, 5, 1),
            date(2026, 5, 31),
            "previous_opening",
            (date(2026, 3, 31), date(2026, 3, 31)),
        ),
        (
            date(2026, 5, 8),
            date(2026, 5, 14),
            "previous_opening",
            (date(2026, 4, 30), date(2026, 4, 30)),
        ),
        (
            date(2026, 3, 1),
            date(2026, 3, 31),
            "year_ago_opening",
            (date(2025, 2, 28), date(2025, 2, 28)),
        ),
    ],
)
def test_a_shifted_period_is_the_one_just_before_or_a_year_before(start, end, shift, before):
    assert shifted_period(start, end, shift) == before


@pytest.mark.parametrize(
    "quote, said, stated",
    [
        ("2026년 7월", None, True),
        ("2026-07", None, True),
        ("FY2026 7월", None, True),
        # Two digits: the year as the writer says the quote names it.
        ("'26년 7월", "'26년", True),
        ("26년 7월", "26년", True),
        ("26년 7월", None, False),
        ("26년 7월", "7월", False),  # its words name no year
        ("26년 7월", "2026년", False),  # not the quote's words
        ("25년 7월", "25년", False),  # two digits of another year than the period's
        # A year another than the period's, and a relative word, name none of its days'.
        ("2025년 7월", None, False),
        ("작년 7월", None, False),
        ("올해 3월", None, False),
        ("7월", None, False),
        ("7월 26일", None, False),
        ("지난달", None, False),
        (None, None, False),  # no quote: no words of the question name it
    ],
)
def test_a_quote_states_a_year_or_does_not(quote, said, stated):
    """A year is read off the period's own days (2026-12-03, hardcoding audit A28): no word
    for a year (올해, 작년) states one; the old test of those words is gone with them."""
    period = Period(start=date(2026, 7, 1), end=date(2026, 7, 31), quote=quote, year_said=said)
    assert states_year(period) is stated


def test_a_stated_period_is_the_question_s_own_words_naming_a_year():
    def july(quote):
        return Period(start=date(2026, 7, 1), end=date(2026, 7, 31), quote=quote)

    check_quote(july(None), "7월 매출")  # no quote: a spec stored before quotes were asked
    check_quote(july("2026년 7월"), "2026년 7월 매출")
    # Its spacing aside (the model may write the range without the spaces asked).
    check_quote(july("2026-06-10~2026-06-21"), "2026-06-10 ~ 2026-06-21 기간 매출")
    with pytest.raises(ResolveError) as not_asked:
        check_quote(july("2026년 7월"), "지난달 매출")
    assert not_asked.value.code == "period.quote_not_asked"
    assert not_asked.value.params == {"quote": "2026년 7월"}
    with pytest.raises(ResolveError) as without_year:
        check_quote(july("7월"), "7월 매출")
    assert without_year.value.code == "period.quote_without_year"
    assert without_year.value.params == {"quote": "7월"}


def test_the_model_names_a_relative_period_s_kind_apart_and_its_period_is_stated_days():
    # The model names the kind (period_relative), code finds the days (relative_days);
    # `period` is stated days only.
    schema = QuerySpec.model_json_schema()
    assert schema["properties"]["period_relative"]["anyOf"][0]["$ref"].endswith("RelativePeriod")
    # Stated days carry the question's words naming their year.
    assert "quote" in schema["$defs"]["Period"]["properties"]
    answer = {
        "answerable": True,
        "measures": [{"metric": "m", "label": "매출"}],
        "period": {"relative": "last_month"},
    }
    with pytest.raises(ValidationError):
        QuerySpec.model_validate(answer, context=MODEL)
    assert PlanSpec.model_validate(answer).period == RelativePeriod(relative="last_month")
    stated = QuerySpec.model_validate(
        {**answer, "period": {"start": "2026-07-01", "end": "2026-07-31"}}, context=MODEL
    )
    assert stated.period == Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    assert stated.period.quote is None
    assert QuerySpec(answerable=True, measures=[Measure(metric="m", label="매출")]).period is None


@pytest.mark.parametrize(
    "first, last, clock, found",
    [
        # Begun and ended before today: this year's.
        ((7, 1), (7, 15), date(2026, 9, 27), (date(2026, 7, 1), date(2026, 7, 15))),
        # Begun, not ended: to today, as named(month) runs to today.
        ((7, 1), (7, 15), date(2026, 7, 10), (date(2026, 7, 1), date(2026, 7, 10))),
        # Begun today: today alone, not last year's.
        ((9, 27), (9, 30), date(2026, 9, 27), (date(2026, 9, 27), date(2026, 9, 27))),
        # Not begun yet this year: last year's.
        ((10, 1), (10, 15), date(2026, 9, 27), (date(2025, 10, 1), date(2025, 10, 15))),
        # Across the new year: from the year before its last day.
        ((12, 20), (1, 5), date(2026, 9, 27), (date(2025, 12, 20), date(2026, 1, 5))),
        ((12, 20), (1, 5), date(2026, 12, 25), (date(2026, 12, 20), date(2026, 12, 25))),
        # 29 February: the latest leap year's.
        ((2, 29), (3, 2), date(2026, 9, 27), (date(2024, 2, 29), date(2024, 3, 2))),
        # One day said as a range is that day.
        ((7, 3), (7, 3), date(2026, 9, 27), (date(2026, 7, 3), date(2026, 7, 3))),
    ],
)
def test_a_range_of_days_without_its_year_is_the_latest_begun_by_today(first, last, clock, found):
    period = RelativePeriod(
        relative="named_range", month=first[0], day=first[1], to_month=last[0], to_day=last[1]
    )
    assert relative_days(period, clock) == found


def test_a_range_naming_a_day_no_year_has_is_refused():
    period = RelativePeriod(relative="named_range", month=2, day=30, to_month=3, to_day=2)
    with pytest.raises(ResolveError) as refused:
        relative_days(period, T)
    assert refused.value.code == "period.no_such_range"
    assert refused.value.params == {"start": "2/30", "end": "3/2"}


@pytest.mark.parametrize(
    "clock, week",
    [
        # Its Monday is today: this year's week, begun.
        (date(2026, 9, 28), (date(2026, 9, 28), date(2026, 10, 4))),
        # The day before it: last year's (2025-09-30 a Tuesday).
        (date(2026, 9, 27), (date(2025, 9, 29), date(2025, 10, 5))),
    ],
)
def test_a_month_s_last_week_without_its_year_is_the_latest_begun_by_today(clock, week):
    assert days("month_last_week", clock, month=9) == week


@pytest.mark.parametrize(
    "relative, fields",
    [
        ("named", {"month": 6}),
        ("named_range", {"month": 6, "day": 1, "to_month": 6, "to_day": 15}),
        ("month_last_week", {"month": 6}),
    ],
)
def test_a_period_by_name_said_from_a_stated_day_is_refused(relative, fields):
    """Definition table period.from_day: a period by name is found on its own days, from
    no clock's: a stated day to find it from is refused, whichever kind it is."""
    stated = Period(start=date(2026, 6, 22), end=date(2026, 6, 22), quote="2026년 6월 22일")
    period = RelativePeriod(relative=relative, from_day=stated, **fields)
    with pytest.raises(ResolveError) as refused:
        clock_from(period, T, "2026년 6월 22일 기준 6월 매출")
    assert refused.value.code == "period.from_day_named"
    assert refused.value.params == {"relative": relative}
    # The same day is a relative period's clock.
    week = RelativePeriod(relative="last_n_days", n=7, from_day=stated)
    assert clock_from(week, T, "2026년 6월 22일 기준 최근 7일 매출") == date(2026, 6, 22)
