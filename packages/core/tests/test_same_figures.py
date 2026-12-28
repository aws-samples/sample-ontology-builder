"""Two readings of a document's words compared by what they compute (core.query.
same_figures): a pattern by the texts it keeps, the classes of a row by the rows of each, a time
by how long it is from another. And whether what one computes keeps its digits."""

import hashlib
import itertools
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel
from test_written_sql import PLANT

from core.query.same_figures import (
    _Rows,
    classes_alike,
    conditions_alike,
    conditions_apart,
    digits_lost,
    figures_alike,
    measures_alike,
    measures_apart,
    one_name,
    times_of,
)
from core.query.spec import Condition, ConditionTree, Expression, Labels, Measure
from core.query.written_sql import Reader


def rows(column: str, op: str, value: str | list[str] | None = None) -> dict:
    return {"table": "t.a", "column": column, "op": op, "value": value}


def kept(op: str, value: str | list[str]) -> Condition:
    return Condition.model_validate(rows("kind", op, value))


def classes(*each: tuple[str, dict], rest: str | None = None) -> Labels:
    branches = [{"label": name, "when": of} for name, of in each]
    return Labels.model_validate({"branches": branches, "otherwise": rest})


LOW = ("low", rows("size", "<", "3"))
MID = ("middling", rows("size", "between", ["3", "6"]))
HIGH = ("high", rows("size", ">", "6"))


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        (kept("like", "%Storm%"), kept("like", "%Storm%"), True),
        (kept("like", "%Storm%"), kept("like", "Storm%"), False),
        (kept("like", "%Storm%"), kept("like", "%Storm"), False),
        (kept("like", "%Storm%"), kept("=", "Storm"), False),
        (kept("like", "%Storm%"), kept("like", "%Calm%"), False),
        (kept("like", "%Storm%"), kept("not like", "%Storm%"), False),
        (kept("like", "A_1"), kept("like", "A%1"), False),
        (kept("like", "Storm"), kept("=", "Storm"), True),
        # A pattern is no rule of another writing's: what stands for itself does.
        (kept("like", "a.c%"), kept("like", "abc%"), False),
        (kept("not in", ["x", "y"]), kept("not in", ["y", "x"]), True),
    ],
)
def test_a_pattern_is_told_by_the_texts_it_keeps(one, other, alike):
    assert conditions_alike(one, other) is alike
    assert conditions_alike(other, one) is alike


@pytest.mark.parametrize(("op", "value"), [("between", ["3"]), ("between", "3"), (">", [])])
def test_a_condition_of_too_few_values_is_the_same_only_as_it_is_written(op, value):
    """What a writer wrote is compared before the compiler refuses it."""
    short, whole = kept(op, value), kept("between", ["3", "6"])
    assert conditions_alike(short, kept(op, value))
    assert not conditions_alike(short, whole) and not conditions_alike(whole, short)
    assert not conditions_apart(short, whole)


def test_a_class_of_the_rest_is_the_one_its_rows_are_written_for():
    told = classes(LOW, MID, HIGH)
    assert classes_alike(told, classes(LOW, MID, rest="high"))
    # In another order, or by the first that holds, each has the same rows.
    assert classes_alike(told, classes(HIGH, LOW, MID))
    assert classes_alike(told, classes(LOW, ("middling", rows("size", "<=", "6")), HIGH))
    assert not classes_alike(told, classes(LOW, ("middling", rows("size", "<", "6")), HIGH))
    # One of them has no rest, and the rows of none of its classes are of the other's.
    assert not classes_alike(classes(LOW, MID), classes(LOW, MID, rest="high"))
    assert not classes_alike(classes(LOW, MID), told)


def test_a_class_is_the_one_called_alike():
    told = classes(LOW, MID, HIGH)
    longer = classes(("Low  Risk", LOW[1]), ("middling risk", MID[1]), rest="HIGH risk")
    assert classes_alike(told, longer) and classes_alike(longer, told)
    turned = classes(("high", LOW[1]), MID, ("low", HIGH[1]))
    assert not classes_alike(told, turned)
    assert not classes_alike(told, classes(LOW, MID, ("severe", HIGH[1])))
    # Two of one name are one class.
    twice = classes(LOW, HIGH, ("low", MID[1]))
    assert classes_alike(twice, classes(("low", rows("size", "<=", "6")), HIGH))


@pytest.mark.parametrize(
    ("whole", "part"), [("complete", "incomplete"), ("완전", "불완전"), ("完全", "不完全")]
)
def test_a_name_that_holds_another_classs_own_is_not_that_class(whole, part):
    """Two readings that name them the other way round were one: each name is, or holds, the
    other's."""
    one = classes((whole, HIGH[1]), (part, LOW[1]))
    turned = classes((part, HIGH[1]), (whole, LOW[1]))
    assert classes_alike(one, one)
    assert not classes_alike(one, turned) and not classes_alike(turned, one)
    # Nor where one of the two is given no limit.
    high, low = classes((whole, HIGH[1])), classes((part, HIGH[1]))
    assert classes_alike(high, high, unset=([part], [part]))
    assert not classes_alike(high, low, unset=([part], [whole]))
    # Alone in both, the longer name is the shorter's.
    assert classes_alike(high, low)
    # Told by the names of either reading, whichever has both.
    assert one_name(whole, part, [whole], [part]) and one_name(part, whole, [part], [whole])
    for x, y in ((whole, part), (part, whole)):
        assert not one_name(x, y, [whole, part], [y]) and not one_name(x, y, [x], [whole, part])


def test_the_classes_given_no_limit_are_the_same_of_both():
    told = classes(LOW)

    def alike(one: list[str], other: list[str]) -> bool:
        return classes_alike(told, told, unset=(one, other))

    assert alike([], []) and alike(["high"], ["High"]) and alike(["high", "mid"], ["mid", "high"])
    assert alike(["high", "mid"], ["the mid one", "high risk"])
    assert alike(["complete", "incomplete"], ["incomplete", "complete"])
    for one, other in (
        (["high"], []),
        ([], ["high"]),
        (["high"], ["high", "mid"]),
        (["high", "mid"], ["high"]),
        (["high"], ["mid"]),
        (["high", "mid"], ["high", "far"]),
        # Two of one are not one of the other each.
        (["high", "high risk"], ["high", "far"]),
        (["high mid"], ["high", "mid"]),
        (["high mid", "far"], ["high", "mid"]),
        (["high", "mid"], ["high mid", "far"]),
    ):
        assert not alike(one, other), (one, other)
    # One of them a class with a limit in the other.
    assert not classes_alike(classes(LOW, HIGH), told, unset=([], ["high"]))


def test_a_class_no_row_made_is_of_is_compared_as_it_is_written():
    # The second is of no row, whatever its size: the first holds it.
    never = ("huge", rows("size", ">", "9"))
    assert classes_alike(classes(HIGH, never), classes(HIGH, never))
    assert not classes_alike(classes(HIGH, never), classes(HIGH, ("huge", rows("size", ">", "12"))))
    assert not classes_alike(classes(HIGH, never), classes(HIGH))
    # A set of codes is no value these rows hold: as written, or two readings.
    coded = {"table": "t.a", "column": "kind", "op": "in", "code_set": "c1"}
    listed, other = (("listed", coded | {"code_set": c}) for c in ("c1", "c2"))
    assert classes_alike(classes(listed, rest="no"), classes(listed, rest="no"))
    assert not classes_alike(classes(listed, rest="no"), classes(other, rest="no"))


# ---- times ---------------------------------------------------------------------------


def when(name: str) -> dict:
    return {"column": {"table": "t.a", "column": name}}


def between(start: dict | str, end: dict | str, unit: str, whole: bool = False) -> dict:
    ends = [when(x) if isinstance(x, str) else x for x in (start, end)]
    return {"elapsed": {"start": ends[0], "end": ends[1], "unit": unit, "whole": whole}}


def so_long(e: dict, op: str, value: float) -> ConditionTree:
    return ConditionTree.model_validate({"compared": {"expression": e, "op": op, "value": value}})


def side_by_side(one: str, op: str, other: str) -> ConditionTree:
    ends = {"column": when(one)["column"], "op": op, "other": when(other)["column"]}
    return ConditionTree.model_validate({"columns": ends})


def over(e: dict, by: float) -> dict:
    return {"op": "/", "left": e, "right": {"number": by}}


# The columns of these that hold days alone.
DAYS = frozenset({("t.a", "due_on"), ("t.a", "paid_on")})
BOTH = [when("extended_to"), when("due_at")]
MOMENTS = {
    "today": {"today": True},
    "july_31": {"day": "2026-07-31"},
    "extended_else_due": {"first_of": BOTH},
    "due_else_extended": {"first_of": BOTH[::-1]},
    "later": {"latest_of": BOTH},
    "later_turned": {"latest_of": BOTH[::-1]},
    "earlier": {"earliest_of": BOTH},
    "extended_due_extended": {"first_of": [*BOTH, BOTH[0]]},
    "later_known": {"first_of": [{"latest_of": BOTH}, *BOTH]},
    "earlier_known": {"first_of": [{"earliest_of": BOTH}, *BOTH]},
}


def lasting(said: str) -> ConditionTree:
    """Rows kept by how long it is from one moment to another: "made_at due_at hour <= 24",
    "whole hour" where the part of one left over is dropped."""
    start, end, *whole, unit, op, value = said.split()
    ends = [MOMENTS.get(x, x) for x in (start, end)]
    return so_long(between(*ends, unit, whole=bool(whole)), op, float(value))


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        # Ten minutes by the minute, by the second, and the way back.
        ("due_at done_at minute <= 10", "due_at done_at second <= 600", True),
        ("due_at done_at minute <= 10", "done_at due_at minute >= -10", True),
        ("due_at done_at minute <= 10", "due_at done_at minute < 10", False),
        ("due_at done_at minute <= 10", "due_at done_at minute <= 9", False),
        ("due_at done_at minute <= 10", "due_at done_at minute < 11", False),
        ("due_at done_at whole minute <= 10", "due_at done_at minute < 11", True),
        ("due_at done_at minute <= 10", "done_at due_at minute <= 10", False),
        ("due_at done_at minute <= 10", "made_at done_at minute <= 10", False),
        # 24 hours are 1440 minutes. Counted whole they let in the hour that has begun, as
        # the first hour after is none; under 24 of either is the same.
        ("made_at due_at hour <= 24", "made_at due_at minute <= 1440", True),
        ("made_at due_at hour <= 1.5", "made_at due_at minute <= 90", True),
        ("made_at due_at whole hour <= 24", "made_at due_at minute <= 1440", False),
        ("made_at due_at whole hour <= 24", "made_at due_at hour <= 24", False),
        ("made_at due_at whole hour <= 24", "made_at due_at hour < 25", True),
        ("made_at due_at whole hour < 24", "made_at due_at minute < 1440", True),
        ("made_at due_at whole hour > 0", "made_at due_at hour > 0", False),
        ("made_at due_at whole hour > 0", "made_at due_at hour >= 1", True),
        ("made_at due_at hour <= 24", "made_at due_at hour < 24", False),
        # A day by the calendar is no 24 hours, and is whole however it is told.
        ("made_at due_at day <= 1", "made_at due_at minute <= 1440", False),
        ("made_at due_at day <= 1", "made_at due_at whole day <= 1", True),
        ("made_at due_at day <= 1", "made_at due_at day <= 2", False),
        ("made_at due_at day < 2", "made_at due_at day <= 1", True),
        ("made_at today day > 30", "made_at today day >= 30", False),
        ("made_at today day > 30", "made_at july_31 day > 30", False),
        ("made_at july_31 day > 30", "made_at july_31 day >= 31", True),
        ("made_at july_31 day > 30", "made_at july_31 day > 31", False),
        # A month by the calendar is no number of days: four weeks from the last of January, 31
        # days from the first of July. A year is twelve, of either told.
        ("made_at due_at month >= 1", "made_at due_at day >= 28", False),
        ("made_at due_at month >= 1", "made_at due_at day >= 30", False),
        ("made_at due_at month >= 1", "made_at due_at day >= 31", False),
        ("made_at due_at month >= 3", "made_at due_at day >= 90", False),
        ("made_at due_at year >= 1", "made_at due_at day >= 365", False),
        ("made_at due_at month >= 12", "made_at due_at year >= 1", True),
        ("made_at due_at month > 0", "made_at due_at month >= 1", True),
        ("made_at due_at month >= 1", "made_at due_at month >= 2", False),
        ("made_at due_at month < 6", "made_at due_at month <= 6", False),
        ("made_at due_at month <= 3", "due_at made_at month >= -3", True),
        ("made_at due_at month <= 3", "due_at made_at month <= 3", False),
        ("made_at due_at year >= 3", "made_at due_at year >= 4", False),
        ("made_at today year >= 3", "made_at today year > 3", False),
        # Which moment: the first that has a value, the later, the earlier.
        ("done_at extended_else_due second >= 0", "done_at due_at second >= 0", False),
        ("done_at extended_else_due second >= 0", "done_at due_else_extended second >= 0", False),
        ("done_at extended_else_due second >= 0", "done_at later second >= 0", False),
        ("done_at later second >= 0", "done_at earlier second >= 0", False),
        ("done_at later second >= 0", "done_at later_turned second >= 0", True),
        # Where one has no value: the first is the next, the later and the earlier are none.
        ("done_at extended_else_due second >= 0", "done_at extended_to second >= 0", False),
        (
            "done_at extended_else_due second >= 0",
            "done_at extended_due_extended second >= 0",
            True,
        ),
        ("done_at later second >= 0", "done_at later_known second >= 0", False),
        ("done_at earlier second >= 0", "done_at earlier_known second >= 0", False),
    ],
)
def test_rows_kept_by_how_long_it_is_from_one_time_to_another(one, other, alike):
    a, b = lasting(one), lasting(other)
    assert conditions_alike(a, b) is alike and conditions_alike(b, a) is alike
    assert conditions_alike(a, a) and conditions_alike(b, b)


def test_hours_made_of_minutes_are_held_against_their_own_number():
    minutes = between("made_at", "due_at", "minute")
    for said in ("second <= 86400", "hour <= 24"):
        day_long = lasting(f"made_at due_at {said}")
        assert conditions_alike(so_long(over(minutes, 60), "<=", 24), day_long)
        assert not conditions_alike(so_long(over(minutes, 60), "<", 24), day_long)
        assert not conditions_alike(so_long(over(minutes, 60), "<=", 25), day_long)


def test_years_made_of_months_are_held_against_their_own_number():
    months, years = between("made_at", "due_at", "month"), lasting("made_at due_at year >= 3")
    assert conditions_alike(so_long(over(months, 12), ">=", 3), years)
    assert not conditions_alike(so_long(over(months, 12), ">=", 4), years)
    assert not conditions_alike(so_long(over(months, 12), ">", 3), years)


def test_the_year_one_is_in_is_told_years_apart():
    """It is the whole ones over and one more. Of the later of two dates, neither tells the two
    apart moved alone."""
    later = {"latest_of": [when("made_at"), when("due_at")]}
    years = between(later, {"today": True}, "year")
    tenth, eleventh = (
        so_long({"op": op, "left": years, "right": {"number": 1}}, ">=", 10) for op in "+-"
    )
    assert conditions_alike(tenth, tenth) and not conditions_alike(tenth, eleventh)


def test_years_further_apart_than_any_two_days_are_no_number():
    years = between("made_at", "due_at", "year")
    for n in (900, 5_000, 9_999):  # from a day before the first there is, or to one after the last
        assert conditions_alike(so_long(years, ">=", n), so_long(over(years, 1), ">=", n))


def test_two_days_side_by_side_are_the_days_between_them():
    days = lasting("due_on paid_on day <= 0")
    beside = side_by_side("paid_on", "<=", "due_on")
    assert conditions_alike(days, beside, DAYS) and conditions_alike(beside, days, DAYS)
    assert not conditions_alike(days, side_by_side("paid_on", "<", "due_on"), DAYS)
    # Of a time and a day, the day the time falls on; of two times, the times themselves.
    late = lasting("due_on done_at day > 0")
    assert conditions_alike(late, side_by_side("done_at", ">", "due_on"), DAYS)
    late = lasting("due_at done_at day > 0")
    assert not conditions_alike(late, side_by_side("done_at", ">", "due_at"), DAYS)
    late = lasting("due_at done_at second > 0")
    assert conditions_alike(late, side_by_side("done_at", ">", "due_at"), DAYS)
    day_late = lasting("due_on done_at day > 0")
    assert conditions_alike(day_late, side_by_side("due_on", "<", "done_at"), DAYS)
    assert not conditions_alike(day_late, lasting("due_on done_at day > 1"), DAYS)
    # Two numbers side by side are no times: a part of one is between them.
    less = {"op": "-", "left": when("fee"), "right": when("cost")}
    assert conditions_alike(side_by_side("fee", "<", "cost"), so_long(less, "<", 0))
    # What a time is held against is a time wherever it is read, and what that is.
    done = lasting("due_at done_at second > 0")
    for op in ("<", "<="):
        held = [side_by_side("a_at", op, "b_at"), side_by_side("b_at", "<=", "due_at"), done]
        least = [side_by_side("a_at", "<=", "b_at"), *held[1:]]
        read = [ConditionTree(all_of=x) for x in (held, least)]
        assert conditions_alike(*read) is (op == "<=")
    chain = {"all_of": [
        side_by_side("a_at", "<=", "b_at"), side_by_side("b_at", "<=", "due_at"),
        lasting("due_at done_at second > 0"),
    ]}  # fmt: skip
    turned = {"all_of": [*chain["all_of"][:2], lasting("a_at b_at second >= 0")]}
    one, other = (ConditionTree.model_validate(x) for x in (chain, turned))
    assert conditions_alike(one, one) and not conditions_alike(one, other)


def test_a_day_a_condition_names_is_held_against_the_day_of_a_time():
    asked = lasting("made_at done_at minute <= 10")
    both = lambda op, value: ConditionTree(  # noqa: E731
        all_of=[asked, Condition.model_validate(rows("made_at", op, value))]
    )
    since = both(">=", "2026-04-01")
    assert conditions_alike(since, both(">", "2026-03-31"))
    assert not conditions_alike(since, both(">", "2026-04-01"))
    assert not conditions_alike(since, both(">=", "2026-04-02"))
    april = both("between", ["2026-04-01", "2026-04-30"])
    assert not conditions_alike(since, april)
    assert not conditions_alike(april, both("between", ["2026-04-01", "2026-04-29"]))
    # Written another way it is another's to compute: the same as one written the same.
    written = ((">=", "2026-04-01 09:00:00"), ("like", "2026-04%"), ("like", "2026-04-01"),
               ("=", "soon"))  # fmt: skip
    for op, value in written:
        assert conditions_alike(both(op, value), both(op, value))
        assert not conditions_alike(both(op, value), since)


def test_a_time_held_against_a_number_of_the_row():
    def late(op: str, unit: str = "day") -> ConditionTree:
        agreed = {"column": {"table": "t.a", "column": "agreed"}}
        e = between("made_at", "done_at", unit)
        return ConditionTree.model_validate(
            {"compared": {"expression": e, "op": op, "other": agreed}}
        )

    assert conditions_alike(late(">"), late(">"))
    assert not conditions_alike(late(">"), late(">="))
    assert not conditions_alike(late(">"), late(">", "hour"))
    assert not conditions_alike(late(">", "hour"), late(">=", "hour"))


def test_two_times_between_held_against_each_other():
    def quicker(op: str) -> ConditionTree:
        made, asked = (between(x, "done_at", "minute") for x in ("made_at", "asked_at"))
        return ConditionTree.model_validate(
            {"compared": {"expression": made, "op": op, "other": asked}}
        )

    assert conditions_alike(quicker("<"), quicker("<"))
    assert not conditions_alike(quicker("<"), quicker("<="))
    # The quicker of two that end together began the later.
    assert not conditions_alike(quicker("<"), quicker(">"))


def test_a_number_of_the_row_and_a_figure_of_many_of_the_time_between():
    def e(*x, **of) -> Expression:
        return Expression.model_validate(between(*x, **of))

    hours = e("made_at", "done_at", "hour")
    assert figures_alike(hours, hours) and not figures_alike(hours, e("made_at", "due_at", "hour"))
    assert not figures_alike(hours, e("done_at", "made_at", "hour"))
    # Sixty minutes are an hour, but where the part of one is dropped of the one and not of
    # the other.
    minutes = Expression.model_validate(over(between("made_at", "done_at", "minute"), 60))
    assert figures_alike(hours, minutes)
    whole_hours = e("made_at", "done_at", "hour", whole=True)
    assert figures_alike(whole_hours, whole_hours)
    assert not figures_alike(whole_hours, hours) and not figures_alike(whole_hours, minutes)

    def mean(**of) -> list[Measure]:
        return [Measure.model_validate({"table": "t.a", "aggregation": "avg", "label": "x", **of})]

    ends = {
        "start": {"table": "t.a", "column": "made_at"},
        "end": {"table": "t.a", "column": "done_at"},
    }
    for unit in ("day", "hour", "minute"):
        lasted = mean(between=ends | {"unit": unit})
        assert measures_alike(lasted, mean(expression=e("made_at", "done_at", unit, whole=True)))
        assert not measures_alike(lasted, mean(expression=e("due_at", "done_at", unit, whole=True)))
        by_part = mean(expression=e("made_at", "done_at", unit))
        assert measures_alike(lasted, by_part) is (unit == "day")
    by_day, by_hour = (mean(between=ends | {"unit": unit}) for unit in ("day", "hour"))
    assert not measures_alike(by_day, by_hour)


@pytest.mark.parametrize("days", [frozenset(), DAYS])
@pytest.mark.parametrize("start", ["made_at", {"today": True}, {"day": "2026-01-31"}])
def test_a_number_of_months_is_none_of_years_nor_of_the_other_way_round(start, days):
    """Of two times a day or two apart neither a month nor a year is over: both were 0 on every
    row, and one figure."""
    months, years = (between(start, "due_on", unit) for unit in ("month", "year"))
    read = [
        months,
        years,
        between("due_on", start, "month"),
        between("due_on", start, "year"),
        over(months, 12),
        {"op": "*", "left": years, "right": {"number": 12}},
    ]
    for a, b in itertools.product(read, repeat=2):
        one, other = (Expression.model_validate(x) for x in (a, b))
        assert figures_alike(one, other, days) is (a is b), (a, b)
        for how in ("sum", "avg", "min", "max"):
            of_many = [
                [Measure(table="t.a", aggregation=how, label="x", expression=x)]
                for x in (one, other)
            ]
            assert measures_alike(*of_many, days) is (a is b), (how, a, b)
    # A twelfth of the months is no other unit of the years: the months left over are in it.
    each = [Expression.model_validate(x) for x in (read[1], read[4])]
    of_many = [[Measure(table="t.a", aggregation="avg", label="x", expression=x)] for x in each]
    assert times_of(*each, days) is None and measures_apart(*of_many, days)


@pytest.mark.parametrize("unit", ["minute", "hour", "day"])
def test_each_class_of_a_time_is_told_by_its_own_limit(unit):
    limits = (10, 30, 60, 120, 240)
    time = between("made_at", "done_at", unit)

    def bands(edges: tuple[int, ...], turned: int | None = None) -> Labels:
        each = [(f"up to {n}", "<" if i == turned else "<=", n) for i, n in enumerate(edges)]
        named = [
            (name, so_long(time, op, n).model_dump(exclude_defaults=True)) for name, op, n in each
        ]
        return classes(*named, rest="longer")

    told = bands(limits)
    assert classes_alike(told, told)
    for i, n in enumerate(limits):
        assert not classes_alike(told, bands(limits, turned=i))
        moved = (*limits[:i], n + 1, *limits[i + 1 :])
        named = bands(moved).model_dump()
        named["branches"][i]["label"] = f"up to {n}"
        assert not classes_alike(told, Labels.model_validate(named))


# ---- numbers brought to a unit ---------------------------------------------------------


def fee(**to) -> dict:
    return {"rounded": {"of": when("fee"), **to}}


@pytest.mark.parametrize(
    ("other", "alike"),
    [
        ({"way": "down"}, True),
        ({"way": "down", "unit": 1}, True),
        ({"way": "up"}, False),
        ({"way": "nearest"}, False),
        ({"way": "down", "unit": 10}, False),
        ({"way": "down", "unit": 0.1}, False),
    ],
)
def test_a_number_brought_to_a_unit_is_the_one_brought_so(other, alike):
    down, of = (Expression.model_validate(fee(**to)) for to in ({"way": "down"}, other))
    assert figures_alike(down, of) is alike and figures_alike(of, down) is alike
    assert not figures_alike(of, Expression.model_validate(when("fee")))
    # Added up over rows, as on each; and brought to it after they are added up is another.
    sums = [
        [Measure.model_validate({"table": "t.a", "aggregation": "sum", "label": "x", **what})]
        for what in ({"expression": down}, {"expression": of}, {"column": "fee"})
    ]
    assert measures_alike(sums[0], sums[1]) is alike and not measures_alike(sums[0], sums[2])


def test_so_many_begun_are_those_past_the_one_before():
    """Two thirties begun is past thirty, and not at it: of one of thirty on the dot, one."""
    begun = so_long(fee(way="up", unit=30), ">=", 60)
    assert conditions_alike(begun, so_long(when("fee"), ">", 30))
    assert conditions_alike(begun, so_long(fee(way="up", unit=30), ">", 30))
    for op, value in ((">=", 30), (">", 31), (">=", 60)):
        assert not conditions_alike(begun, so_long(when("fee"), op, value))
    assert not conditions_alike(begun, so_long(fee(way="nearest", unit=30), ">=", 60))
    # Gone by, it is sixty itself.
    assert conditions_alike(
        so_long(fee(way="down", unit=30), ">=", 60), so_long(when("fee"), ">=", 60)
    )


def test_a_time_begun_is_counted_whole():
    """Each hour begun of a stay: an hour and a second is two."""
    hours = between("made_at", "done_at", "hour")
    up, down = ({"rounded": {"of": hours, "way": way}} for way in ("up", "down"))
    assert conditions_alike(so_long(up, "<=", 1), so_long(hours, "<=", 1))
    assert not conditions_alike(so_long(down, "<=", 1), so_long(hours, "<=", 1))
    assert conditions_alike(so_long(down, "<=", 1), so_long(hours, "<", 2))
    # Cut, it is DATE_DIFF's whole ones.
    whole = Expression.model_validate(between("made_at", "done_at", "hour", whole=True))
    assert figures_alike(Expression.model_validate(down), whole)
    assert not figures_alike(Expression.model_validate(up), whole)


A, B = ({"column": {"table": "t.a", "column": name}} for name in ("a", "b"))


def made(op: str, left: dict, right: dict | float) -> dict:
    right = right if isinstance(right, dict) else {"number": right}
    return {"op": op, "left": left, "right": right}


def through(name: str, of: dict, by: float | None = None) -> dict:
    exponent = {} if by is None else {"by": {"number": by}}
    return {"applied": {"name": name, "of": of, **exponent}}


def held_to(number: dict, op: str, limit: float | dict) -> ConditionTree:
    against = {"other": limit} if isinstance(limit, dict) else {"value": limit}
    return ConditionTree.model_validate({"compared": {"expression": number, "op": op, **against}})


SHARE = made("/", A, 100)
SCORE = made("+", made("*", A, 0.6), made("*", B, 0.4))
RATE = made("/", A, B)
TO_CENTS = {"rounded": {"of": RATE, "way": "nearest", "unit": 0.01}}
APART = {
    "case": {
        "branches": [{"when": {"compared": {"expression": A, "op": ">=", "other": B}}}],
        "otherwise": made("-", B, A),
    }
}
APART["case"]["branches"][0]["then"] = made("-", A, B)


@pytest.mark.parametrize(
    ("number", "near"),
    [
        (SHARE, (0.8, 0.85)),
        (SHARE, (0.8, 0.8001)),
        (SHARE, (5_000_000, 5_000_100)),
        (SHARE, (-0.8, -0.85)),
        (SCORE, (50, 51)),
        (RATE, (0.5, 0.50001)),
        (made("*", A, A), (2, 2.1)),
        (made("-", A, B), (10, 10.5)),
        ({"sqrt": A}, (3, 3.1)),
        (through("ln", A), (1, 1.01)),
        (through("log10", made("+", A, 1)), (0.5, 0.51)),
        (through("exp", made("/", A, 100)), (1.5, 1.51)),
        (through("power", A, 0.3), (2, 2.01)),
        (TO_CENTS, (0.8, 0.85)),
        (APART, (7, 8)),
    ],
)
def test_two_limits_on_a_computed_number_are_two_however_near(number, near):
    """x / 100 over 0.8 was x / 100 over 0.85: no row made held a number between them, so a
    question's own limit was taken for a definition's (2026-12-26)."""
    low, high = near
    for op in (">", ">=", "<", "<="):
        assert conditions_alike(held_to(number, op, low), held_to(number, op, low))
        assert not conditions_alike(held_to(number, op, low), held_to(number, op, high))
    # Between the two, neither is at a limit.
    assert not conditions_alike(held_to(number, ">", low), held_to(number, ">=", high))
    assert not conditions_alike(held_to(number, "<=", low), held_to(number, "<", high))
    # Nor is one that keeps what is just at it the one that does not.
    assert not conditions_alike(held_to(number, ">", low), held_to(number, ">=", low))
    assert not conditions_alike(held_to(number, "<", low), held_to(number, "<=", low))


def test_a_function_of_a_number_is_the_one_that_gives_the_same_of_every_row():
    def alike(one: dict, other: dict) -> bool:
        return figures_alike(*(Expression.model_validate(e) for e in (one, other)))

    log = through("ln", A)
    same = [
        (through("power", A, 2), made("*", A, A)),
        (through("power", A, 0.5), {"sqrt": A}),
        (through("power", A, -1), made("/", {"number": 1}, A)),
        (through("power", A, 5), made("*", through("power", A, 2), through("power", A, 3))),
        (through("log10", A), made("/", log, through("ln", {"number": 10}))),
        (made("-", log, through("ln", B)), made("-", through("ln", B), log)),
    ]
    assert [alike(one, other) for one, other in same] == [True] * 5 + [False]
    each = [log, through("log10", A), through("log2", A), through("exp", A), through("abs", A), A]
    for i, one in enumerate(each):
        assert [alike(one, other) for other in each] == [i == j for j in range(len(each))], one
    # The size of a number is the number chosen by its sign.
    below = {"when": {"compared": {"expression": A, "op": "<", "value": 0}}}
    unsigned = {"case": {"branches": [below | {"then": made("-", {"number": 0}, A)}]}}
    unsigned["case"]["otherwise"] = A
    assert alike(through("abs", A), unsigned)


def test_one_limit_on_a_number_computed_in_another_order_or_unit_is_one():
    """What a number comes to at its limit differs in the last digit by how it is computed."""
    turned = made("+", made("*", B, 0.4), made("*", A, 0.6))
    tenths = made("/", made("+", made("*", A, 6), made("*", B, 4)), 10)
    for op in (">", ">=", "<", "<="):
        for limit in (0.7, 50, 1234.5):
            assert conditions_alike(held_to(SCORE, op, limit), held_to(turned, op, limit))
            assert conditions_alike(held_to(SCORE, op, limit), held_to(tenths, op, limit))
        in_percent = Condition.model_validate({**rows("a", op, "80"), "table": "t.a"})
        assert conditions_alike(held_to(SHARE, op, 0.8), held_to(A, op, 80))
        assert conditions_alike(held_to(SHARE, op, 0.8), in_percent)
    # Of numbers that all but cancel out, what is left is a hair from the limit, on one side of
    # it or the other by the unit it is told in.
    left = made("+", A, made("*", A, made("+", {"number": 1.5}, B)))
    for op in (">", ">=", "<", "<="):
        assert conditions_alike(held_to(left, op, 0.3), held_to(made("*", left, 100), op, 30))
    # A number held against another of the row is so on either side.
    assert conditions_alike(held_to(A, ">", made("*", B, 2)), held_to(made("/", A, 2), ">", B))
    assert not conditions_alike(
        held_to(A, ">", made("*", B, 2)), held_to(A, ">", made("*", B, 2.01))
    )
    assert not conditions_alike(held_to(A, ">", made("*", B, 2)), held_to(A, ">=", made("*", B, 2)))


C = {"column": {"table": "t.a", "column": "c"}}


@pytest.mark.parametrize(
    ("number", "other", "op", "limit"),
    [
        # What is left of numbers that all but cancel out, a hair from the limit.
        (
            made(
                "-", made("+", made("*", A, A), 0.3), made("*", made("*", A, B), made("*", C, 0.1))
            ),
            made(
                "-", made("+", made("*", A, A), 0.3), made("*", C, made("*", made("*", A, B), 0.1))
            ),
            "<=",
            85.5,
        ),
        # Where the divisor passes 0, from far under the limit to far over it.
        (
            made("/", A, made("+", made("/", C, 10), made("+", A, C))),
            made("/", A, made("+", C, made("+", A, made("/", C, 10)))),
            ">=",
            1.2,
        ),
        (
            made("*", made("*", made("/", A, B), made("+", A, B)), made("+", C, made("+", A, B))),
            made("*", made("+", B, made("+", A, C)), made("*", made("/", A, B), made("+", B, A))),
            ">=",
            85.5,
        ),
    ],
    ids=["cancelled", "a divisor of 0", "two numbers of 0"],
)
def test_a_row_near_a_limit_by_how_it_is_computed_tells_nothing(number, other, op, limit):
    assert conditions_alike(held_to(number, op, limit), held_to(other, op, limit))
    assert not conditions_alike(held_to(number, op, limit), held_to(other, op, limit * 1.05))


def test_a_limit_is_the_same_on_a_number_and_on_what_is_computed_of_it():
    """Beside others that lean on it: a step over a limit and one back came to 3.999999999994,
    under a limit of 4 and none under 0.04 of its hundredth."""

    def of(low: dict | ConditionTree, high: dict | ConditionTree) -> ConditionTree:
        others = [
            held_to(B, "<=", 6),
            held_to(made("-", B, A), "<=", 3),
            held_to(made("+", A, B), "<", 3),
            held_to(made("-", C, A), ">", 3),
        ]
        return both_ways("all_of", low, high, *others)

    whole = of(rows("a", ">=", "4"), rows("a", "<", "6"))
    hundredth = of(held_to(SHARE, ">=", 0.04), held_to(SHARE, "<", 0.06))
    for n in range(24):
        assert conditions_alike(in_other_names(n, whole), in_other_names(n, hundredth))
    assert told_apart(whole, of(held_to(SHARE, ">", 0.04), held_to(SHARE, "<", 0.06)))


def test_a_class_or_a_figure_by_a_computed_limit_is_told_by_it():
    def named(limit: float) -> Labels:
        over = held_to(SCORE, ">", limit).model_dump(mode="json", exclude_defaults=True)
        return classes(("high", over), rest="low")

    assert classes_alike(named(0.8), named(0.8))
    assert not classes_alike(named(0.8), named(0.85))

    def counted(limit: float) -> list[Measure]:
        over = held_to(SHARE, ">", limit)
        return [Measure(label="n", table="t.a", aggregation="count", filters=[over])]

    assert measures_alike(counted(0.8), counted(0.8))
    assert not measures_alike(counted(0.8), counted(0.85))


def test_a_number_nothing_brings_to_its_limit_is_left_as_its_rows_tell_it():
    """A square is never under 0, and a number of a column's values is one of those."""
    square = made("*", A, A)
    assert conditions_alike(held_to(square, "<", -1), held_to(square, "<", -2))
    values = {
        "mapped": {"table": "t.a", "column": "kind", "numbers": [{"value": "x", "number": 1}]}
    }
    assert conditions_alike(held_to(values, ">", 0.5), held_to(values, ">", 0.6))
    assert not conditions_alike(held_to(values, ">", 0.5), held_to(values, ">", 1.5))


# ---- a value held against by its order -----------------------------------------------

DAY, NEXT = "2026-04-01", "2026-04-02"


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        # From a day on is neither that day alone, nor to the end of its month.
        ((">=", DAY), ("=", DAY), False),
        ((">=", DAY), ("between", [DAY, "2026-04-30"]), False),
        (("<=", DAY), ("=", DAY), False),
        (("<", DAY), ("!=", DAY), False),
        ((">", DAY), ("!=", DAY), False),
        (("between", [DAY, "2026-04-30"]), ("in", [DAY, "2026-04-30"]), False),
        # After it is from the next on.
        ((">", DAY), (">=", NEXT), True),
        (("<=", DAY), ("<", NEXT), True),
        (("between", [DAY, NEXT]), ("in", [DAY, NEXT]), True),
        ((">=", "2026-04"), ("=", "2026-04"), False),
        ((">=", "B"), ("=", "B"), False),
        (("between", ["B", "D"]), ("in", ["B", "D"]), False),
        ((">", "B"), ("!=", "B"), False),
    ],
)
def test_a_value_held_against_by_its_order_is_told_from_that_value(one, other, alike):
    """A day, a month or a grade a column was held against by its order was told by that value
    alone, so from a day on was that day (2026-12-27)."""
    a, b = (kept(*x) for x in (one, other))
    assert conditions_alike(a, b) is alike and conditions_alike(b, a) is alike
    assert measures_alike(kept_rows([a]), kept_rows([b])) is alike
    # Of a column of days, or of times, it is the same.
    if one[1] != "B" and one[1][0] != "B" and one[1] != "2026-04":
        assert conditions_alike(a, b, {("t.a", "kind")}) is alike
        timed = lasting("kind today day > -1000000")
        assert (
            conditions_alike(both_ways("all_of", a, timed), both_ways("all_of", b, timed)) is alike
        )


def test_a_column_held_against_a_day_and_another_column_are_of_days():
    after = rows("made_at", ">=", DAY)
    before, at = (side_by_side("made_at", op, "due_at") for op in ("<", "<="))
    a, b = (both_ways("all_of", after, x) for x in (before, at))
    assert conditions_alike(a, a) and not conditions_alike(a, b)


# ---- one condition among many --------------------------------------------------------

# Each keeps a good part of the rows made here, and all together hardly any.
BESIDE = [
    rows("c1", "=", "x"),
    rows("c2", "in", ["x", "y"]),
    rows("c3", ">=", "30"),
    rows("c4", "=", "y"),
    rows("c5", "<", "10"),
    rows("c6", "not in", ["x", "y"]),
    rows("c7", "=", "z"),
]
FLAG = {"case": {"branches": [{"when": {}, "then": {"number": 1}}], "otherwise": {"number": 0}}}


def plain(x: dict | BaseModel) -> dict:
    return x.model_dump(mode="json", exclude_defaults=True) if isinstance(x, BaseModel) else x


def both_ways(kind: str, *each: dict | BaseModel) -> ConditionTree:
    return ConditionTree.model_validate({kind: [plain(x) for x in each]})


def flagged(*each: dict | BaseModel) -> ConditionTree:
    """The rows a number written for a flag is 1 of."""
    when = plain(both_ways("all_of", *each))
    flag = {"case": {**FLAG["case"], "branches": [{"when": when, "then": {"number": 1}}]}}
    return held_to(flag, "=", 1)


def kept_rows(filters: list[dict | BaseModel], **what) -> list[Measure]:
    of = {"table": "t.a", "aggregation": "count", "label": "n"} | what
    return [Measure.model_validate(of | {"filters": [plain(f) for f in filters]})]


def in_other_names(n: int, x: Any) -> Any:
    """`x` with each column named otherwise: they are gone over in another order, and hold other
    values by chance."""
    if isinstance(x, BaseModel):
        return type(x).model_validate(in_other_names(n, plain(x)))
    if isinstance(x, dict):
        return {
            key: _name(n, v) if key == "column" and isinstance(v, str) else in_other_names(n, v)
            for key, v in x.items()
        }
    return [in_other_names(n, v) for v in x] if isinstance(x, list) else x


def _name(n: int, column: str) -> str:
    return f"{hashlib.sha256(f'{n}|{column}'.encode()).hexdigest()[:3]}_{column}" if n else column


def told_apart(a: ConditionTree, b: ConditionTree, names: Iterable[int] = range(8)) -> bool:
    """Whatever their columns are called."""
    return not any(
        conditions_alike(
            in_other_names(n, a), in_other_names(n, b), {(t, _name(n, c)) for t, c in DAYS}
        )
        for n in names
    )


TWO_OF_ONE = {
    # A limit, and what is just at it.
    "at": (rows("size", ">=", "5"), rows("size", ">", "5")),
    "another limit": (rows("size", ">=", "5"), rows("size", ">=", "6")),
    # As many of the rows made are of the one value as of the other.
    "another value": (rows("kind", "=", "a"), rows("kind", "=", "b")),
    "one value more": (rows("kind", "in", ["a", "b"]), rows("kind", "in", ["a", "b", "c"])),
    "one left out more": (rows("kind", "!=", "a"), rows("kind", "not in", ["a", "b"])),
    "a pattern": (rows("kind", "like", "A%"), rows("kind", "like", "%A%")),
    "no value": (rows("paid", "is null", ""), rows("paid", "is not null", "")),
    "dropped": (rows("kind", "=", "a"), None),
    "a day": (rows("made_at", ">=", "2026-04-01"), rows("made_at", ">", "2026-04-01")),
    "a day later": (rows("made_at", ">=", "2026-04-01"), rows("made_at", ">=", "2026-04-02")),
    "that day or before": (rows("made_at", "=", "2026-04-01"), rows("made_at", "<=", "2026-04-01")),
    "that day or after": (rows("made_at", "=", "2026-04-01"), rows("made_at", ">=", "2026-04-01")),
    "computed": (held_to(SHARE, ">", 0.8), held_to(SHARE, ">=", 0.8)),
    "a computed limit": (held_to(SHARE, ">", 0.8), held_to(SHARE, ">", 0.85)),
    "two numbers": (held_to(A, ">", B), held_to(A, ">=", B)),
    "so long": (lasting("made_at due_at hour <= 24"), lasting("made_at due_at hour < 24")),
    "whole hours": (
        lasting("made_at due_at hour <= 24"),
        lasting("made_at due_at whole hour <= 24"),
    ),
    "so many days": (
        lasting("due_on paid_on day <= 400"),
        lasting("due_on paid_on day < 400"),
    ),
    "just so long": (lasting("made_at due_at day = 3"), lasting("made_at due_at day <= 3")),
    "hours to a day": (lasting("made_at due_on hour <= 24"), lasting("made_at due_on hour <= 48")),
    "since today": (lasting("made_at today day >= 0"), lasting("made_at today day > 0")),
    "side by side": (side_by_side("fee", "<", "cost"), side_by_side("fee", "<=", "cost")),
    "two times": (side_by_side("due_at", "<", "done_at"), side_by_side("due_at", "<=", "done_at")),
    "two days": (side_by_side("due_on", "<", "paid_on"), side_by_side("due_on", "<=", "paid_on")),
    "a day and a time": (
        side_by_side("due_on", "<", "done_at"),
        side_by_side("due_on", "<=", "done_at"),
    ),
    # One that two columns decide, and none.
    "a number dropped": (held_to(SCORE, ">", 80), None),
    "side by side dropped": (side_by_side("fee", "<", "cost"), None),
    "so long dropped": (lasting("made_at due_at hour <= 24"), None),
    # A part of what stands within one of them.
    "either": (
        both_ways("any_of", LOW[1], rows("kind", "=", "a")),
        both_ways("any_of", LOW[1], rows("kind", "=", "b")),
    ),
    "neither": (
        both_ways("none_of", LOW[1], rows("kind", "=", "a"), rows("state", "=", "a")),
        both_ways("none_of", LOW[1], rows("kind", "=", "b"), rows("state", "=", "a")),
    ),
    "both of either": (
        both_ways("any_of", both_ways("all_of", LOW[1], rows("kind", "=", "a")), HIGH[1]),
        both_ways("any_of", both_ways("all_of", LOW[1], rows("kind", "=", "b")), HIGH[1]),
    ),
    "a flag": (
        flagged(rows("size", ">=", "5"), rows("kind", "=", "a")),
        flagged(rows("size", ">", "5"), rows("kind", "=", "a")),
    ),
}  # fmt: skip


@pytest.mark.parametrize(("one", "other"), TWO_OF_ONE.values(), ids=TWO_OF_ONE)
def test_one_condition_among_many_is_told(one, other):
    """No row made by chance is kept by eight conditions, so eight that differ in one of them
    were one calculation (2026-12-27)."""
    # (A time is one wherever it is read; the times of a row are about the days it is held to.)
    others = [rows(f"on{i}", ">=", f"20{20 + i}-07-01") for i in range(4)]
    for also in ([], [lasting("made_at today day > -1000000")]):
        beside = [*BESIDE, *others, *also]
        alone = [both_ways("all_of", x, *beside) for x in (one, other) if x is not None]
        assert len(alone) == 1 or told_apart(*alone)
    beside = [*BESIDE, lasting("made_at done_at minute <= 10"), *others]
    a = [*beside[:4], one, *beside[4:]]
    b = [*beside[4:], *([] if other is None else [other]), *beside[:4]]
    kept_by_a, kept_by_b = (both_ways("all_of", *x) for x in (a, b))
    again = both_ways("all_of", *a[::-1])
    assert conditions_alike(kept_by_a, again, DAYS)
    assert told_apart(kept_by_a, kept_by_b) and conditions_apart(kept_by_a, kept_by_b, DAYS)
    for what in ({}, {"aggregation": "sum", "column": "fee"}):
        assert measures_alike(kept_rows(a, **what), kept_rows(a[::-1], **what), DAYS)
        assert not measures_alike(kept_rows(a, **what), kept_rows(b, **what), DAYS)
    named = [classes(HIGH, ("so", plain(x)), rest="no") for x in (kept_by_a, again, kept_by_b)]
    assert classes_alike(named[0], named[1], DAYS)
    assert not classes_alike(named[0], named[2], DAYS)


# A limit, and what is just at it: told only on a row that holds just that.
AT, PAST = (rows("part", op, "5") for op in (">=", ">"))
# A value more, told only on a row that holds just that one: where the condition is to hold, and
# where it is not, another value of the two pairs is the first that comes to mind.
TWO, THREE = (rows("part", "in", values) for values in (["a", "b"], ["a", "b", "c"]))
PARTS = pytest.mark.parametrize(
    ("this", "that"), [(AT, PAST), (TWO, THREE)], ids=["a limit", "a value more"]
)
# Conditions on columns before that one and after it, however they are gone over.
FORE, AFT = rows("amount", ">=", "7"), rows("zone", "=", "north")
NEAR, FAR = rows("depth", "<", "40"), rows("store", "=", "main")
LATE = rows("late", "=", "y")


def one_if(when: dict | BaseModel, then: float = 1, otherwise: float = 0) -> dict:
    branches = [{"when": plain(when), "then": {"number": then}}]
    return {"case": {"branches": branches, "otherwise": {"number": otherwise}}}


def added(*each: dict) -> dict:
    first, *rest = each
    for x in rest:
        first = made("+", first, x)
    return first


WITHIN = {
    "either": lambda x: both_ways("any_of", FORE, x, AFT),
    "neither": lambda x: both_ways("none_of", FORE, x, AFT),
    "both of either": lambda x: both_ways("any_of", FORE, both_ways("all_of", NEAR, x, FAR), AFT),
    "neither of both": lambda x: both_ways("none_of", FORE, both_ways("all_of", NEAR, x, FAR), AFT),
    "neither of neither": lambda x: both_ways(
        "none_of", FORE, both_ways("none_of", NEAR, x, FAR), AFT
    ),
    "either of both": lambda x: both_ways("all_of", FORE, both_ways("any_of", NEAR, x, FAR), AFT),
    "a flag of all": lambda x: flagged(FORE, NEAR, x, FAR, AFT),
    "a flag of either": lambda x: flagged(both_ways("any_of", FORE, x, AFT)),
    "a flag of a flag": lambda x: flagged(FORE, flagged(NEAR, x, FAR), AFT),
    # So many of them: it decides where just one fewer of the others is so.
    "so many": lambda x: held_to(added(*map(one_if, (FORE, NEAR, x, FAR, AFT))), ">=", 4),
    "so many points": lambda x: held_to(
        added(
            *(one_if(*of) for of in ((FORE, 3), (NEAR, 3), (x, 1), (FAR, 5), (AFT, 2), (LATE, 1)))
        ),
        ">=",
        6,
    ),
    "points to a few of many": lambda x: held_to(
        added(one_if(x, 3), *(one_if(c, 10) for c in (FORE, NEAR, FAR, AFT, LATE))), ">=", 32
    ),
    "at most so many": lambda x: held_to(added(*map(one_if, (FORE, NEAR, x, FAR, AFT))), "<", 2),
    "so many taken off": lambda x: held_to(
        made("-", {"number": 100}, added(*(one_if(c, 5) for c in (FORE, NEAR, x, FAR, AFT)))),
        ">=",
        90,
    ),
    "more than a column": lambda x: ConditionTree.model_validate(
        {"compared": {"expression": A, "op": ">", "other": one_if(both_ways("all_of", NEAR, x), 9)}}
    ),
}


@PARTS
@pytest.mark.parametrize("within", WITHIN.values(), ids=WITHIN)
def test_a_part_of_what_stands_among_many_is_told(within, this, that):
    one, other = (within(x) for x in (this, that))
    for beside in ([], BESIDE):
        a, b = ([*beside[:4], x, *beside[4:]] for x in (one, other))
        kept_by_a, kept_by_b = (both_ways("all_of", *x) for x in (a, b))
        assert conditions_alike(kept_by_a, both_ways("all_of", *a[::-1]))
        assert told_apart(kept_by_a, kept_by_b)
        assert not measures_alike(kept_rows(a), kept_rows(b))
        named = [classes(("so", plain(x)), rest="no") for x in (kept_by_a, kept_by_b)]
        assert classes_alike(named[0], named[0]) and not classes_alike(*named)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        (side_by_side("paid_on", ">=", "due_on"), side_by_side("paid_on", "=", "due_on")),
        (side_by_side("done_at", ">=", "due_on"), side_by_side("done_at", "=", "due_on")),
        (lasting("due_on paid_on hour >= 24"), lasting("due_on paid_on hour = 24")),
    ],
    ids=["two days", "a time", "so long"],
)
def test_what_is_held_against_a_day_that_is_told_is_moved_by_days(one, other):
    """The one day is said, so the other alone tells them apart, on the day after."""
    a, b = (both_ways("all_of", rows("due_on", "=", DAY), x, *BESIDE) for x in (one, other))
    assert conditions_alike(a, a, DAYS) and told_apart(a, b)


# What few rows are by chance, each to be so for a condition beside it to decide anything.
SO = {
    "no value": [rows(name, "is null", "") for name in ("lost", "void", "zero")],
    "a day": [rows("made_at", "=", "2026-04-01"), rows("sent_at", "=", "2026-06-01")],
    "one column's number under another's": [
        side_by_side("fee", "<", "gross"),
        side_by_side("gross", "<", "price"),
        side_by_side("price", "<", "worth"),
    ],
    "a time after another": [
        side_by_side("made_at", "<", "due_at"),
        side_by_side("due_at", "<", "done_at"),
        side_by_side("done_at", "<", "sent_at"),
        lasting("sent_at today day > 0"),
    ],
    "a day after another": [
        side_by_side("due_on", "<", "paid_on"),
        side_by_side("paid_on", "<", "made_at"),
        lasting("made_at today day > 0"),
    ],
    "just so long": [
        lasting("made_at due_at whole hour = 24"),
        lasting("due_at done_at minute = 5"),
    ],
    "from a day, so long": [
        rows("closed_at", ">=", "2026-04-01"),
        lasting("closed_at made_at minute <= 10"),
        lasting("closed_at made_at minute >= 0"),
    ],
    "longer than a day": [lasting("made_at due_on hour > 36")],
    "a computed number": [held_to(SCORE, "=", 80), held_to(made("/", C, 100), "=", 0.8)],
    "so many of them": [
        held_to(added(*(one_if(rows(f"p{i}", "=", "x")) for i in range(9))), ">=", 9)
    ],
    "all of a flag": [flagged(*(rows(f"p{i}", "=", "x") for i in range(9)))],
    "none of an either": [both_ways("none_of", *(rows(f"p{i}", "!=", "x") for i in range(9)))],
}  # fmt: skip


@PARTS
@pytest.mark.parametrize("so", SO.values(), ids=SO)
def test_what_stands_beside_a_condition_may_be_of_any_kind(so, this, that):
    a, b = ([*so, x, *BESIDE[:3]] for x in (this, that))
    kept_by_a, kept_by_b = (both_ways("all_of", *x) for x in (a, b))
    assert conditions_alike(kept_by_a, both_ways("all_of", *a[::-1]), DAYS)
    assert told_apart(kept_by_a, kept_by_b)
    assert measures_alike(kept_rows(a), kept_rows(a[::-1]), DAYS)
    assert not measures_alike(kept_rows(a), kept_rows(b), DAYS)


@PARTS
def test_a_time_brought_to_another_takes_those_after_it_along(this, that):
    """Moved alone it is no longer before the next, whichever of them is gone over first."""
    a, b = (both_ways("all_of", *SO["a time after another"], x, *BESIDE[:3]) for x in (this, that))
    assert told_apart(a, b, range(8, 16))


@PARTS
@pytest.mark.parametrize("turned", [False, True], ids=["after", "before"])
def test_a_part_of_one_of_several_is_told_beside_another_of_several(this, that, turned):
    """What the one is made of decides only where the other is so with all of its parts."""
    beside = both_ways("none_of", *(rows(f"p{i}", "!=", "x") for i in range(9)))

    def every(x: dict) -> ConditionTree:
        each = [beside, both_ways("none_of", FORE, x, AFT)]
        return both_ways("all_of", *(each[::-1] if turned else each), *BESIDE[:2])

    a, b = every(this), every(that)
    assert conditions_alike(a, a) and told_apart(a, b)


def test_what_is_made_of_the_few_rows_many_conditions_keep_is_told():
    fee, cost, who = ({"column": name} for name in ("fee", "cost", "who"))
    each = [
        {"aggregation": "sum"} | fee,
        {"aggregation": "sum"} | cost,
        {"aggregation": "avg"} | fee,
        {"aggregation": "max"} | fee,
        {"aggregation": "count_distinct"} | who,
        {"aggregation": "count"},
    ]
    made = [kept_rows(BESIDE, **what) for what in each]
    assert [[measures_alike(a, b) for b in made] for a in made] == [
        [a is b for b in made] for a in made
    ]
    # The number of a row they hold on, and that of the rows they do not.
    where = plain(both_ways("all_of", *BESIDE))

    def number(then: dict, otherwise: dict | None) -> Expression:
        branches = [{"when": where, "then": then}]
        return Expression.model_validate({"case": {"branches": branches, "otherwise": otherwise}})

    told = number(A, B)
    assert figures_alike(told, told)
    for then, otherwise in ((C, B), (A, C), (A, None), (B, A)):
        assert not figures_alike(told, number(then, otherwise))


def test_a_number_added_up_of_the_few_rows_many_conditions_keep_is_told():
    """What each of them adds: the one number where one more condition holds, else the other."""

    def total(*each: dict) -> list[Measure]:
        when = plain(both_ways("all_of", *each))
        number = {"case": {"branches": [{"when": when, "then": A}], "otherwise": B}}
        return kept_rows(BESIDE, aggregation="sum", expression=number)

    # The number itself by one condition, or by as many as the rows are kept by.
    for beside in ([], [FORE, NEAR, FAR, AFT, LATE]):
        for n in range(4):
            for this, that in ((AT, PAST), (TWO, THREE)):
                a, again, b = (in_other_names(n, total(x, *beside)) for x in (this, this, that))
                assert measures_alike(a, again) and not measures_alike(a, b)


def test_what_is_not_computed_of_one_figure_is_no_matter_of_another():
    """A figure beside, of rows by a set of codes, which no row made here tells."""
    by_codes = rows("kind", "in", "") | {"code_set": "codes_1"}
    beside = kept_rows([by_codes, *BESIDE[:2]])
    one, turned = (
        kept_rows(BESIDE, aggregation="sum", expression=made("+", *x)) for x in ((A, B), (B, A))
    )
    assert measures_alike([*beside, *one], [*beside, *turned])
    assert not measures_alike([*beside, *one], [*beside, *kept_rows(BESIDE)])


def test_a_class_after_many_and_the_rest_of_them_are_told():
    each = [(f"class {i}", x) for i, x in enumerate(BESIDE)]
    # What no class before it is of: a row of many conditions, each of them not so.
    last, other = ("last", rows("size", ">=", "5")), ("last", rows("size", ">", "5"))
    told = classes(*each, last, rest="none of them")
    assert classes_alike(told, classes(*each, last, rest="none of them"))
    assert not classes_alike(told, classes(*each, other, rest="none of them"))
    assert not classes_alike(told, classes(*each, last))
    first, *rest = each
    turned = classes(rest[0], first, *rest[1:], last, rest="none of them")
    assert not classes_alike(told, turned)


def test_a_number_of_the_rows_of_one_table_is_none_of_anothers():
    """Neither reads a column, and no row of the one is a row of the other."""
    a, b = (kept_rows([], table=t) for t in ("t.a", "t.b"))
    assert measures_alike(a, a) and not measures_alike(a, b) and not measures_alike(b, a)
    # Nor where they are kept by as many conditions, each a value of its own.
    a, b = (kept_rows([x | {"table": t} for x in BESIDE], table=t) for t in ("t.a", "t.b"))
    assert measures_alike(a, a) and not measures_alike(a, b)


def test_a_share_of_those_in_force_today_is_not_a_hundredfold():
    """Of rows by chance none was in force today and all else besides, so the share and a
    hundred of it were both 0."""
    today = [lasting("made_at today day >= 0"), lasting("today due_at day >= 0")]
    all_, these = kept_rows(BESIDE), kept_rows([*BESIDE, *today])
    share = Measure.model_validate({"label": "s", "derive": {"op": "ratio", "of": 0, "other": 1}})
    over = {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}
    hundred = {"op": "*", "left": {"number": 100}, "right": over}
    as_percent = Measure.model_validate(
        {"label": "s", "derive": {"op": "formula", "of": 0, "formula": hundred}}
    )
    a, b = ([*these, *all_, x] for x in (share, as_percent))
    assert measures_alike(a, a) and not measures_alike(a, b)


def test_a_score_many_classes_are_by_is_looked_into_once():
    """Each class by a score of many parts would have the rows of every part made again."""
    parts = [rows(f"c{i}", "=", "x") for i in range(12)]
    score = {"number": 100}
    for x in parts:
        off = {
            "case": {"branches": [{"when": x, "then": {"number": 5}}], "otherwise": {"number": 0}}
        }
        score = made("-", score, off)
    by = classes(*((f"over {n}", plain(held_to(score, ">=", n))) for n in range(95, 45, -5)))
    assert classes_alike(by, by)
    assert len(_Rows([by, by], 0, frozenset(), decided=True).of("")) < 500
    # Nor is a tree of conditions both one of its own and each of its parts.
    tree = both_ways("all_of", *parts)
    assert len(_Rows([tree, tree], 0, frozenset(), decided=True).of("")) < 80


# A condition on a column, and others that hold that column against more of them.
LEANT_ON = {
    "a number": (
        (rows("gross", ">=", "5"), rows("gross", ">", "5")),
        [side_by_side("fee", "<", "gross"), side_by_side("gross", "<", "price")],
    ),
    "a time": (
        (rows("made_at", ">=", DAY), rows("made_at", ">", DAY)),
        [
            lasting("made_at due_at minute <= 10"),
            lasting("made_at due_at minute > 0"),
            lasting("due_at done_at minute <= 10"),
            lasting("due_at done_at minute > 0"),
        ],
    ),
    "a time between two": (
        (rows("due_at", ">=", DAY), rows("due_at", ">", DAY)),
        [side_by_side("made_at", "<", "due_at"), side_by_side("due_at", "<", "done_at")],
    ),
    "a day between two": (
        (rows("due_on", ">=", DAY), rows("due_on", ">", DAY)),
        [side_by_side("made_at", "<", "due_on"), side_by_side("due_on", "<", "paid_on")],
    ),
}


@pytest.mark.parametrize(("pair", "leaning"), LEANT_ON.values(), ids=LEANT_ON)
def test_a_condition_on_a_column_others_lean_on_is_told(pair, leaning):
    """What leans on it is changed with it, and it stays as it was changed."""
    a, b = (both_ways("all_of", *BESIDE[:3], x, *leaning) for x in pair)
    assert conditions_alike(a, a, DAYS) and told_apart(a, b)


def test_a_part_in_percent_is_that_part_in_another_unit():
    those, every = kept_rows(BESIDE[:1]), kept_rows([])

    def made_of(times: float | None, of: list[Measure]) -> list[Measure]:
        part = {"op": "/", "left": {"measure": 0}, "right": {"measure": 1}}
        told = {"op": "*", "left": {"number": times}, "right": part} if times else part
        derive = {"op": "formula", "of": 0, "formula": told}
        return [*of, *every, Measure.model_validate({"label": "part", "derive": derive})]

    part, percent = made_of(None, those), made_of(100, those)
    assert not measures_alike(part, percent) and not measures_apart(part, percent)
    assert measures_apart(part, made_of(100, kept_rows(BESIDE[1:2])))


# ---- how far apart many values lie ---------------------------------------------------


def figures(*sql: str) -> list[Measure]:
    return Reader(PLANT).figures([(f"m{i}", s) for i, s in enumerate(sql)])


def test_a_variance_is_told_from_the_other_and_from_its_root():
    names = ("VAR_POP", "VAR_SAMP", "STDDEV_POP", "STDDEV_SAMP")
    written = [figures(f"{name}(checks.heat)") for name in names]
    assert [[measures_alike(a, b) for b in written] for a in written] == [
        [a == b for b in range(4)] for a in range(4)
    ]
    # Of the same values, however it is written.
    by_hand = "(AVG(checks.heat * checks.heat) - AVG(checks.heat) * AVG(checks.heat))"
    assert measures_alike(written[0], figures(by_hand))
    less_one = f"{by_hand} * COUNT(checks.heat) / (COUNT(checks.heat) - 1)"
    assert measures_alike(written[1], figures(less_one))
    assert not measures_alike(written[0], figures("VAR_POP(checks.noise)"))


HEAT_SQUARED = "checks.heat * checks.heat"
OK = "FILTER (WHERE checks.state = 'ok')"
SUM_OF_OK, NUMBER_OK = (
    "SUM(CASE WHEN checks.state = 'ok' THEN {} ELSE 0 END)",
    f"COUNT(checks.*) {OK}",
)
MEAN_OF_OK = f"({SUM_OF_OK.format('checks.heat')} / {NUMBER_OK})"
# The rows kept by the very number: near values of it are none of these.
SUM_OF_COOL = "SUM(CASE WHEN checks.heat * checks.turns < 100 THEN {} ELSE 0 END)"
NUMBER_COOL = SUM_OF_COOL.format("1")
MEAN_OF_COOL = f"({SUM_OF_COOL.format('checks.heat')} / {NUMBER_COOL})"
MINUTES = "DATE_DIFF('minute', checks.made_at, checks.left_at)"


@pytest.mark.parametrize(
    "sql",
    [
        [f"AVG({HEAT_SQUARED}) - AVG(checks.heat) * AVG(checks.heat)"],
        [
            f"SUM({HEAT_SQUARED}) / COUNT(checks.*) - (SUM(checks.heat) / COUNT(checks.*))"
            " * (SUM(checks.heat) / COUNT(checks.*))"
        ],
        [
            f"(SUM({HEAT_SQUARED}) - SUM(checks.heat) * SUM(checks.heat) / COUNT(checks.heat))"
            " / (COUNT(checks.heat) - 1)"
        ],
        # A step before the last, and one of several added up.
        [f"AVG({HEAT_SQUARED})", "AVG(checks.heat)", '"m0" - "m1" * "m1"'],
        [
            f"AVG({HEAT_SQUARED}) - AVG(checks.heat) * AVG(checks.heat)",
            "AVG(checks.noise)",
            '"m0" + "m1"',
        ],
        # Of some rows, however they are kept.
        [f"AVG({HEAT_SQUARED}) {OK} - AVG(checks.heat) {OK} * AVG(checks.heat) {OK}"],
        [f"{SUM_OF_OK.format(HEAT_SQUARED)} / {NUMBER_OK} - {MEAN_OF_OK} * {MEAN_OF_OK}"],
        [f"{SUM_OF_COOL.format(HEAT_SQUARED)} / {NUMBER_COOL} - {MEAN_OF_COOL} * {MEAN_OF_COOL}"],
        # Of a number computed on each row.
        [
            "AVG((checks.heat - checks.noise) * (checks.heat - checks.noise))"
            " - AVG(checks.heat - checks.noise) * AVG(checks.heat - checks.noise)"
        ],
        [f"AVG({MINUTES} * {MINUTES}) - AVG({MINUTES}) * AVG({MINUTES})"],
        # As a part of the average, and under a slope.
        [f"AVG({HEAT_SQUARED}) / (AVG(checks.heat) * AVG(checks.heat)) - 1"],
        [
            f"(AVG(checks.heat * checks.noise) - AVG(checks.heat) * AVG(checks.noise))"
            f" / (AVG({HEAT_SQUARED}) - AVG(checks.heat) * AVG(checks.heat))"
        ],
    ],
)
def test_a_spread_made_of_sums_is_what_their_rounding_leaves(sql):
    assert digits_lost(figures(*sql))


@pytest.mark.parametrize(
    "sql",
    [
        ["VAR_POP(checks.heat)"],
        ["STDDEV_POP(checks.heat) / AVG(checks.heat)"],
        ["VAR_POP(checks.heat) + VAR_POP(checks.noise)"],
        # How two numbers go together, and one with a function of its own for its spread.
        ["AVG(checks.heat * checks.noise) - AVG(checks.heat) * AVG(checks.noise)"],
        [
            "(AVG(checks.heat * checks.noise) - AVG(checks.heat) * AVG(checks.noise))"
            " / VAR_POP(checks.heat)"
        ],
        # One total, average or extreme less another.
        ["SUM(checks.heat) - SUM(checks.noise)"],
        [f"AVG(checks.heat) {OK} - AVG(checks.heat)"],
        ["SUM(checks.heat * checks.turns) / SUM(checks.turns) - AVG(checks.heat)"],
        ["(MAX(checks.heat) - MIN(checks.heat)) / AVG(checks.heat)"],
        ["MEDIAN(checks.heat) - AVG(checks.heat)"],
        # A growth, a share, what is left of one.
        [f"SUM(checks.heat) {OK} / SUM(checks.heat) FILTER (WHERE checks.state = 'Worn') - 1"],
        ["1 - SUM(checks.heat) / SUM(checks.noise)"],
        [f"1 - SUM({HEAT_SQUARED}) / (SUM(checks.heat) * SUM(checks.heat))"],
        # The same total less itself is 0, however it is told.
        ["SUM(checks.heat) - SUM(checks.heat)"],
        ["COUNT(checks.*) - COUNT(checks.heat)"],
        # Of no row there can be.
        [
            "AVG(checks.heat) FILTER (WHERE checks.turns = 3 AND checks.turns = 4)"
            " - AVG(checks.heat)"
        ],
        # Squares alone, and squares less a number.
        [f"AVG({HEAT_SQUARED})"],
        [f"AVG({HEAT_SQUARED}) - 1000000000000"],
    ],
)
def test_a_figure_of_totals_that_differ_keeps_its_digits(sql):
    assert not digits_lost(figures(*sql))


# Rows that some of the sets a figure is told on have none of.
FEW = "checks.state = 'ok' AND checks.turns = 3"
FEWER = f"{FEW} AND checks.noise = 7"


@pytest.mark.parametrize("kept", ["", f"FILTER (WHERE {FEW})", f"FILTER (WHERE {FEWER})"])
def test_a_figure_lost_beside_the_last_is_lost(kept):
    """Each thing may have several numbers, the last of them made of none before it."""
    average = f"AVG(checks.heat) {kept}"
    lost = figures(f"AVG({HEAT_SQUARED}) {kept} - {average} * {average}")
    share = figures("SUM(checks.noise) / SUM(checks.turns)")
    after = [m.model_copy() for m in share]
    after[-1].derive = share[-1].derive.moved(lambda at: at + len(lost))
    assert not digits_lost(share)
    assert digits_lost([*lost, *after])


@pytest.mark.parametrize("few", [FEW, FEWER])
def test_a_figure_lost_where_a_condition_keeps_every_row_keeps_its_digits(few):
    """The average without the few less that of all is nothing where there are none of them."""
    but_few = f"AVG(checks.heat) FILTER (WHERE NOT ({few}))"
    assert not digits_lost(figures(f"{but_few} - SUM(checks.heat) / COUNT(checks.heat)"))


def test_a_number_of_a_row_in_another_unit_is_one_power_of_ten_of_it():
    size, weight = ({"column": {"table": "t.a", "column": c}} for c in ("size", "weight"))

    def number(op: str, left: dict, right: dict | float) -> dict:
        right = right if isinstance(right, dict) else {"number": right}
        return {"op": op, "left": left, "right": right}

    share = number("/", size, weight)
    for other, times in (
        (number("*", share, 100), 100),
        (number("/", number("*", size, 100), weight), 100),
        (number("/", share, 1000), Decimal("0.001")),
        (share, None),  # the same number
        (number("*", share, 30), None),  # another number of it
        (number("*", share, -100), None),
        (number("/", weight, size), None),
        (number("+", share, 100), None),
        (number("*", size, 100), None),
    ):
        a, b = Expression.model_validate(other), Expression.model_validate(share)
        assert times_of(a, b) == times, other
        assert times_of(b, a) == (None if times is None else 1 / Decimal(times)), other


def test_a_number_a_hundred_times_another_on_some_rows_only_is_in_no_unit_of_it():
    size, weight = ({"column": {"table": "t.a", "column": c}} for c in ("size", "weight"))
    share = {"op": "/", "left": size, "right": weight}
    big = {"compared": {"expression": size, "op": ">", "other": weight}}
    for each in ((100, 50), (50, 100)):
        of_big, of_rest = ({"op": "*", "left": share, "right": {"number": n}} for n in each)
        case = {"branches": [{"when": big, "then": of_big}], "otherwise": of_rest}
        a, b = Expression.model_validate({"case": case}), Expression.model_validate(share)
        assert times_of(a, b) is None and times_of(b, a) is None
