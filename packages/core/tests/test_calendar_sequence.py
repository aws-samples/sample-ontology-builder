"""A calendar's buckets past Trino's sequence() bound (10,000 entries) laid in runs, each
within it, as many as one sequence would lay (2026-10-20: five definition pairs failed
on Athena, a calendar of decades of days)."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
from sqlglot import exp

from core.query.plan.lower_calendar import SEQUENCE_MOST, _sequence
from core.query.plan.lower_values import _day_literal
from core.query.plan.periods import shifted_bucket

sys.path.insert(0, str(Path(__file__).parent))
from trino_duckdb import to_duckdb

CASES = [
    ("day", date(2026, 1, 1), date(2026, 1, 1)),
    ("day", date(2026, 1, 1), date(2026, 3, 1)),
    ("day", date(1990, 1, 1), date(2026, 7, 3)),  # 13,334 days
    ("day", date(1900, 1, 1), date(1927, 5, 19)),  # exactly 10,000
    ("day", date(1900, 1, 1), date(1927, 5, 20)),  # one past
    ("week", date(1800, 1, 6), date(2026, 6, 29)),  # 11,815 weeks
    ("month", date(1, 1, 1), date(2026, 6, 1)),  # 24,306 months
    ("year", date(2000, 1, 1), date(2026, 1, 1)),
]


def _buckets(grain: str, low: date, high: date) -> list[date]:
    out = [low]
    while True:
        try:
            after = shifted_bucket(out[-1], grain, 1)
        except OverflowError, ValueError:  # past the last day a date holds
            return out
        if after > high:
            return out
        out.append(after)


def _laid(series: exp.Expr, **days: date) -> list[date]:
    db = duckdb.connect()
    values = ", ".join(f"DATE '{d}' AS {name}" for name, d in days.items())
    sql = f"SELECT {series.sql('trino')}" + (f" FROM (SELECT {values}) AS r" if days else "")
    [(laid,)] = db.sql(to_duckdb(sql)).fetchall()
    return [d.date() if hasattr(d, "date") else d for d in laid]


@pytest.mark.parametrize(("grain", "low", "high"), CASES)
def test_days_known_when_compiled_are_laid_in_runs_within_the_bound(grain, low, high):
    series = _sequence(
        SimpleNamespace(grain=grain),  # type: ignore[arg-type]
        _day_literal(low),
        _day_literal(high),
    )
    runs = list(series.find_all(exp.GenerateSeries))
    expected = _buckets(grain, low, high)
    assert len(runs) == -(-len(expected) // SEQUENCE_MOST)
    assert _laid(series) == expected


@pytest.mark.parametrize(("grain", "low", "high"), CASES)
def test_days_the_rows_say_are_laid_in_runs_counted_by_the_query(grain, low, high):
    series = _sequence(
        SimpleNamespace(grain=grain),  # type: ignore[arg-type]
        exp.column("lo", "r"),
        exp.column("hi", "r"),
    )
    assert _laid(series, lo=low, hi=high) == _buckets(grain, low, high)


def test_one_sequence_past_the_bound_fails_as_on_trino():
    over = "SELECT sequence(DATE '1990-01-01', DATE '2026-07-03', INTERVAL '1' DAY)"
    with pytest.raises(duckdb.InvalidInputException, match="10000 entries"):
        duckdb.connect().sql(to_duckdb(over)).fetchall()


def _within(seconds: int):
    """Fails the test, not the run, when the call does not return in `seconds`."""
    import signal

    def timed_out(*_):
        raise TimeoutError(f"no return in {seconds}s")

    signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(seconds)


@pytest.mark.parametrize(
    ("grain", "low"),
    [("year", date(2000, 1, 1)), ("day", date(9990, 1, 1)), ("month", date(9000, 1, 1))],
)
def test_a_calendar_ending_on_the_last_day_a_date_holds_ends(grain, low):
    """9999-12-31 is a common partition sentinel: the run after it, held at date.max,
    never passed it (review 2026-10-22, F30)."""
    _within(10)
    try:
        series = _sequence(
            SimpleNamespace(grain=grain),  # type: ignore[arg-type]
            _day_literal(low),
            _day_literal(date.max),
        )
    finally:
        import signal

        signal.alarm(0)
    assert _laid(series) == _buckets(grain, low, date.max)


def test_a_calendar_of_more_runs_than_written_out_is_counted_by_the_query():
    """Days known when compiled but too many runs to write out (centuries of days) are
    laid as the rows' runs are: counted by the query, not thousands of literals."""
    from core.query.plan.lower_calendar import RUNS_WRITTEN

    low, high = date(1000, 1, 1), date.max
    series = _sequence(
        SimpleNamespace(grain="day"),  # type: ignore[arg-type]
        _day_literal(low),
        _day_literal(high),
    )
    assert len(list(series.find_all(exp.GenerateSeries))) <= RUNS_WRITTEN
    assert "transform" in series.sql("trino").lower()
