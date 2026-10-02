"""Relative periods on the calendar and a stated period's quote (COMPILER-DESIGN.md §2.1):
each row of the definition table, today = T, a week starting on Monday."""

from datetime import date

import pytest
from pydantic import ValidationError

from knoria_core.knowledge.model import MODEL
from knoria_core.query.plan.errors import ResolveError
from knoria_core.query.plan.periods import check_quote, relative_days, states_year
from knoria_core.query.spec import Measure, Period, PlanSpec, QuerySpec, RelativePeriod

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


def test_a_week_starts_on_monday_and_the_last_n_days_leave_today_out():
    monday = date(2026, 9, 21)
    assert days("this_week", monday) == (monday, monday)
    assert days("last_week", monday) == (date(2026, 9, 14), date(2026, 9, 20))
    assert days("last_n_days", monday, n=1) == (date(2026, 9, 20), date(2026, 9, 20))


@pytest.mark.parametrize(
    "relative, fields",
    [("last_n_days", {}), ("named", {}), ("named", {"day": 3}), ("today", {"n": 3})],
)
def test_a_relative_period_missing_or_holding_the_wrong_fields_is_refused(relative, fields):
    with pytest.raises(ResolveError) as refused:
        days(relative, **fields)
    assert refused.value.code == "period.relative_fields"


@pytest.mark.parametrize(
    "quote, stated",
    [
        ("2026년 7월", True),
        ("2026-07", True),
        ("'26년 7월", True),
        ("26년 7월", True),
        ("작년 7월", True),
        ("올해 3월", True),
        ("7월", False),
        ("7월 3일", False),
        ("지난달", False),
    ],
)
def test_a_quote_states_a_year_or_does_not(quote, stated):
    assert states_year(quote) is stated


def test_a_stated_period_is_the_question_s_own_words_naming_a_year():
    check_quote(None, "7월 매출")  # no quote: the model is not asked for one yet
    check_quote("2026년 7월", "2026년 7월 매출")
    with pytest.raises(ResolveError) as not_asked:
        check_quote("2026년 7월", "지난달 매출")
    assert not_asked.value.code == "period.quote_not_asked"
    with pytest.raises(ResolveError) as without_year:
        check_quote("7월", "7월 매출")
    assert without_year.value.code == "period.quote_without_year"


def test_the_model_names_a_relative_period_s_kind_apart_and_its_period_is_stated_days():
    # Since 6.2c (e5, 2026-10-02) the model names the kind (period_relative), code finds
    # the days (relative_days); `period` is stated days only, as before.
    schema = QuerySpec.model_json_schema()
    assert schema["properties"]["period_relative"]["anyOf"][0]["$ref"].endswith("RelativePeriod")
    assert "quote" not in schema["$defs"]["Period"]["properties"]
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
