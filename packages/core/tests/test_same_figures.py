"""Two readings of a document's words compared by what they compute (core.query.
same_figures): a pattern by the texts it keeps, the classes of a row by the rows of each, a time
by how long it is from another. And whether what one computes keeps its digits."""

from decimal import Decimal

import pytest
from test_written_sql import PLANT

from core.query.same_figures import (
    classes_alike,
    conditions_alike,
    digits_lost,
    figures_alike,
    measures_alike,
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
