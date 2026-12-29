"""The day a question is asked of, counted from by the calendar (definition table moment.counted):
the first of its week, month, quarter or year, and so many months from there. Each day by hand, and
as the interpreter and the compiled SQL have it on a small set of rows, for days asked on at the
ends of months and in a leap year. Two that count to different days are never taken for one: not
where definitions are placed, nor where two readings are compared. Synthetic data."""

from datetime import date, datetime, timedelta
from itertools import combinations

import pytest
from oracle import engine, interpreter
from oracle.engine import differ
from pydantic import ValidationError
from test_query_semantics import column, snapshot, table

from core.query.plan.held import canonical
from core.query.same_figures import conditions_alike
from core.query.spec import MONTHS_COUNTED, ConditionTree, Expression, Moment, QuerySpec, on_day

CHORES = table(
    "home.chores",
    [
        column("chore_id", "string", "identifier"),
        column("begun_on", "date", "time"),
        column("done_at", "timestamp", "time"),
        column("noted", "string", "time", values=["2026-05-04"]),
    ],
    key_columns=["chore_id"],
    key_verified=True,
)
KNOWN = snapshot([CHORES], [])
FIRSTS = (None, "week", "month", "quarter", "year")
MONTHS = (-24, -13, -12, -3, -2, -1, 0, 1, 3)


def counted(first: str | None = None, months: int = 0) -> Moment:
    return Moment.model_validate({"today": True, "first_of_its": first, "months": months})


def since(moment: Moment, column: str = "begun_on", unit: str = "day") -> dict:
    """How long after a moment a chore's own date is."""
    end = {"column": {"table": "home.chores", "column": column}}
    return {"elapsed": {"start": moment.model_dump(mode="json"), "end": end, "unit": unit}}


@pytest.mark.parametrize(
    ("asked_on", "first", "months", "day"),
    [
        # A Sunday, the last day of a month and of its week.
        ("2026-05-31", None, 0, "2026-05-31"),
        ("2026-05-31", None, -1, "2026-04-30"),
        ("2026-05-31", None, -3, "2026-02-28"),
        ("2026-05-31", None, 1, "2026-06-30"),
        ("2026-05-31", None, -12, "2025-05-31"),
        ("2026-05-31", "week", 0, "2026-05-25"),
        ("2026-05-31", "month", 0, "2026-05-01"),
        ("2026-05-31", "month", -3, "2026-02-01"),
        ("2026-05-31", "month", 1, "2026-06-01"),
        ("2026-05-31", "quarter", 0, "2026-04-01"),
        ("2026-05-31", "quarter", -3, "2026-01-01"),
        ("2026-05-31", "quarter", 3, "2026-07-01"),
        ("2026-05-31", "year", 0, "2026-01-01"),
        ("2026-05-31", "year", -12, "2025-01-01"),
        # A Monday is the first of its week.
        ("2026-06-01", "week", 0, "2026-06-01"),
        ("2026-06-01", "week", -1, "2026-05-01"),
        # A day only a leap year has.
        ("2028-02-29", None, -12, "2027-02-28"),
        ("2028-02-29", None, -48, "2024-02-29"),
        ("2028-02-29", None, 12, "2029-02-28"),
        # Back over the turn of the year.
        ("2026-01-15", None, -1, "2025-12-15"),
        ("2026-01-15", "week", 0, "2026-01-12"),
        ("2026-01-15", "month", -1, "2025-12-01"),
        ("2026-01-15", "quarter", -3, "2025-10-01"),
        ("2026-12-31", "quarter", 0, "2026-10-01"),
    ],
)
def test_the_day_counted_to_from_the_one_asked_on(asked_on, first, months, day):
    asked = date.fromisoformat(asked_on)
    assert counted(first, months).day_on(asked) == date.fromisoformat(day)
    assert on_day(counted(first, months), asked) == Moment(day=date.fromisoformat(day))


def test_a_day_past_the_calendar_s_ends_is_its_end():
    """A definition is bound with the last day there is, whatever it is counted to from there."""
    assert counted("month", MONTHS_COUNTED).day_on(date.max) == date.max
    assert counted(None, 1).day_on(date.max) == date.max
    assert counted("year", -1).day_on(date.min) == date.min
    assert counted("week").day_on(date.min) == date.min


def test_a_day_is_counted_to_from_the_one_asked_on_alone():
    other = [{"day": "2026-05-31"}, {"column": {"table": "home.chores", "column": "begun_on"}}]
    for one in other:
        for told in ({"months": -1}, {"first_of_its": "month"}):
            with pytest.raises(ValidationError, match="counted to from today"):
                Moment.model_validate(one | told)
    for far in (MONTHS_COUNTED + 1, -MONTHS_COUNTED - 1):
        with pytest.raises(ValidationError):
            counted(None, far)
    # What does not count says nothing of it, as before it could.
    assert Moment(today=True).model_dump() == {"today": True}
    assert Moment(day=date(2026, 5, 31)).day_on(date(2026, 7, 1)) == date(2026, 5, 31)
    own = Moment.model_validate(other[1])
    assert own.day_on(date(2026, 7, 1)) is None


ASKED_ON = ("2026-09-27", "2026-05-31", "2026-06-01", "2028-02-29", "2027-01-01", "2026-12-31")


def rows_about(asked_on: date) -> dict[str, list[tuple]]:
    """A chore of each of the days counted to, one of the day before each and one of no day."""
    days = {counted(first, months).day_on(asked_on) for first in FIRSTS for months in MONTHS}
    days |= {day - timedelta(days=1) for day in days}
    held = [
        (f"c{n}", day, datetime(day.year, day.month, day.day, n % 24, 5), day.isoformat())
        for n, day in enumerate(sorted(days))
    ]
    return {"home.chores": [*held, ("none", None, None, None)]}


@pytest.mark.parametrize("asked_on", ASKED_ON)
@pytest.mark.parametrize("column", ["begun_on", "done_at", "noted"])
def test_the_compiled_day_is_the_one_the_definition_says(asked_on, column, monkeypatch):
    asked = date.fromisoformat(asked_on)
    monkeypatch.setattr(engine, "TODAY", asked)
    monkeypatch.setattr(interpreter, "TODAY", asked)
    rows = rows_about(asked)
    by_chore = [{"table": "home.chores", "column": "chore_id", "label": "chore"}]
    for first in FIRSTS:
        for unit in ("day", "month"):
            figures = [
                {
                    "table": "home.chores",
                    "aggregation": "max",
                    "label": f"m{n}",
                    "expression": since(counted(first, months), column, unit),
                }
                for n, months in enumerate(MONTHS)
            ]
            asked_for = {"answerable": True, "measures": figures, "dimensions": by_chore}
            out = differ(KNOWN, QuerySpec.model_validate(asked_for), rows)
            assert out.kind == "match", (first, unit, out.kind, out.detail, out.refusal)
            assert len(out.actual) == len(rows["home.chores"])


DIFFERENT = [(first, months) for first in FIRSTS for months in MONTHS]


def later(first: str | None, months: int, days: int = 0) -> ConditionTree:
    """Of a chore begun `days` or more after the day counted to."""
    expression = Expression.model_validate(since(counted(first, months)))
    return ConditionTree.model_validate(
        {"compared": {"expression": expression.model_dump(), "op": ">=", "value": days}}
    )


def test_two_days_counted_to_differently_are_two():
    """The first of a quarter is on many days the first of its year too, and on others the first
    of its month: neither is ever the other for that."""
    held = {each: later(*each) for each in DIFFERENT}
    assert len({canonical(tree) for tree in held.values()}) == len(DIFFERENT)
    for one, other in combinations(DIFFERENT, 2):
        assert not conditions_alike(held[one], held[other]), (one, other)
    for each in DIFFERENT:
        assert conditions_alike(held[each], later(*each))
    # A day and a day more from the first of the month is today on one day of the month alone.
    assert not conditions_alike(later("month", 0, 1), later(None, 0))
