"""A calendar's key named in several roles, and a line's key made of two columns.

2026-10-27 (a star schema copied to a warehouse): a calendar keyed by days written as a
number (20130101) was joined by none of the facts naming it, each in a role of its own
(the day a row was placed, sent, due): days were no key candidates at all. And a table
of what each line of a document is tagged with named its line by the document's number
and the line's number within it, both named alike: no composite was formed between two
large tables. Synthetic tables of those shapes, run offline in DuckDB (linkbench's
emulation)."""

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
import linkbench

from core.analysis import link
from core.analysis.link_columns import candidate_columns, day_keys
from core.analysis.profile import ColumnProfile, ValueCount

DAYS = 1500


def _day(offset: str) -> str:
    """Days from the calendar's first, as a number (20200101)."""
    return f"CAST(strftime(DATE '2020-01-01' + CAST({offset} AS INTEGER), '%Y%m%d') AS INTEGER)"


def schema() -> duckdb.DuckDBPyConnection:
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        f"CREATE TABLE tpch.calendar AS SELECT {_day('i')} AS day_key, "
        "2020 + CAST(i / 365 AS INTEGER) AS fiscal_year, "
        f"strftime(DATE '2020-01-01' + CAST(i AS INTEGER), '%A') AS weekday_name "
        f"FROM range(0, {DAYS}) t(i)"
    )
    # Each parcel placed one day, sent a few days later, due a week after.
    db.execute(
        "CREATE TABLE tpch.parcel AS SELECT 'PC' || lpad(CAST(i AS VARCHAR), 6, '0') AS parcel_no, "
        f"{_day('(i * 7) % 1400')} AS placed_day_key, "
        f"{_day('(i * 7) % 1400 + 1 + i % 5')} AS sent_day_key, "
        f"{_day('(i * 7) % 1400 + 7')} AS due_day_key, "
        "CAST(i % 997 AS DOUBLE) * 1.5 AS amount FROM range(1, 9001) t(i)"
    )
    # Another fact names the calendar by its key's own name.
    db.execute(
        f"CREATE TABLE tpch.reading AS SELECT {_day('(i * 13) % 1450')} AS day_key, "
        "i % 40 AS meter, CAST(i % 101 AS DOUBLE) AS level FROM range(1, 6001) t(i)"
    )
    # One row a day, its day named for what it is, not the calendar's key: no reference.
    db.execute(
        f"CREATE TABLE tpch.daily_total AS SELECT {_day('i')} AS logged_on, "
        "CAST(i % 300 AS DOUBLE) AS total FROM range(0, 1450) t(i)"
    )
    # Documents of one to four lines each, each line tagged once or twice: both tables
    # larger than a reference table (link_dictionaries.DICTIONARY_MAX_ROWS).
    db.execute(
        "CREATE TABLE tpch.invoice_line AS "
        "SELECT 'IV' || lpad(CAST(d AS VARCHAR), 6, '0') AS invoice_no, n AS line_no, "
        "CAST((d * 31 + n) % 500 AS DOUBLE) AS line_amount "
        "FROM range(1, 12001) a(d), range(1, 5) b(n) WHERE n <= 1 + d % 4"
    )
    db.execute(
        "CREATE TABLE tpch.line_tag AS SELECT invoice_no, line_no, 1 + t AS tag_id "
        "FROM tpch.invoice_line, range(0, 2) c(t) "
        "WHERE t = 0 OR (CAST(substr(invoice_no, 3) AS INTEGER) + line_no) % 3 = 0"
    )
    return db


def _joins(result: link.LinkResult) -> set[tuple[str, tuple[tuple[str, str], ...], str]]:
    return {
        (
            r.child_table.split(".")[1],
            tuple((p.child, p.parent) for p in r.pairs),
            r.parent_table.split(".")[1],
        )
        for r in result.relationships
        if r.status == "join"
    }


def test_each_role_naming_a_calendar_key_joins_it_and_days_alike_join_nothing():
    db = schema()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins = _joins(result)
    # One join per role, the same calendar row read in each.
    for role in ("placed_day_key", "sent_day_key", "due_day_key"):
        assert ("parcel", ((role, "day_key"),), "calendar") in joins
    assert ("reading", (("day_key", "day_key"),), "calendar") in joins
    # Days held alike, by a name pointing at nothing: no join, either way.
    assert not any("daily_total" in (child, parent) for child, _, parent in joins)
    # Nor two roles of one key to each other.
    assert not any(child == parent == "parcel" for child, _, parent in joins)


def test_a_line_named_by_its_document_number_and_line_number_joins_the_line():
    db = schema()
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    joins = _joins(result)
    assert (
        "line_tag",
        (("invoice_no", "invoice_no"), ("line_no", "line_no")),
        "invoice_line",
    ) in joins
    # The other way the tags repeat: no parent.
    assert not any(child == "invoice_line" and parent == "line_tag" for child, _, parent in joins)


def _profile(type_: str, values: list[str]) -> ColumnProfile:
    return ColumnProfile(
        name="c",
        type=type_,
        non_null=len(values),
        distinct=len(values),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


def test_days_written_as_a_number_are_day_keys_and_dates_written_as_dates_are_not():
    assert day_keys(_profile("int", ["20200101", "20200102", "20231231"]))
    assert day_keys(_profile("string", ["20200101", "20200102", "20231231"]))
    # Dates written as dates, a timestamp, numbers no calendar has: none.
    assert not day_keys(_profile("string", ["2020-01-01", "2020-01-02"]))
    assert not day_keys(_profile("timestamp", ["20200101", "20200102"]))
    assert not day_keys(_profile("int", ["20201301", "20201399", "12345678"]))
    assert not day_keys(_profile("int", ["1", "2", "3"]))


def test_a_date_written_as_a_date_is_still_no_candidate():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.t AS SELECT CAST(DATE '2020-01-01' + CAST(i AS INTEGER) AS VARCHAR) "
        f"AS happened_on, {_day('i')} AS day_key FROM range(0, 400) t(i)"
    )
    names = {c.name: c.days for c in candidate_columns(linkbench.profiles(db))}
    assert "happened_on" not in names
    assert names["day_key"] is True


def test_codes_and_counts_held_alike_by_two_large_tables_are_no_line_key():
    # A model's code and a level from 0, both held by two large tables: shared by chance,
    # named for what they hold, not as a document and its row's number. Nothing measured.
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    for table, step in (("unit_a", 7), ("unit_b", 11)):
        db.execute(
            f"CREATE TABLE tpch.{table} AS SELECT 'M' || lpad(CAST(i % 300 AS VARCHAR), 4, '0') "
            f"AS model_code_text, (i * {step}) % 101 AS charge_level, "
            f"CAST(i AS DOUBLE) AS reading FROM range(1, 25001) t(i)"
        )
    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))
    assert not [r for r in result.relationships if len(r.pairs) > 1]
