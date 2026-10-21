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
    while shifted_bucket(out[-1], grain, 1) <= high:
        out.append(shifted_bucket(out[-1], grain, 1))
    return out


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
