"""Two readings of a document's words that take a date by a part of it (its hour, the day of the
week, the month two dates are of), compared by the dates that have it (core.query.same_figures).
"""

from typing import Any

import pytest
from test_query_semantics import column, snapshot, table

from core.knowledge.date_parts import PARTS
from core.query.same_figures import (
    Dates,
    conditions_alike,
    conditions_apart,
    dates_of,
    figures_alike,
    measures_alike,
)
from core.query.spec import ConditionTree, Expression, Measure

# Two times of a row, and a column that holds days alone.
TIMES = Dates(
    [("t.a", "day")],
    {
        ("t.a", f"{of}.{name}"): (of, part)
        for of in ("at", "due", "day")
        for name, part in PARTS.items()
    },
)


def of_part(column: str, op: str, value: str | list[str] = "") -> dict:
    return {"table": "t.a", "column": column, "op": op, "value": value}


def held_to(column: str, op: str, other: str) -> dict:
    one, two = ({"table": "t.a", "column": c} for c in (column, other))
    return {"columns": {"column": one, "op": op, "other": two}}


def tree(**said: Any) -> ConditionTree:
    return ConditionTree.model_validate(said)


def as_one(**said: Any) -> ConditionTree:
    return tree(all_of=[said])


def months(column: str) -> dict:
    """Which month a date is of, counted from one."""
    parts = (f"{column}.year", f"{column}.month_of_year")
    year, month = ({"column": {"table": "t.a", "column": p}} for p in parts)
    return {
        "op": "+",
        "left": {"op": "*", "left": year, "right": {"number": 12}},
        "right": month,
    }


NIGHT = {"any_of": [of_part("at.hour_of_day", ">=", "22"), of_part("at.hour_of_day", "<", "6")]}
WEEKDAY = of_part("at.day_of_week", "<=", "5")
SAME_MONTH = held_to("at.year_month", "=", "due.year_month")
LATER_MONTH = held_to("at.year_month", ">", "due.year_month")
APRIL = of_part("at.year_month", "=", "2031-04")
MONDAY = of_part("at.day_of_week", "=", "1")
SUNDAY = of_part("at.date", "=", "2031-04-06")


@pytest.mark.parametrize(
    ("one", "other"),
    [
        # From ten at night until six: what is no day, or by the clock.
        (
            NIGHT,
            {
                "none_of": [
                    {
                        "all_of": [
                            of_part("at.hour_of_day", ">=", "6"),
                            of_part("at.hour_of_day", "<", "22"),
                        ]
                    }
                ]
            },
        ),
        (
            NIGHT,
            {
                "any_of": [
                    of_part("at.time_of_day", ">=", "22:00"),
                    of_part("at.time_of_day", "<=", "05:59"),
                ]
            },
        ),
        (WEEKDAY, of_part("at.day_of_week", "not in", ["6", "7"])),
        (
            of_part("at.day_of_month", "in", ["1", "11"]),
            {
                "any_of": [
                    of_part("at.day_of_month", "=", "11"),
                    of_part("at.day_of_month", "=", "1"),
                ]
            },
        ),
        (
            of_part("at.quarter_of_year", "=", "1"),
            of_part("at.month_of_year", "in", ["1", "2", "3"]),
        ),
        # One month of one year: by the two, and by its days.
        (
            APRIL,
            {
                "all_of": [
                    of_part("at.year", "=", "2031"),
                    of_part("at.month_of_year", "=", "4"),
                ]
            },
        ),
        (
            APRIL,
            {"all_of": [of_part("at", ">=", "2031-04-01"), of_part("at", "<", "2031-05-01")]},
        ),
        # A day that is a Sunday, and is said to be.
        (SUNDAY, {"all_of": [SUNDAY, of_part("at.day_of_week", "=", "7")]}),
        # Two dates of one month, and one of a later month than the other.
        (
            SAME_MONTH,
            {
                "all_of": [
                    held_to("at.month_of_year", "=", "due.month_of_year"),
                    held_to("at.year", "=", "due.year"),
                ]
            },
        ),
        (
            LATER_MONTH,
            {
                "compared": {
                    "expression": {"op": "-", "left": months("at"), "right": months("due")},
                    "op": ">=",
                    "value": 1,
                }
            },
        ),
    ],
)
def test_a_part_of_a_date_is_told_by_the_dates_that_have_it(one, other):
    a, b = as_one(**one), as_one(**other)
    assert conditions_alike(a, b, TIMES) and conditions_alike(b, a, TIMES)
    assert not conditions_apart(a, b, TIMES)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (NIGHT, of_part("at.hour_of_day", ">=", "22")),
        (
            NIGHT,
            {
                "any_of": [
                    of_part("at.hour_of_day", ">=", "22"),
                    of_part("at.hour_of_day", "<=", "6"),
                ]
            },
        ),
        (
            NIGHT,
            {
                "any_of": [
                    of_part("at.time_of_day", ">=", "22:01"),
                    of_part("at.time_of_day", "<", "06:00"),
                ]
            },
        ),
        (
            of_part("at.time_of_day", ">=", "09:30"),
            of_part("at.time_of_day", ">", "09:30"),
        ),
        (WEEKDAY, of_part("at.day_of_week", "<", "5")),
        (WEEKDAY, of_part("due.day_of_week", "<=", "5")),
        (
            of_part("at.day_of_month", "in", ["1", "11"]),
            of_part("at.day_of_month", "in", ["1", "12"]),
        ),
        # The last day of a month is not its 31st, nor any day past the 28th.
        (of_part("at.days_left_in_month", "=", "0"), of_part("at.day_of_month", "=", "31")),
        (of_part("at.days_left_in_month", "=", "0"), of_part("at.day_of_month", ">=", "28")),
        (APRIL, of_part("at.month_of_year", "=", "4")),
        (APRIL, {"all_of": [of_part("at", ">=", "2031-04-01"), of_part("at", "<", "2031-05-02")]}),
        (SUNDAY, {"all_of": [SUNDAY, MONDAY]}),
        # The first Monday of a month is its 7th at the latest; by the 8th it may be the second.
        (
            {"all_of": [MONDAY, of_part("at.day_of_month", "<=", "7")]},
            {"all_of": [MONDAY, of_part("at.day_of_month", "<=", "8")]},
        ),
        # The June of a year before is by May of this one.
        (
            {
                "all_of": [
                    of_part("at.month_of_year", "<=", "5"),
                    of_part("at.year_month", "<=", "2031-05"),
                ]
            },
            {
                "all_of": [
                    of_part("at.month_of_year", "<=", "6"),
                    of_part("at.year_month", "<=", "2031-05"),
                ]
            },
        ),
        # Where no time is written, there is no hour.
        (
            {"any_of": [of_part("at.hour_of_day", "is null"), NIGHT["any_of"][0]]},
            NIGHT["any_of"][0],
        ),
        # The month of another year, a later day of one month, two months later.
        (SAME_MONTH, held_to("at.month_of_year", "=", "due.month_of_year")),
        (SAME_MONTH, held_to("at.date", "=", "due.date")),
        (LATER_MONTH, held_to("at.date", ">", "due.date")),
        (LATER_MONTH, held_to("at.year_month", ">=", "due.year_month")),
        (
            LATER_MONTH,
            {
                "compared": {
                    "expression": {"op": "-", "left": months("at"), "right": months("due")},
                    "op": ">=",
                    "value": 2,
                }
            },
        ),
    ],
)
def test_two_parts_of_a_date_that_keep_other_rows_are_two(one, other):
    a, b = as_one(**one), as_one(**other)
    assert not conditions_alike(a, b, TIMES) and not conditions_alike(b, a, TIMES)
    assert conditions_apart(a, b, TIMES)
    assert conditions_alike(a, a, TIMES) and conditions_alike(b, b, TIMES)


def test_a_part_decides_beside_other_conditions():
    """On weekday nights: each of the two left out, or the limit of one moved, keeps others."""
    both = tree(all_of=[WEEKDAY, NIGHT])
    spelled = tree(
        any_of=[
            {"all_of": [of_part("at.hour_of_day", ">=", "22"), WEEKDAY]},
            {"all_of": [of_part("at.hour_of_day", "<", "6"), WEEKDAY]},
        ]
    )
    assert conditions_alike(both, spelled, TIMES)
    for other in (
        as_one(**WEEKDAY),
        as_one(**NIGHT),
        tree(all_of=[of_part("at.day_of_week", "<=", "6"), NIGHT]),
        tree(all_of=[WEEKDAY, NIGHT, of_part("at.month_of_year", "!=", "2")]),
        tree(all_of=[WEEKDAY, NIGHT, of_part("kind", "=", "x")]),
        tree(all_of=[WEEKDAY, NIGHT, of_part("at", ">=", "2031-04-01")]),
    ):
        assert not conditions_alike(both, other, TIMES), other


def test_a_date_that_is_missing_has_no_part():
    """A weekday is a day, and what is neither Saturday nor Sunday may be no day at all."""
    held = of_part("at.day_of_week", "is not null")
    assert conditions_alike(as_one(**held), as_one(**of_part("at", "is not null")), TIMES)
    rest = of_part("at.day_of_week", "not in", ["6", "7"])
    assert conditions_alike(as_one(**WEEKDAY), tree(all_of=[held, rest]), TIMES)
    # (Where neither says anything of a missing date it is not decided.)
    assert conditions_alike(as_one(**WEEKDAY), as_one(**rest), TIMES)
    assert not conditions_alike(tree(all_of=[held, rest]), tree(any_of=[rest, held]), TIMES)


def test_days_alone_are_told_apart_by_their_parts_too():
    first = as_one(**of_part("day.day_of_month", "=", "1"))
    assert conditions_alike(first, tree(none_of=[of_part("day.day_of_month", ">", "1")]), TIMES)
    assert not conditions_alike(first, as_one(**of_part("day.day_of_month", "<=", "2")), TIMES)
    assert not conditions_alike(first, as_one(**of_part("day.day_of_week", "=", "1")), TIMES)


def figure(**said: Any) -> list[Measure]:
    return [Measure.model_validate({"label": "n", "table": "t.a", **said})]


def test_the_different_days_of_a_time_are_neither_its_times_nor_its_rows():
    def different(column: str, *kept: dict) -> list[Measure]:
        return figure(aggregation="count_distinct", column=column, filters=[*kept])

    of_days = different("at.date")
    assert measures_alike(of_days, of_days, TIMES)
    for other in (
        different("at"),
        different("at.year_month"),
        different("at.day_of_month"),
        different("due.date"),
        figure(aggregation="count"),
        different("at.date", WEEKDAY),
    ):
        assert not measures_alike(of_days, other, TIMES)
    late = {"none_of": [of_part("at.day_of_week", "in", ["6", "7"])]}
    assert measures_alike(different("at.date", WEEKDAY), different("at.date", late), TIMES)


def test_a_number_by_a_part_of_a_date_is_the_one_each_part_is_given():
    def by_weekday(*given: tuple[str, float]) -> Expression:
        numbers = [{"value": v, "number": n} for v, n in given]
        said = {"table": "t.a", "column": "at.day_of_week", "numbers": numbers, "otherwise": 1}
        return Expression.model_validate({"mapped": said})

    def by_case(limit: str) -> Expression:
        branches = [
            {"when": of_part("at.day_of_week", op, v), "then": {"number": n}}
            for op, v, n in ((">", limit, 2), ("=", limit, 1.5))
        ]
        return Expression.model_validate(
            {"case": {"branches": branches, "otherwise": {"number": 1}}}
        )

    paid = by_weekday(("6", 1.5), ("7", 2))
    assert figures_alike(paid, by_case("6"), TIMES)
    assert not figures_alike(paid, by_case("5"), TIMES)
    assert not figures_alike(paid, by_weekday(("6", 1.5)), TIMES)


def test_what_no_part_can_be_is_the_same_only_as_it_is_written():
    """Such a condition is refused where it is compiled; nothing is said of its rows here."""
    never = as_one(**of_part("at.hour_of_day", "=", "24"))
    assert conditions_alike(never, never, TIMES)
    assert not conditions_alike(never, as_one(**of_part("at.hour_of_day", "=", "0")), TIMES)
    assert not conditions_apart(never, as_one(**of_part("at.hour_of_day", "=", "0")), TIMES)
    text = as_one(**of_part("at.time_of_day", "like", "09:%"))
    assert conditions_alike(text, text, TIMES)
    assert not conditions_apart(text, as_one(**of_part("at.hour_of_day", "=", "9")), TIMES)
    fifth, sixth = (as_one(**of_part("at.day_of_week", "like", n)) for n in "56")
    assert not conditions_alike(fifth, sixth, TIMES) and not conditions_apart(fifth, sixth, TIMES)


def test_which_dates_are_days_and_which_names_are_a_part_of_one_the_catalog_tells():
    view = snapshot(
        [table("t.a", [column("at", "timestamp", "time"), column("day", "date", "time")])]
    )
    for of, one in (("day", True), ("at", False)):
        # The days of a column that holds days alone are what it holds.
        each, by_day = (
            figure(aggregation="count_distinct", column=column) for column in (of, f"{of}.date")
        )
        assert measures_alike(each, by_day, dates_of(view, *each, *by_day)) == one
    night, first = as_one(**NIGHT), as_one(**of_part("day.day_of_month", "=", "1"))
    read = dates_of(view, night, first)
    assert read == {("t.a", "day")}
    assert {name: (of, part.name) for (_, name), (of, part) in read.parts.items()} == {
        "at.hour_of_day": ("at", "hour_of_day"),
        "day.day_of_month": ("day", "day_of_month"),
    }


def test_a_column_whose_name_ends_like_a_part_is_a_column_where_it_is_none():
    """A field of a JSON column may be called year, or date: told by the names given."""
    year = as_one(**of_part("payload.year", ">=", "2031"))
    assert conditions_alike(year, tree(none_of=[of_part("payload.year", "<", "2031")]), TIMES)
    assert not conditions_alike(year, as_one(**of_part("payload.year", ">", "2031")), TIMES)
    # By itself a part no one names so is a number like another.
    assert conditions_alike(as_one(**WEEKDAY), as_one(**WEEKDAY))
    assert not conditions_alike(as_one(**WEEKDAY), as_one(**of_part("at.day_of_week", "<", "5")))
