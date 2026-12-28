"""The time from one moment of a row to another (definition table expression.elapsed): days,
and the months and years that are over, counted by their dates, hours, minutes and seconds by
the clock, with the part of one left over (or `whole` ones alone, toward zero), below zero where
the end is first, no number where either has no value; each end a column's, a day, the day the
question is asked of, or one of several (the first that has a value, the latest, the earliest).
It is a number of the row as any other: summed, averaged, compared, chosen by, and the bands of
a grade are limits of it. A moment of a column a person may not read is no moment of theirs. The
writer is shown it where a row has two times. Compiled and run on DuckDB as Trino runs it.
Synthetic data."""

import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.knowledge.model import TableKnowledge
from core.prompts import text
from core.query import intent
from core.query.class_rows import each_class, number_places
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.held import HeldDefinition, class_id
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.binding import misbound
from core.query.plan.bound import BoundChosen, BoundDay, BoundElapsed
from core.query.plan.errors import Unsupported
from core.query.plan.expression import bound_expression, columns_of, kind_of
from core.query.plan.held import canonical, minted, placed
from core.query.plan.render import formula_text
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.same_figures import _lasted
from core.query.spec import (
    MOMENT_DEPTH,
    MOMENTS,
    ConditionTree,
    Expression,
    Moment,
    QuerySpec,
    on_day,
)
from core.query.written_sql import _length_of_one

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
JOBS = table(
    "fix.jobs",
    [
        column("job_id", "string", "identifier"),
        column("shop_id", "string", "identifier"),
        column("opened_at", "timestamp", "time"),
        column("promised_at", "timestamp", "time"),
        column("finished_at", "timestamp", "time"),
        column("redone_at", "timestamp", "time"),
        column("due_on", "date", "time"),
        column("paid_on", "string", "time", values=["2026-07-04"]),
        column("logged", "string", "time", values=["2026-07-04 09:00:00"]),
        column("noted", "string", "time"),
        column("fee", "double", "measure"),
    ],
    key_columns=["job_id"],
    key_verified=True,
)
SHOPS = table(
    "fix.shops",
    [
        column("shop_id", "string", "identifier"),
        column("since", "date", "time"),
    ],
    role="dimension",
    key_columns=["shop_id"],
    key_verified=True,
)
KNOWN = snapshot([JOBS, SHOPS], [join("fix.jobs", "fix.shops", ("shop_id", "shop_id"))])


def at(day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, 7, day, hour, minute, second)


ROWS = {
    "fix.jobs": [
        # Opened late in the evening, finished 10 minutes and 30 seconds after the time
        # promised, never done again; due the day it was promised, paid two days later.
        ("j1", "s1", at(1, 23, 50), at(2, 10), at(2, 10, 10, 30), None, date(2026, 7, 2),
         "2026-07-04", "2026-07-02 10:00:00", None, 10.0),
        # Finished a minute and a half before the time promised, done again nine days on.
        ("j2", "s1", at(2, 0, 10), at(3, 12), at(3, 11, 58, 30), at(12, 9), date(2026, 7, 5),
         "2026-07-05", "2026-07-03 11:00:00", None, 20.0),
        # Not finished yet.
        ("j3", "s2", at(5, 9), at(6, 9), None, None, None, None, None, None, 30.0),
        # Finished two hours and a second late; its due day before the day it was opened.
        ("j4", "s2", at(20, 8), at(21, 8), at(21, 10, 0, 1), at(22, 8), date(2026, 7, 19),
         "2026-07-31", "2026-07-21 10:00:00", None, 40.0),
    ],
    "fix.shops": [("s1", date(2026, 6, 1)), ("s2", date(2026, 7, 20))],
}  # fmt: skip


def when(name: str, table_id: str = "fix.jobs") -> dict:
    return {"column": {"table": table_id, "column": name}}


def between(start: dict, end: dict, unit: str = "minute", **extra) -> dict:
    return {"elapsed": {"start": start, "end": end, "unit": unit, **extra}}


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def figure(expression: dict, aggregation: str = "max", label: str = "wait", **extra) -> dict:
    return {
        "table": "fix.jobs",
        "aggregation": aggregation,
        "label": label,
        "expression": expression,
        **extra,
    }


BY_JOB = [{"table": "fix.jobs", "column": "job_id", "label": "job"}]


def answered(s: QuerySpec, known=KNOWN, rows=ROWS, today: date = T):
    planned = compile_plan(known, s, today_is=today)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, [tuple(r) for r in got]


def of_each(expression: dict, today: date = T) -> dict:
    """The expression's number on each job."""
    return dict(answered(spec(figure(expression), dimensions=BY_JOB), today=today)[1])


LATE = (when("promised_at"), when("finished_at"))


# ---- what it counts ------------------------------------------------------------------


@pytest.mark.parametrize(("unit", "seconds"), [("second", 1), ("minute", 60), ("hour", 3600)])
def test_by_the_clock_with_the_part_of_one_left_over(unit, seconds):
    """Half an hour late is half an hour late: not none, and not one. None where an end has no
    value."""
    late = {"j1": 630, "j2": -90, "j3": None, "j4": 7201}
    assert of_each(between(*LATE, unit)) == {
        job: None if n is None else pytest.approx(n / seconds, abs=1e-12) for job, n in late.items()
    }


def test_a_part_of_a_second_is_counted():
    """A time is kept to its thousandths: half a second after is within one second, and not
    within none."""
    start = at(5, 9)
    rows = [
        (name, "s1", start, start + timedelta(milliseconds=ms), *[None] * 7)
        for name, ms in (("j1", 500), ("j2", -1500), ("j3", 90_000))
    ]
    known = {"known": KNOWN, "rows": {**ROWS, "fix.jobs": rows}}
    for unit, by in (("second", 1), ("minute", 60)):
        told = spec(figure(between(when("opened_at"), LATE[0], unit)), dimensions=BY_JOB)
        got = dict(answered(told, **known)[1])
        assert got == pytest.approx({"j1": 0.5 / by, "j2": -1.5 / by, "j3": 90 / by})
    late = compared(between(when("opened_at"), LATE[0], "second"), ">", 0)
    assert answered(spec(JOBS_COUNTED, filters=[late]), **known)[1] == [(2,)]


@pytest.mark.parametrize(
    ("unit", "j1", "j2", "j4"),
    [("second", 630, -90, 7201), ("minute", 10, -1, 120), ("hour", 0, 0, 2), ("day", 0, 0, 0)],
)
def test_whole_units_alone_are_toward_zero(unit, j1, j2, j4):
    """As DATE_DIFF counts them; a day is one either way."""
    counted = of_each(between(*LATE, unit, whole=True))
    assert counted == {"j1": j1, "j2": j2, "j3": None, "j4": j4}
    if unit == "day":
        assert counted == of_each(between(*LATE, unit))


def test_a_limit_is_met_to_the_moment():
    """Within ten minutes is ten minutes and no second more: j1 was 10 minutes 30 late."""
    [within, whole] = [
        {**JOBS_COUNTED, "label": label, "filters": [compared(late, "<=", 10)]}
        for label, late in (("within", between(*LATE)), ("whole", between(*LATE, whole=True)))
    ]
    assert answered(spec(within, whole))[1] == [(1, 2)]
    # Two hours and a second is more than two hours, 7,201 seconds are not more than 7,201.
    over = [
        {**JOBS_COUNTED, "label": label, "filters": [compared(between(*LATE, unit), ">", most)]}
        for label, unit, most in (("hours", "hour", 2), ("seconds", "second", 7201))
    ]
    assert answered(spec(*over))[1] == [(1, 0)]


def test_days_are_counted_by_their_dates_however_each_is_written():
    # Opened at 23:50 on the 1st, promised for the 2nd: a day, though ten hours.
    assert of_each(between(when("opened_at"), when("promised_at"), "day")) == {
        "j1": 1, "j2": 1, "j3": 1, "j4": 1,
    }  # fmt: skip
    # A time and a date, a date and a text that writes one, a text that writes a time.
    assert of_each(between(when("opened_at"), when("due_on"), "day")) == {
        "j1": 1, "j2": 3, "j3": None, "j4": -1,
    }  # fmt: skip
    assert of_each(between(when("due_on"), when("paid_on"), "day")) == {
        "j1": 2, "j2": 0, "j3": None, "j4": 12,
    }  # fmt: skip
    assert of_each(between(when("logged"), when("paid_on"), "day")) == {
        "j1": 2, "j2": 2, "j3": None, "j4": 10,
    }  # fmt: skip


# From one date to another, the months and the years that are over: a month on the day of the month
# it began, or on the last of one that has no such day, and a year twelve of those.
OVER = [
    (date(2026, 1, 15), date(2026, 2, 14), 0, 0),
    (date(2026, 1, 15), date(2026, 2, 15), 1, 0),
    (date(2026, 1, 31), date(2026, 2, 27), 0, 0),
    (date(2026, 1, 31), date(2026, 2, 28), 1, 0),
    (date(2026, 1, 31), date(2026, 3, 30), 1, 0),
    (date(2026, 1, 31), date(2026, 3, 31), 2, 0),
    (date(2026, 3, 31), date(2026, 4, 29), 0, 0),
    (date(2026, 3, 31), date(2026, 4, 30), 1, 0),
    # A month from the last day of February is over on the 28th, not on the last of March.
    (date(2026, 2, 28), date(2026, 3, 27), 0, 0),
    (date(2026, 2, 28), date(2026, 3, 28), 1, 0),
    (date(2024, 2, 29), date(2025, 2, 27), 11, 0),
    (date(2024, 2, 29), date(2025, 2, 28), 12, 1),
    (date(2024, 2, 29), date(2028, 2, 28), 47, 3),
    (date(2024, 2, 29), date(2028, 2, 29), 48, 4),
    (date(2023, 7, 31), date(2026, 7, 30), 35, 2),
    (date(2023, 7, 31), date(2026, 7, 31), 36, 3),
    (date(2025, 12, 31), date(2026, 1, 1), 0, 0),
    (date(2026, 7, 31), date(2026, 7, 31), 0, 0),
]


@pytest.mark.parametrize(("unit", "of"), [("month", 2), ("year", 3)])
def test_the_months_and_years_that_are_over_by_the_dates(unit, of):
    """Begun ten minutes before midnight and ended ten after it: of the dates, whatever the hours.
    Counted back from the end they are as many below zero."""
    rows = [
        (
            f"j{i}",
            "s1",
            datetime.combine(a, time(23, 50)),
            datetime.combine(b, time(0, 10)),
            *[None] * 7,
        )
        for i, (a, b, *_) in enumerate(OVER)
    ]
    ends = (when("opened_at"), when("promised_at"))
    for start, end, sign in ((*ends, 1), (*reversed(ends), -1)):
        for whole in (False, True):  # whole ones alone either way
            told = spec(figure(between(start, end, unit, whole=whole)), dimensions=BY_JOB)
            got = dict(answered(told, rows={**ROWS, "fix.jobs": rows})[1])
            assert got == {f"j{i}": sign * n[of] for i, n in enumerate(OVER)}


def test_months_of_dates_however_each_is_written():
    begun, ended = datetime(2026, 1, 31, 23, 50), date(2026, 1, 31)
    rows = [
        (
            "j1",
            "s1",
            begun,
            None,
            None,
            None,
            ended,
            "2026-02-28",
            "2026-02-28 00:10:00",
            "20260228",
            1.0,
        )
    ]
    known = {"rows": {**ROWS, "fix.jobs": rows}}
    for start in ("opened_at", "due_on"):
        for end in ("paid_on", "logged", "noted"):
            told = spec(figure(between(when(start), when(end), "month")))
            assert answered(told, **known)[1] == [(1,)], (start, end)
    # To the day the question is asked of; from one day; to one that has not come, none.
    since = spec(figure(between(when("due_on"), {"today": True}, "month")))
    assert answered(since, **known, today=date(2026, 7, 30))[1] == [(5,)]
    assert answered(since, **known, today=date(2026, 7, 31))[1] == [(6,)]
    leap = {"day": "2024-02-29"}
    for unit, n in (("month", 23), ("year", 1)):
        assert answered(spec(figure(between(leap, when("due_on"), unit))), **known)[1] == [(n,)]
    never = spec(figure(between(when("due_on"), when("finished_at"), "year")))
    assert answered(never, **known)[1] == [(None,)]


def test_a_limit_in_months_is_no_number_of_days():
    """Four weeks are a month from the last of January and none from the first of July."""
    ends = [
        (date(2026, 1, 31), "2026-02-28"),
        (date(2026, 7, 1), "2026-07-29"),
        (date(2026, 7, 1), "2026-07-31"),
        (date(2026, 7, 1), "2026-08-01"),
    ]
    rows = [(f"j{i}", "s1", *[None] * 4, a, b, None, None, 1.0) for i, (a, b) in enumerate(ends)]
    lasted = between(when("due_on"), when("paid_on"), "month")
    told = spec(JOBS_COUNTED, dimensions=BY_JOB, filters=[compared(lasted, ">=", 1)])
    got = dict(answered(told, rows={**ROWS, "fix.jobs": rows})[1])
    assert got == {"j0": 1, "j3": 1}


def test_the_rows_that_tell_two_calculations_apart_count_them_so():
    """core.query.same_figures computes a calculation on rows of its own: by the same dates."""
    at = lambda d, seconds: d.toordinal() * 86_400 + seconds  # noqa: E731
    for a, b, months, years in OVER:
        for unit, n in (("month", months), ("year", years)):
            for whole in (False, True):
                assert _lasted(at(a, 86_000), at(b, 600), unit, whole) == n
                assert _lasted(at(b, 600), at(a, 86_000), unit, whole) == -n
    assert _lasted(None, at(date(2026, 1, 1), 0), "month", False) is None
    # Nor from the day before the first a calendar has, or to the day after its last.
    first, last = at(date.min, 0), at(date.max, 0)
    assert _lasted(first, last, "year", False) == 9_998
    for start, end in ((first - 86_400, last), (first, last + 86_400)):
        assert _lasted(start, end, "month", False) is None is _lasted(end, start, "year", False)
    # A month has no one length, for a number of them to be so many of a shorter unit.
    assert _length_of_one(Expression.model_validate(between(*LATE, "day"))) == 86_400
    for unit in ("month", "year"):
        assert _length_of_one(Expression.model_validate(between(*LATE, unit))) is None


def test_the_first_moment_that_has_a_value():
    # Done again where it was, else finished: j2 on the 12th, j4 on the 22nd.
    done = {"first_of": [when("redone_at"), when("finished_at")]}
    assert of_each(between(when("opened_at"), done, "day")) == {
        "j1": 1, "j2": 10, "j3": None, "j4": 2,
    }  # fmt: skip
    # Among three, a time and dates: the first of them each row has.
    any_of = {"first_of": [when("redone_at"), when("finished_at"), when("opened_at")]}
    assert of_each(between(when("opened_at"), any_of, "minute")) == {
        "j1": 620.5, "j2": 14_930, "j3": 0, "j4": 2_880,
    }  # fmt: skip


def test_the_latest_and_the_earliest_have_no_value_where_one_of_theirs_has_none():
    both = [when("promised_at"), when("finished_at")]
    assert of_each(between(when("promised_at"), {"latest_of": both}, "second")) == {
        "j1": 630, "j2": 0, "j3": None, "j4": 7201,
    }  # fmt: skip
    assert of_each(between(when("promised_at"), {"earliest_of": both}, "second")) == {
        "j1": 0, "j2": -90, "j3": None, "j4": 0,
    }  # fmt: skip
    # The first with a value inside: no row without one.
    held = {"latest_of": [when("promised_at"), {"first_of": [*reversed(both)]}]}
    assert of_each(between(when("promised_at"), held, "second")) == {
        "j1": 630, "j2": 0, "j3": 0, "j4": 7201,
    }  # fmt: skip


def test_the_day_the_question_is_asked_of_and_one_day():
    since = between(when("opened_at"), {"today": True}, "day")
    assert of_each(since) == {"j1": 30, "j2": 29, "j3": 26, "j4": 11}
    assert of_each(since, today=date(2026, 8, 1)) == {"j1": 31, "j2": 30, "j3": 27, "j4": 12}
    fixed = between({"day": "2026-07-10"}, when("opened_at"), "day")
    assert of_each(fixed) == {"j1": -9, "j2": -8, "j3": -5, "j4": 10}
    # Still open: counted to the day asked, else to the day it was finished.
    until = {"first_of": [when("finished_at"), {"today": True}]}
    assert of_each(between(when("opened_at"), until, "day")) == {
        "j1": 1, "j2": 1, "j3": 26, "j4": 1,
    }  # fmt: skip


def test_a_moment_of_the_thing_the_row_is_tied_to():
    planned, got = answered(
        spec(
            figure(between(when("since", "fix.shops"), when("opened_at"), "day")),
            dimensions=BY_JOB,
        )
    )
    assert dict(got) == {"j1": 30, "j2": 31, "j3": -15, "j4": 0}
    assert 'JOIN "fix"."shops"' in planned.sql


# ---- a number of the row as any other ------------------------------------------------


def compared(expression: dict, op: str, value: float) -> dict:
    return {"compared": {"expression": expression, "op": op, "value": value}}


def in_time(most: float) -> dict:
    """1 on each job finished at most so many minutes late, else 0."""
    kept = {"when": compared(between(*LATE), "<=", most), "then": {"number": 1}}
    return {"case": {"branches": [kept], "otherwise": {"number": 0}}}


JOBS_COUNTED = {"table": "fix.jobs", "aggregation": "count", "label": "jobs"}


def test_a_share_by_the_time_between():
    # j1 (10 minutes and a half) and j2 (early) of four: the job not finished is none of them.
    assert answered(spec(figure(in_time(10.5), "avg", "in time")))[1] == [(0.5,)]
    assert answered(spec(figure(in_time(10), "avg", "in time")))[1] == [(0.25,)]
    counted = [figure(in_time(11), "sum", "in time"), JOBS_COUNTED]
    assert answered(spec(*counted))[1] == [(2, 4)]


def test_an_average_and_a_formula_of_it():
    done = {"first_of": [when("redone_at"), when("finished_at")]}
    days = between(when("opened_at"), done, "day")
    # 1, 10 and 2 days; the job not finished has none.
    assert answered(spec(figure(days, "avg")))[1] == [(13 / 3,)]
    hours = {"op": "/", "left": between(*LATE, "second"), "right": {"number": 3600}}
    for told in (hours, between(*LATE, "hour")):
        _, got = answered(spec(figure(told, "sum", "hours")))
        assert got == [(pytest.approx((630 - 90 + 7201) / 3600),)]
    fee = {"op": "*", "left": days, "right": when("fee")}
    assert answered(spec(figure(fee, "sum", "fee")))[1] == [(10.0 + 200.0 + 80.0,)]


def test_only_the_rows_so_long():
    long = compared(between(when("opened_at"), when("finished_at"), "hour"), ">=", 12)
    # 10, 35 and 26 hours: two jobs of twelve or more.
    planned, got = answered(spec(JOBS_COUNTED, filters=[long]))
    assert got == [(2,)]
    said = {n.code: n.text for n in planned.notes}
    assert said["filter.tree"] == "[1] >= 12인 행만 셌습니다."
    assert said["filter.elapsed"] == (
        "[1]은(는) jobs.opened_at부터 jobs.finished_at까지 시간 수입니다."
    )
    # The rows of one figure alone, and none of them: the job of no such time is in it.
    kept = {**JOBS_COUNTED, "label": "long", "filters": [long]}
    assert answered(spec(JOBS_COUNTED, kept))[1] == [(4, 2)]
    assert answered(spec(JOBS_COUNTED, filters=[{"none_of": [long]}]))[1] == [(2,)]


# ---- the classes a document names by it ----------------------------------------------


def test_a_class_is_of_the_rows_left_of_its_band():
    """Twenty-six hours is one band's end: a job of a second more is of the band after it, and a
    job not finished of all that is left."""
    took = between(when("opened_at"), when("finished_at"), "hour")
    bands = [("quick", compared(took, "<=", 26)), ("slow", compared(took, "<=", 36))]
    of = HeldDefinition(
        id="doc:speed000",
        term="Speed",
        kind="classes",
        table="fix.jobs",
        labels={
            "branches": [{"label": name, "when": rows} for name, rows in bands],
            "otherwise": "open",
        },
        words="Speed",
        whole=True,
    )
    held = {d.id: d for d in [of, *each_class(of, number_places(KNOWN))]}
    by = {"table": "fix.jobs", "label": "speed", "definition": of.id}
    divided = placed(spec(JOBS_COUNTED, dimensions=[by]), held)
    assert not (divided.sent_back() or divided.notes)
    assert answered(divided.spec)[1] == [("quick", 1), ("slow", 2), ("open", 1)]
    for name, jobs in (("quick", 1), ("slow", 2), ("open", 1)):
        kept = placed(
            spec(JOBS_COUNTED, filters=[{"definition": class_id(of.id, name)}]), held
        ).spec
        assert answered(kept)[1] == [(jobs,)], name
    # The rows of the second are said by the two limits left, of one number.
    slow = held[class_id(of.id, "slow")].condition
    assert [(c.compared.op, c.compared.value) for c in slow.all_of] == [(">", 26), ("<=", 36)]


def test_a_limit_told_of_one_time_and_written_of_another_is_said():
    """A definition held in parts (its words write a number more than it uses), its hours
    written between two other moments."""

    def rush(end: str) -> dict:
        return compared(between(when("opened_at"), when(end), "hour"), "<=", 24)

    told = minted(
        KNOWN,
        term="Rush",
        source="document:guide",
        words="finished no more than 24 hours after it was opened (form 7)",
        table="fix.jobs",
        figure=None,
        condition=ConditionTree.model_validate(rush("finished_at")),
        others={},
    )
    assert told is not None and not told.whole and told.parts
    assert misbound(spec(JOBS_COUNTED, filters=[rush("finished_at")]), [told]) == []
    [found] = misbound(spec(JOBS_COUNTED, filters=[rush("promised_at")]), [told])
    assert found.told() == "hours(opened_at, finished_at) <= 24"
    assert found.written == "hours(opened_at, promised_at) <= 24"


# ---- what a person may not read --------------------------------------------------------


@pytest.mark.parametrize(
    ("hidden", "asked"),
    [
        ("fix.jobs.finished_at", spec(figure(between(*LATE)))),
        # Whichever of several it is, though another of them is theirs.
        (
            "fix.jobs.redone_at",
            spec(
                figure(
                    between(
                        when("opened_at"),
                        {
                            "first_of": [
                                when("finished_at"),
                                {"latest_of": [when("promised_at"), when("redone_at")]},
                            ]
                        },
                    )
                )
            ),
        ),
        ("fix.jobs.promised_at", spec(JOBS_COUNTED, filters=[compared(between(*LATE), ">", 5)])),
        ("fix.shops.since", spec(figure(between(when("since", "fix.shops"), LATE[1], "day")))),
    ],
)
def test_a_moment_kept_from_a_person_is_no_moment_of_theirs(hidden, asked):
    scope = DataScope(denied_columns=frozenset({hidden}))
    table_id, _, name = hidden.rpartition(".")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(visible(KNOWN, scope), asked, today_is=T)
    # As a column nobody has: it is not said that there is one.
    assert refused.value.code == "column.unknown"
    assert refused.value.params == {"table": table_id, "column": name}
    # Nor does the SQL of another's plan run for them.
    sql, places = compile_plan(KNOWN, asked, today_is=T).sql, source_columns(KNOWN)
    with pytest.raises(Refused):
        guard_sql(sql, places, scope)
    others = DataScope(denied_columns=frozenset({"fix.jobs.fee"}))
    assert "fix.jobs" in guard_sql(sql, places, others)


def test_the_writer_is_shown_none_where_a_person_is_left_one_time():
    kept = {"promised_at", "finished_at", "redone_at", "due_on", "paid_on", "logged", "noted"}
    scope = DataScope(denied_columns=frozenset({f"fix.jobs.{c}" for c in kept}))
    assert intent.times_in_a_row(visible(KNOWN, scope))  # its shop's first day is one more
    alone = DataScope(denied_columns=scope.denied_columns | {"fix.shops.since"})
    assert intent.times_in_a_row(KNOWN)
    assert not intent.times_in_a_row(visible(KNOWN, alone))


def test_the_time_is_counted_on_the_rows_a_person_may_read():
    since = between(when("since", "fix.shops"), when("opened_at"), "day")
    asked = spec(figure(since, "sum", "days"), JOBS_COUNTED)
    # 30 and 31 days after the first shop's, 15 before the other's and on its very day.
    assert answered(asked)[1] == [(46, 4)]
    rows = (RowScope(values=frozenset({"s1"}), table="fix.shops", column="shop_id"),)
    sql = compile_plan(visible(KNOWN, DataScope(rows=rows)), asked, today_is=T).sql
    places = {t.id: (t.database, t.name) for t in KNOWN.tables}
    held = restricted_sql(sql, places, restrictions(KNOWN, rows)[0])
    assert _ran(loaded(KNOWN, ROWS), held) == [(61, 2)]


# ---- what the answer says ------------------------------------------------------------


def test_the_answer_says_from_which_to_which_in_what():
    done = {"first_of": [when("redone_at"), when("finished_at"), {"today": True}]}
    planned, _ = answered(spec(figure(between(when("opened_at"), done, "day"), "avg", "waits")))
    said = {n.code: n.text for n in planned.notes}
    assert said["measure.expression"] == "waits: 행마다 [1]을(를) 계산해 집계했습니다."
    assert said["expression.elapsed"] == (
        "waits: [1]은(는) jobs.opened_at부터 jobs.redone_at, jobs.finished_at, 2026-07-31 중 "
        "값이 있는 첫 번째까지 일 수입니다."
    )


def test_two_times_in_one_formula_are_told_apart():
    gap = {"op": "-", "left": between(*LATE), "right": between(when("opened_at"), LATE[0])}
    planned, _ = answered(spec(figure(gap)))
    said = [n.text for n in planned.notes if n.code == "expression.elapsed"]
    assert [t.split("은(는)")[0] for t in said] == ["wait: [1]", "wait: [2]"]
    chosen = {
        "earliest_of": [when("promised_at"), {"latest_of": [when("redone_at"), LATE[1]]}],
    }
    bound = bound_expression(
        KNOWN, "fix.jobs", Expression.model_validate(between(LATE[0], chosen, "second")), "x", "x"
    )
    assert formula_text(bound) == (
        "seconds(jobs.promised_at -> earliest_of(jobs.promised_at, "
        "latest_of(jobs.redone_at, jobs.finished_at)))"
    )


# ---- what it is not counted from -----------------------------------------------------


def elapsed_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    return [
        (spec(figure(between(when("opened_at"), when("fee")))), KNOWN),  # elapsed.not_time
        (spec(figure(between(when("opened_at"), when("due_on"), "hour"))), KNOWN),  # only_days
        (spec(figure(between(when("opened_at"), when("opened_at")))), KNOWN),  # elapsed.same
    ]


def test_each_refusal_is_said_by_its_code():
    found = []
    for s, known in elapsed_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        found.append((refused.value.code, refused.value.params))
    assert found == [
        ("elapsed.not_time", {"measure": "wait", "column": "fee", "column_label": "fee"}),
        ("elapsed.only_days", {"measure": "wait", "column_label": "due_on", "unit": "hour"}),
        ("elapsed.same", {"measure": "wait"}),
    ]


def test_a_refusal_calls_a_column_by_its_label():
    labels = {"due_on": "Day due", "fee": "Fee charged"}
    columns = [
        c.model_copy(update={"label": labels[c.name]}) if c.name in labels else c
        for c in JOBS.columns
    ]
    named = snapshot([JOBS.model_copy(update={"columns": columns}), SHOPS], KNOWN.joins)
    said = []
    for s, _ in elapsed_refused()[:2]:
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(named, s, today_is=T)
        said.append(refused.value.params["column_label"])
    assert said == ["Fee charged", "Day due"]
    # One of none, by its name.
    bare = [c.model_copy(update={"label": ""}) for c in JOBS.columns]
    nameless = snapshot([JOBS.model_copy(update={"columns": bare}), SHOPS], KNOWN.joins)
    for (s, _), name in zip(elapsed_refused()[:2], ("fee", "due_on"), strict=True):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(nameless, s, today_is=T)
        assert refused.value.params["column_label"] == name


def test_a_moment_reached_two_ways_is_refused_at_its_place():
    """A shop the job came from beside its own: which of the two, the join named says."""
    moved = JOBS.model_copy(
        update={"columns": [*JOBS.columns, column("from_id", "string", "identifier")]}
    )
    came = join("fix.jobs", "fix.shops", ("from_id", "shop_id"))
    known = snapshot([moved, SHOPS], [*KNOWN.joins, came.model_copy(update={"id": "came_from"})])
    since = when("since", "fix.shops")
    inner = {"latest_of": [LATE[1], {"earliest_of": [since, LATE[0]]}]}
    for start, end, at_ in (
        (since, LATE[1], "start"),
        (LATE[0], {"first_of": [LATE[1], since]}, "end.first_of.1"),
        (LATE[0], inner, "end.latest_of.1.earliest_of.0"),
    ):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, spec(figure(between(start, end, "day"))), today_is=T)
        assert refused.value.code == "path.ambiguous"
        assert refused.value.params["field"] == f"measures[0].expression.elapsed.{at_}"
    # The first job was opened on 1 July, nineteen days before the shop it came from.
    since["column"]["via"] = ["came_from"]
    asked = spec(figure(between(since, when("opened_at"), "day")), dimensions=BY_JOB)
    rows = {**ROWS, "fix.jobs": [(*r, "s2") for r in ROWS["fix.jobs"]]}
    assert dict(answered(asked, known, rows)[1])["j1"] == -19


@pytest.mark.parametrize("unit", ["hour", "minute", "second"])
def test_a_day_has_no_hours(unit):
    for start in ({"day": "2026-07-10"}, {"today": True}, when("since", "fix.shops")):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KNOWN, spec(figure(between(start, when("opened_at"), unit))), today_is=T)
        assert refused.value.code == "elapsed.only_days"


@pytest.mark.parametrize("text", ["logged", "noted"])
def test_the_hours_of_a_time_written_as_text_are_not_read(text):
    with pytest.raises(Unsupported) as unsupported:
        compile_plan(KNOWN, spec(figure(between(when("opened_at"), when(text)))), today_is=T)
    assert unsupported.value.params == {"field": "elapsed.text_time"}


def test_the_same_moment_in_other_words_is_the_same():
    """The day asked of is a day: from it to itself is nothing to count."""
    same = between({"today": True}, {"day": str(T)}, "day")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec(figure(same)), today_is=T)
    assert refused.value.code == "elapsed.same"


def test_the_answer_says_which_months_and_years_are_counted():
    """Those that are over by then: what is left of one is nowhere in the number."""
    for unit, words in (("day", "일 수"), ("month", "꽉 찬 달 수"), ("year", "꽉 찬 해 수")):
        planned = compile_plan(KNOWN, spec(figure(between(*LATE, unit))), today_is=T)
        [said] = [n.text for n in planned.notes if n.code == "expression.elapsed"]
        assert said.endswith(f"까지 {words}입니다."), said


# ---- the words it is written in ------------------------------------------------------


@pytest.mark.parametrize(
    ("moment", "why"),
    [
        ({}, "moment_kind"),
        ({**when("opened_at"), "today": True}, "moment_kind"),
        ({"first_of": [when("opened_at"), when("due_on")], "day": "2026-07-01"}, "moment_kind"),
        ({"first_of": [when("opened_at")]}, "moment_choice"),
    ],
)
def test_a_moment_is_one_thing_and_chosen_among_two_or_more(moment, why):
    with pytest.raises(ValidationError) as invalid:
        Moment.model_validate(moment)
    assert [e["type"] for e in invalid.value.errors()] == [why]


def test_a_moment_is_as_deep_and_as_wide_as_it_may_be():
    deep = when("opened_at")
    for _ in range(MOMENT_DEPTH):
        deep = {"latest_of": [deep, when("due_on")]}
    assert Moment.model_validate(deep).depth() == MOMENT_DEPTH
    with pytest.raises(ValidationError) as invalid:
        Moment.model_validate({"first_of": [deep, when("due_on")]})
    assert [e["type"] for e in invalid.value.errors()] == ["moment_depth"]
    wide = [when("opened_at")] * MOMENTS
    assert Moment.model_validate({"first_of": wide}).size() == MOMENTS + 1
    with pytest.raises(ValidationError):
        Moment.model_validate({"first_of": [*wide, when("opened_at")]})


def test_what_an_expression_holds_and_reads():
    done = {"first_of": [when("redone_at"), when("finished_at")]}
    e = Expression.model_validate(
        {"op": "+", "left": between(when("opened_at"), done), "right": {"number": 1}}
    )
    # The sum, the time between, its start, its end and the two chosen among, the number.
    assert e.size() == 7
    assert e.columns() == [("fix.jobs", n) for n in ("opened_at", "redone_at", "finished_at")]
    assert json.loads(e.model_dump_json(exclude_defaults=True)) == {
        "op": "+",
        "left": between(when("opened_at"), done),
        "right": {"number": 1.0},
    }
    bound = bound_expression(KNOWN, "fix.jobs", e, "x", "x")
    assert [c.name for c in columns_of(bound)] == ["opened_at", "redone_at", "finished_at"]


def test_the_day_asked_of_is_written_wherever_it_is_said():
    since = between(when("opened_at"), {"today": True}, "day")
    either = {"any_of": [compared(since, ">", 7), compared(since, "=", 7)]}
    written = spec(
        {**JOBS_COUNTED, "filters": [either]},
        figure({"op": "*", "left": since, "right": {"number": 2}}, "sum"),
        filters=[compared(since, ">", 1)],
    )
    dated = on_day(written, T).model_dump_json()
    assert '"today":true' not in dated and dated.count('"day":"2026-07-31"') == 4
    # The question's own words are kept as they were.
    assert written.model_dump_json().count('"today":true') == 4
    # Nothing said of today: the same spec, not another like it.
    plain = spec(JOBS_COUNTED, dimensions=BY_JOB)
    assert on_day(plain, T) is plain


def test_moments_alike_in_another_order():
    a, b = when("promised_at"), when("finished_at")
    of = lambda end, unit="day": canonical(  # noqa: E731
        Expression.model_validate(between(when("opened_at"), end, unit))
    )
    assert of({"latest_of": [a, b]}) == of({"latest_of": [b, a]})
    assert of({"latest_of": [a, b]}) != of({"earliest_of": [a, b]})
    assert of({"first_of": [a, b]}) != of({"first_of": [b, a]})
    assert of(a) != of(a, "hour") and of(a) != of(b)
    whole = [
        canonical(Expression.model_validate(between(when("opened_at"), a, unit, whole=True)))
        for unit in ("hour", "day", "month", "year")
    ]
    assert whole[0] != of(a, "hour") and whole[1] == of(a)
    # Of dates only whole ones are counted, said so or not; a year is no twelve months written.
    assert whole[2:] == [of(a, "month"), of(a, "year")] and whole[2] != whole[3] != of(a)
    assert of({"today": True}) != of({"day": "2026-07-31"}) != of({"day": "2026-07-30"})


def test_the_kind_of_its_number():
    for whole, kind, words in ((False, "double", "hours("), (True, "integer", "whole hours(")):
        told = Expression.model_validate(between(*LATE, "hour", whole=whole))
        bound = bound_expression(KNOWN, "fix.jobs", told, "x", "x")
        assert isinstance(bound, BoundElapsed) and kind_of(bound, "x") == (kind, 0)
        assert formula_text(bound).startswith(words)
    due = {"earliest_of": [when("due_on"), {"day": "2026-07-10"}]}
    paid = Expression.model_validate(between(due, when("paid_on"), "day"))
    day = bound_expression(KNOWN, "fix.jobs", paid, "x", "x")
    assert isinstance(day, BoundElapsed) and isinstance(day.start, BoundChosen)
    assert day.start.among[1] == BoundDay(date(2026, 7, 10))
    assert kind_of(day, "x") == ("integer", 0) and formula_text(day).startswith("days(")
    planned = compile_plan(KNOWN, spec(figure(between(*LATE, "day"), "sum")), today_is=T)
    assert "DATE_DIFF('DAY', CAST(" in planned.sql  # of the two days, never a time's hours
    for unit in ("month", "year"):
        for whole in (False, True):
            told = Expression.model_validate(between(*LATE, unit, whole=whole))
            bound = bound_expression(KNOWN, "fix.jobs", told, "x", "x")
            assert isinstance(bound, BoundElapsed) and bound.whole
            assert kind_of(bound, "x") == ("integer", 0)
            assert formula_text(bound).startswith(f"{unit}s(")
        planned = compile_plan(KNOWN, spec(figure(between(*LATE, unit), "sum")), today_is=T)
        assert f"DATE_DIFF('{unit.upper()}', CAST(" in planned.sql  # of the two dates too


@pytest.mark.parametrize("membership", [False, True])
def test_the_writer_is_shown_it_where_a_row_has_two_times(membership):
    told = text("query/intent/times")

    def shown(known) -> bool:
        """Whether it is said how to write one, and the tool takes one."""
        schema = intent.tool_spec(known, membership=membership)["toolSpec"]["inputSchema"]["json"]
        takes = "elapsed" in schema["$defs"]["Expression"]["properties"]
        assert takes == ("Moment" in schema["$defs"]) == (told in intent.system_for(known))
        if takes:  # but never the whole units a DATE_DIFF counts
            written = schema["$defs"]["ElapsedTime"]["properties"]
            assert set(written) == {"start", "end", "unit"}
            units = ["year", "month", "day", "hour", "minute", "second"]
            assert written["unit"]["enum"] == units and all(f"`{u}`" in told for u in units)
        else:  # a request as it was before there was one
            assert (
                schema == intent.tool_spec(membership=membership)["toolSpec"]["inputSchema"]["json"]
            )
            # (One date is enough for what is told of its parts: test_date_parts_told.)
            sent = intent.system_for(known).replace(text("query/intent/date-parts"), "")
            assert sent == intent.system()
        return takes

    def seen(name: str, *kinds: str, parent: str = "") -> TableKnowledge:
        times = [column(f"at_{i}", kind, "time") for i, kind in enumerate(kinds)]
        keys = [column(k, "string", "identifier") for k in (f"{name}_id", parent) if k]
        return table(f"fix.{name}", [*keys, *times], key_columns=[f"{name}_id"], key_verified=True)

    alone = seen("visit", "timestamp", parent="site_id")
    tied = [join("fix.visit", "fix.site", ("site_id", "site_id"))]
    assert not shown(snapshot([alone, seen("site")], tied))
    assert shown(snapshot([seen("visit", "timestamp", "date")]))
    assert shown(snapshot([seen("visit", "timestamp", "date"), seen("site")]))
    # A text column of the days of a visit is one too.
    assert shown(snapshot([seen("visit", "timestamp", "string")]))
    # One of the row's and one of the thing it is tied to; not where nothing ties them.
    assert shown(snapshot([alone, seen("site", "date")], tied))
    assert not shown(snapshot([alone, seen("site", "date")]))
    assert not shown(snapshot([seen("visit", parent="site_id"), seen("site", "date")], tied))


def test_a_reader_of_the_api_is_shown_all_of_it():
    known = QuerySpec.model_json_schema()["$defs"]
    assert {"ElapsedTime", "Moment"} <= set(known)
    assert "whole" in known["ElapsedTime"]["properties"]
