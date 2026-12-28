"""A calendar lays no bucket the question's conditions on its own date leave no day of
(definition table spine.kept_days): "the three days before and after the 24th" reads the
21st to the 27th with the day `!= 24th`, and the 24th would be a row of 0, a figure no row was
ever counted for. Run on rows in DuckDB, as Athena would read the SQL."""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.query.plan import answer_rows, compile_plan
from core.query.plan.periods import (
    EVERY_DAY,
    apart_days,
    buckets_off,
    days_kept,
    join_days,
    meet_days,
)
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec

TODAY = date(2026, 9, 27)


def _visits(type_: str = "string", day: str = "2026-07-29") -> object:
    return table(
        "dw.visits",
        [
            column("base_dt", type_, "time", partition_key=True),
            column("region", "string", "code"),
            column("guid", "string", "identifier"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": day},
        earliest_partition={"base_dt": "2026-07-01" if "-" in day else "20260701"},
    )


def _written(d: int, form: str) -> object:
    day = date(2026, 7, d)
    return {"iso": day.isoformat(), "compact": day.strftime("%Y%m%d"), "date": day}[form]


def _rows(form: str = "iso") -> dict[str, list[tuple]]:
    # Two visitors a day from the 20th to the 28th, of two regions; one of no region.
    return {
        "dw.visits": [
            (_written(d, form), region, f"{d}-{region}")
            for d in range(20, 29)
            for region in ("north", "south")
        ]
        + [(_written(22, form), None, "22-none")]
    }


def _asked(
    *conditions: Condition,
    grain: str = "day",
    by_region: bool = False,
    period: tuple[date, date] | None = (date(2026, 7, 21), date(2026, 7, 27)),
    fill: bool = False,
) -> QuerySpec:
    """`fill`: every day of the calendar a row, one of no rows too; unasked, the days of rows
    alone (empty.zero, 2026-12-08 user ruling)."""
    dimensions = [
        Dimension(table="dw.visits", column="base_dt", label="day", time_grain=grain, fill=fill)
    ]
    if by_region:
        dimensions.append(Dimension(table="dw.visits", column="region", label="region"))
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.visits", column="guid", aggregation="count_distinct", label="n")
        ],
        dimensions=dimensions,
        filters=list(conditions),
        period=Period(start=period[0], end=period[1]) if period else None,
    )


def _day(op: str, value: str | list[str]) -> Condition:
    return Condition(table="dw.visits", column="base_dt", op=op, value=value)


def answered(spec: QuerySpec, form: str = "iso") -> list[tuple]:
    visits = {
        "iso": _visits(),
        "compact": _visits(day="20260729"),
        "date": _visits(type_="date"),
    }[form]
    known = snapshot([visits])
    compiled = compile_plan(known, spec, today_is=TODAY)
    own, _ = answer_rows(compiled, _ran(loaded(known, _rows(form)), compiled.sql))
    return [tuple(row) for row in own]


def _days(found: list[tuple]) -> list[int]:
    return [date.fromisoformat(str(row[0])[:10]).day for row in found]


def test_a_day_left_out_by_a_condition_on_the_bucketed_date_is_no_row():
    found = answered(_asked(_day("!=", "2026-07-24")))
    assert _days(found) == [21, 22, 23, 25, 26, 27]
    assert all(row[1] > 0 for row in found)


@pytest.mark.parametrize("form", ["iso", "compact", "date"])
def test_the_day_is_left_out_whatever_the_date_column_writes_days_as(form):
    value = "20260724" if form == "compact" else "2026-07-24"
    assert _days(answered(_asked(_day("!=", value)), form)) == [21, 22, 23, 25, 26, 27]


@pytest.mark.parametrize(
    ("condition", "days"),
    [
        (_day("not in", ["2026-07-23", "2026-07-24"]), [21, 22, 25, 26, 27]),
        (_day(">=", "2026-07-25"), [25, 26, 27]),
        (_day("<", "2026-07-23"), [21, 22]),
        (_day("between", ["2026-07-22", "2026-07-23"]), [22, 23]),
        (_day("=", "2026-07-24"), [24]),
        (_day("in", ["2026-07-21", "2026-07-27"]), [21, 27]),
    ],
)
def test_every_condition_on_the_date_keeps_only_the_buckets_it_keeps_days_of(condition, days):
    assert _days(answered(_asked(condition))) == days


def test_conditions_on_the_date_meet():
    asked = _asked(_day(">=", "2026-07-23"), _day("!=", "2026-07-25"))
    assert _days(answered(asked)) == [23, 24, 26, 27]


def test_each_group_s_calendar_leaves_the_day_out_too():
    found = answered(_asked(_day("!=", "2026-07-24"), by_region=True))
    assert sorted({d for d in _days(found)}) == [21, 22, 23, 25, 26, 27]
    assert not [row for row in found if str(row[0]).startswith("2026-07-24")]


def test_a_week_with_a_day_kept_is_a_bucket_and_one_with_none_is_not():
    # Weeks from Monday: 7/20 (the 21st to the 26th asked) and 7/27 (the 27th).
    kept_one = answered(_asked(_day("!=", "2026-07-24"), grain="week"))
    assert [str(row[0])[:10] for row in kept_one] == ["2026-07-20", "2026-07-27"]
    none_kept = answered(_asked(_day("<", "2026-07-27"), grain="week"))
    assert [str(row[0])[:10] for row in none_kept] == ["2026-07-20"]


def test_a_calendar_of_no_period_leaves_the_day_out_too():
    found = answered(_asked(_day("!=", "2026-07-24"), period=None))
    assert 24 not in _days(found) and {20, 23, 25, 28} <= set(_days(found))


def test_a_condition_on_another_column_lays_every_bucket():
    other = Condition(table="dw.visits", column="region", op="!=", value="north")
    assert _days(answered(_asked(other))) == [21, 22, 23, 24, 25, 26, 27]


def test_the_plan_says_the_buckets_it_left_off():
    known = snapshot([_visits()])
    compiled = compile_plan(known, _asked(_day("!=", "2026-07-24")), today_is=TODAY)
    assert "off: 2026-07-24~2026-07-24" in compiled.explain


def test_days_kept_by_each_op():
    d = date(2026, 7, 24)
    assert days_kept("=", [d]) == ((d, d),)
    later = date(2026, 7, 26)
    assert days_kept("in", [later, d, later]) == ((d, d), (later, later))
    assert days_kept("!=", [d]) == ((date.min, date(2026, 7, 23)), (date(2026, 7, 25), date.max))
    assert days_kept("<", [d]) == ((date.min, date(2026, 7, 23)),)
    assert days_kept("<=", [d]) == ((date.min, d),)
    assert days_kept(">", [d]) == ((date(2026, 7, 25), date.max),)
    assert days_kept(">=", [d]) == ((d, date.max),)
    assert days_kept("between", [d, date(2026, 7, 26)]) == ((d, date(2026, 7, 26)),)
    assert days_kept("between", [date(2026, 7, 26), d]) == ()
    assert days_kept("is null", []) == ()
    assert days_kept("is not null", []) == EVERY_DAY
    assert days_kept("like", [d]) is None
    assert days_kept("<", [d, d]) is None
    assert days_kept("<", [date.min]) == () and days_kept(">", [date.max]) == ()
    assert days_kept("!=", [date.min]) == ((date(1, 1, 2), date.max),)
    assert days_kept("!=", [date.max]) == ((date.min, date(9999, 12, 30)),)


def test_the_days_either_condition_keeps_and_the_days_one_leaves_out():
    first = (date(2026, 7, 1), date(2026, 7, 10))
    meeting = (date(2026, 7, 8), date(2026, 7, 20))
    later = (date(2026, 8, 1), date(2026, 8, 2))
    assert join_days((first,), (meeting,)) == ((date(2026, 7, 1), date(2026, 7, 20)),)
    assert join_days((first,), (later,)) == join_days((later,), (first,)) == (first, later)
    assert join_days((), (later,)) == (later,) and join_days((first,), ()) == (first,)
    assert join_days(EVERY_DAY, (first,)) == EVERY_DAY
    assert apart_days((first,)) == (
        (date.min, date(2026, 6, 30)),
        (date(2026, 7, 11), date.max),
    )
    assert apart_days(()) == EVERY_DAY and apart_days(EVERY_DAY) == ()


def test_buckets_off_are_those_no_kept_day_is_in():
    kept = meet_days(EVERY_DAY, days_kept("!=", [date(2026, 7, 24)]))
    start, end = date(2026, 7, 21), date(2026, 7, 27)
    assert buckets_off(kept, "day", start, end) == ((date(2026, 7, 24), date(2026, 7, 24)),)
    assert buckets_off(kept, "week", date(2026, 7, 20), date(2026, 7, 27)) == ()
    # Of the rows' own calendar: only the days between the first and last kept.
    assert buckets_off(kept, "day", None, None) == ((date(2026, 7, 24), date(2026, 7, 24)),)
    assert buckets_off((), "day", None, None) == ()
    # A month none of whose days is kept, in a calendar of three.
    june = days_kept("not in", [date(2026, 6, 1) + timedelta(days=n) for n in range(30)])
    assert buckets_off(june, "month", date(2026, 5, 1), date(2026, 7, 1)) == (
        (date(2026, 6, 1), date(2026, 6, 1)),
    )
    # The calendar's last year: no bucket after it is built.
    assert buckets_off(days_kept("<", [date(9999, 6, 1)]), "year", None, None) == ()


@pytest.mark.parametrize(
    "asked",
    [
        _asked(_day("!=", "2026-07-24")),
        _asked(_day("not in", ["2026-07-23", "2026-07-24"]), by_region=True),
        _asked(_day(">=", "2026-07-25")),
        _asked(_day("!=", "2026-07-24"), grain="week"),
        _asked(_day("<", "2026-07-27"), grain="week"),
        _asked(_day("!=", "2026-07-24"), period=None),
    ],
)
def test_the_interpreter_reads_the_definition_alike(asked):
    """The oracle's interpreter (D9, spine.kept_days), its own reading of the rule: the
    compiled answer is the defined one."""
    from oracle.engine import differ

    found = differ(snapshot([_visits()]), asked, _rows())
    assert found.kind == "match", found


def test_a_day_written_without_marks_is_the_one_a_column_writes_with_them():
    """cond.moment: '20260724' asked of a column writing 2026-07-24 is that day, its rows left out
    and its bucket none: not a text its rows differ from, each of them."""
    assert _days(answered(_asked(_day("!=", "20260724"), fill=True))) == [21, 22, 23, 25, 26, 27]
    # Nor is a day of no rows laid as the calendar's, a 0 of what was left out.
    to_29th = (date(2026, 7, 21), date(2026, 7, 29))
    found = answered(_asked(_day("!=", "20260729"), period=to_29th, fill=True))
    assert _days(found) == list(range(21, 29))


def test_a_value_with_marks_lays_every_bucket_of_a_column_writing_none():
    """The day's rows are left out, as the column writes it; the calendar reads no day of the
    condition, and lays that one too."""
    found = answered(_asked(_day("!=", "2026-07-24"), fill=True), "compact")
    assert _days(found) == list(range(21, 28))
    assert [row[1] for row in found if row[1] == 0] == [found[3][1]]


def test_a_value_no_calendar_has_lays_every_bucket():
    assert _days(answered(_asked(_day("!=", "2026-02-30")))) == list(range(21, 28))


def test_a_figure_s_own_condition_on_the_date_lays_every_bucket():
    """fig.own: a figure's condition keeps its own rows only; the calendar is the
    question's, and another figure beside it may count the day (M3)."""
    own = Measure(
        table="dw.visits",
        column="guid",
        aggregation="count_distinct",
        label="n",
        filters=[_day("!=", "2026-07-24")],
    )
    asked = _asked(fill=True).model_copy(update={"measures": [own]})
    found = answered(asked)
    assert _days(found) == list(range(21, 28))
    assert [row[1] for row in found if str(row[0]).startswith("2026-07-24")] == [0]


def test_a_time_column_s_condition_lays_every_bucket():
    """A time compared to a day keeps the day's other moments: the bucket has rows."""
    visits = table(
        "dw.hits",
        [column("hit_at", "timestamp", "time"), column("guid", "string", "identifier")],
    )
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.hits", column="guid", aggregation="count", label="n")],
        dimensions=[Dimension(table="dw.hits", column="hit_at", label="day", time_grain="day")],
        filters=[Condition(table="dw.hits", column="hit_at", op="!=", value="2026-07-24")],
        period=Period(start=date(2026, 7, 21), end=date(2026, 7, 27)),
    )
    compiled = compile_plan(snapshot([visits]), asked, today_is=TODAY)
    assert "off:" not in compiled.explain


def test_buckets_off_are_bounded_by_the_calendar_s_last_bucket_s_last_day():
    d = date
    # Weeks of 7/20 and 7/27, its days to 8/2: the days left out after them are no bucket.
    assert (
        buckets_off(days_kept("<", [d(2026, 7, 29)]), "week", d(2026, 7, 20), d(2026, 7, 27)) == ()
    )
    # One day asked: the next day left out is none of its buckets.
    assert (
        buckets_off(days_kept("!=", [d(2026, 7, 25)]), "day", d(2026, 7, 24), d(2026, 7, 24)) == ()
    )
    assert buckets_off(
        days_kept("!=", [d(2026, 7, 24)]), "day", d(2026, 7, 24), d(2026, 7, 24)
    ) == ((d(2026, 7, 24), d(2026, 7, 24)),)


def test_a_week_is_off_only_when_every_day_of_it_is():
    d = date
    start, end = d(2026, 7, 13), d(2026, 8, 10)
    # 7/22 to 8/9 left out: the weeks of 7/27 and 8/3 (7/20 and 8/10 keep a day).
    gap = days_kept("not in", [d(2026, 7, 22) + timedelta(days=n) for n in range(19)])
    assert buckets_off(gap, "week", start, end) == ((d(2026, 7, 27), d(2026, 8, 3)),)
    # 7/27 to 8/8 left out: the week of 8/3 keeps 8/9, so only 7/27's is off.
    gap = days_kept("not in", [d(2026, 7, 27) + timedelta(days=n) for n in range(13)])
    assert buckets_off(gap, "week", start, end) == ((d(2026, 7, 27), d(2026, 7, 27)),)
    # Of the rows' own calendar alike.
    assert buckets_off(gap, "week", None, None) == ((d(2026, 7, 27), d(2026, 7, 27)),)


def test_one_day_kept_by_between_or_by_meeting_is_kept():
    d = date(2026, 7, 24)
    assert days_kept("between", [d, d]) == ((d, d),)
    assert meet_days(((d, d),), EVERY_DAY) == ((d, d),)
    assert meet_days(((d, d),), ((date(2026, 7, 25), date.max),)) == ()


def test_the_calendar_s_last_days_are_buckets_too():
    """No bucket past 9999 is built: the last one ends on date.max."""
    end = date.max
    assert buckets_off(days_kept("!=", [end]), "day", date(9999, 12, 30), end) == ((end, end),)
    june = days_kept("<", [date(9999, 6, 1)])
    assert buckets_off(june, "year", date(9999, 1, 1), date(9999, 1, 1)) == ()
    assert (
        buckets_off(
            days_kept(">", [date(9999, 12, 1)]), "month", date(9999, 12, 1), date(9999, 12, 1)
        )
        == ()
    )
    assert buckets_off(
        days_kept("<", [date(9999, 12, 1)]), "month", date(9999, 11, 1), date(9999, 12, 1)
    ) == ((date(9999, 12, 1), date(9999, 12, 1)),)
    gone = days_kept("<", [date(9999, 11, 1)])
    assert buckets_off(gone, "month", date(9999, 10, 1), date(9999, 12, 1)) == (
        (date(9999, 11, 1), date(9999, 12, 1)),
    )
    # Before the calendar's first day, no bucket is built either.
    first = days_kept(">", [date(1, 1, 1)])
    assert buckets_off(first, "day", date(1, 1, 1), date(1, 1, 2)) == (
        (date(1, 1, 1), date(1, 1, 1)),
    )


def test_a_condition_on_another_date_of_the_rows_lays_every_bucket():
    """The calendar is of the bucketed date: a condition on another date of the same rows
    leaves the rows of a day, not the day (the 29th, of no rows, is laid)."""
    visits = table(
        "dw.visits",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("seen_dt", "string", "time", values=["2026-07-20"]),
            column("guid", "string", "identifier"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-29"},
        earliest_partition={"base_dt": "2026-07-01"},
    )
    seen = Condition(table="dw.visits", column="seen_dt", op="!=", value="2026-07-29")
    asked = _asked(seen, period=(date(2026, 7, 21), date(2026, 7, 29)))
    compiled = compile_plan(snapshot([visits]), asked, today_is=TODAY)
    assert "off:" not in compiled.explain


def test_a_condition_on_another_column_before_one_on_the_date_leaves_the_day_out_still():
    other = Condition(table="dw.visits", column="region", op="!=", value="north")
    assert _days(answered(_asked(other, _day("!=", "2026-07-24")))) == [21, 22, 23, 25, 26, 27]
