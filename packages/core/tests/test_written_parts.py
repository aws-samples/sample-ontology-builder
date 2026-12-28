"""The parts of a date in the SQL a calculation is written as (core.query.written_parts): each is
the column a spec has for it, and what is read gives the rows and the figures the same SQL gives
where the engine runs it. What no hour, day or month can be is told back, and what no part says
is not computed. The world is a pottery: its kilns, and each firing of one."""

from datetime import date, datetime

import pytest
from test_query_semantics import _plain, _ran, column, join, loaded, run, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge.json_columns import with_field_columns
from core.query.spec import ColumnRef, Condition, ConditionTree, Dimension, Measure, QuerySpec
from core.query.written_sql import Limit, NotComputed, NotRead, Reader

FIRINGS = table(
    "pottery.firings",
    [
        column("firing_id", "string", "identifier"),
        column("kiln_id", "string", "identifier"),
        column("lit_at", "timestamp", "time"),
        column("due_at", "timestamp", "time"),
        column("planned_on", "date", "time"),
        column("cooled_at", "string", "time", values=["2026-05-01T10:00:00"]),
        column("packed_on", "string", "time", values=["20260501"]),
        column("sent_at", "string", "time", values=["2026-05-01T10:00:00+09:00"]),
        column("book_month", "string", "attribute", values=["2026-05"]),
        column("jars", "bigint", "measure"),
    ],
    key_columns=["firing_id"],
    key_verified=True,
)
KILNS = table(
    "pottery.kilns",
    [
        column("kiln_id", "string", "identifier"),
        column("built_on", "date", "time"),
        column("size", "double", "measure"),
    ],
    role="dimension",
    key_columns=["kiln_id"],
    key_verified=True,
)
OF = join("pottery.firings", "pottery.kilns", ("kiln_id", "kiln_id"))
POTTERY = snapshot([FIRINGS, KILNS], [OF])


def firing(n: int, kiln: str, lit: str | None, due: str | None, jars: int | None) -> tuple:
    """A firing lit and due at two times; its other dates are written of the first of them."""
    at = datetime.fromisoformat(lit) if lit else None
    return (
        f"f{n}",
        kiln,
        at,
        datetime.fromisoformat(due) if due else None,
        at.date() if at else None,
        at.isoformat() if at else None,
        f"{at:%Y%m%d}" if at else None,
        f"{at.isoformat()}+09:00" if at else None,
        due[:7] if due else None,
        jars,
    )


ROWS = {
    "pottery.firings": [
        firing(1, "k1", "2026-05-01T00:00:00", "2026-05-20T10:00:00", 5),
        firing(2, "k1", "2026-05-01T05:59:59", "2026-04-30T23:00:00", 7),
        firing(3, "k1", "2026-05-31T06:00:00", "2026-06-01T00:00:00", 0),
        firing(4, "k1", "2026-05-31T22:00:30", "2025-05-31T22:00:00", 3),
        firing(5, "k2", "2026-06-11T21:59:59", "2026-06-11T07:00:00", 10),
        firing(6, "k2", "2026-06-21T23:59:30", "2026-03-21T12:30:00", None),
        firing(7, "k2", "2026-02-28T12:30:00", None, 12),
        firing(8, "k3", "2025-12-31T09:15:00", "2026-01-01T09:15:00", 9),
        firing(9, "k3", "2026-01-01T07:00:00", "2026-01-31T08:00:00", 4),
        firing(10, "k3", None, "2026-05-05T05:05:00", 23),
        firing(11, "k3", None, None, 2),
        firing(12, "k3", "2024-02-29T17:30:00", "2024-12-31T17:29:59", 17),
    ],
    "pottery.kilns": [
        ("k1", date(2019, 5, 31), 1.0),
        ("k2", date(2021, 6, 1), 2.0),
        ("k3", None, 3.0),
        ("k4", date(2020, 5, 2), 4.0),
    ],
}
FROM_ALL = "FROM pottery.firings LEFT JOIN pottery.kilns ON firings.kiln_id = kilns.kiln_id"
LIT, DUE = "firings.lit_at", "firings.due_at"


def raw(sql: str) -> list[tuple]:
    return [tuple(_plain(v) for v in r) for r in _ran(loaded(POTTERY, ROWS), sql)]


def each(**measure) -> dict:
    """A measure of each firing, by its id."""
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="pottery.firings", label="n", **measure)],
        dimensions=[Dimension(table="pottery.firings", column="firing_id", label="firing")],
    )
    return dict(run(POTTERY, spec, ROWS))


def kept(sql: str) -> set[str]:
    """The firings a condition read from `sql` keeps."""
    counted = each(aggregation="count", filters=[Reader(POTTERY).rows(sql)])
    return {firing for firing, n in counted.items() if n}


def as_run(sql: str) -> set[str]:
    """Those the same SQL keeps."""
    return {r[0] for r in raw(f"SELECT firings.firing_id {FROM_ALL} WHERE {sql}")}


# ---- which rows ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        # The hour, over midnight and within a day.
        f"HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6",
        f"HOUR({LIT}) BETWEEN 7 AND 21",
        f"HOUR({LIT}) >= 7 AND HOUR({LIT}) <= 21",
        f"HOUR({LIT}) >= 9 AND HOUR({LIT}) < 24",
        f"EXTRACT(HOUR FROM {LIT}) = 23",
        f"HOUR({LIT}) IN (0, 23)",
        f"22 <= HOUR({LIT})",
        f"NOT (HOUR({LIT}) >= 7)",
        f"HOUR(CAST({LIT} AS TIMESTAMP)) = 12",
        # Its minute.
        f"DATE_FORMAT({LIT}, '%H:%i') >= '22:00'",
        f"DATE_FORMAT({LIT}, '%H:%i') BETWEEN '09:15' AND '17:30'",
        f"DATE_FORMAT({LIT}, '%H:%i') = '12:30'",
        f"DATE_FORMAT({LIT}, '%H') = '23'",
        f"DATE_FORMAT({LIT}, '%H:%i:%s') >= '22:00:00'",
        f"CAST({LIT} AS TIME) >= TIME '22:00' OR CAST({LIT} AS TIME) < TIME '06:00:00'",
        f"CAST({LIT} AS TIME) <= TIME '21:59:59'",
        # The day.
        f"DAY({LIT}) = 1",
        f"DAY({LIT}) IN (1, 11, 21)",
        f"DAY_OF_MONTH({LIT}) > 28",
        f"EXTRACT(DAY FROM DATE({LIT})) = 31",
        f"DAY({LIT}) IN (1)",
        f"DATE_FORMAT({LIT}, '%d') = '01'",
        f"DATE({LIT}) = LAST_DAY_OF_MONTH({LIT})",
        f"LAST_DAY_OF_MONTH({LIT}) = CAST({LIT} AS DATE)",
        "firings.planned_on = LAST_DAY_OF_MONTH(firings.planned_on)",
        "DATE_DIFF('day', firings.planned_on, LAST_DAY_OF_MONTH(firings.planned_on)) BETWEEN 1 "
        "AND 19",
        f"DATE({LIT}) = DATE_TRUNC('month', {LIT})",
        "firings.planned_on = DATE_TRUNC('month', firings.planned_on)",
        f"DATE_TRUNC('month', DATE({LIT})) = DATE({LIT})",
        f"DATE({LIT}) = DATE_TRUNC('year', {LIT})",
        f"DAY_OF_WEEK({LIT}) BETWEEN 1 AND 5",
        f"DOW({LIT}) IN (6, 7)",
        f"DAY_OF_WEEK({LIT}) >= 6",
        # The month, the quarter and the year.
        f"MONTH({LIT}) IN (5, 6)",
        f"QUARTER({LIT}) = 2",
        f"YEAR({LIT}) = 2026",
        f"YEAR({LIT}) = 2026 AND MONTH({LIT}) = 5",
        f"DATE_FORMAT({LIT}, '%Y-%m') = '2026-05'",
        f"DATE_FORMAT({LIT}, '%Y%m') = '202605'",
        f"DATE_FORMAT({LIT}, '%Y-%m-%d') = '2026-05-31'",
        f"DATE_FORMAT({LIT}, '%Y') = '2025'",
        f"DATE_TRUNC('month', {LIT}) = DATE '2026-05-01'",
        f"DATE_TRUNC('month', DATE({LIT})) >= DATE '2026-05-01'",
        f"DATE_TRUNC('month', {LIT}) IN (DATE '2026-05-01', DATE '2025-12-01')",
        f"DATE_TRUNC('month', {LIT}) BETWEEN DATE '2026-01-01' AND DATE '2026-05-01'",
        f"DATE_TRUNC('year', {LIT}) = TIMESTAMP '2026-01-01 00:00:00'",
        # Of two dates.
        f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('month', {DUE})",
        f"DATE_TRUNC('month', {LIT}) <> DATE_TRUNC('month', {DUE})",
        f"DATE_TRUNC('month', {LIT}) > DATE_TRUNC('month', {DUE})",
        f"DATE_TRUNC('month', DATE({DUE})) <= DATE_TRUNC('month', firings.planned_on)",
        f"DATE_TRUNC('year', {LIT}) = DATE_TRUNC('year', {DUE})",
        f"DATE_TRUNC('quarter', {LIT}) = DATE_TRUNC('quarter', {DUE})",
        f"DATE_TRUNC('quarter', {LIT}) <> DATE_TRUNC('quarter', {DUE})",
        f"DATE_FORMAT({LIT}, '%Y-%m') = DATE_FORMAT({DUE}, '%Y-%m')",
        f"DATE_FORMAT({LIT}, '%Y-%m') = firings.book_month",
        f"firings.book_month < DATE_FORMAT({LIT}, '%Y-%m')",
        f"HOUR({LIT}) > HOUR({DUE})",
        f"YEAR({LIT}) = YEAR({DUE}) AND MONTH({LIT}) = MONTH({DUE})",
        f"DATE_FORMAT({LIT}, '%H:%i') < DATE_FORMAT({DUE}, '%H:%i')",
        f"DAY_OF_WEEK({LIT}) = DAY_OF_WEEK({DUE})",
        # Beside what is no date, and in a number of a row.
        f"HOUR({LIT}) = firings.jars",
        f"HOUR({LIT}) - HOUR({DUE}) >= 10",
        f"HOUR({LIT}) * 60 > 600",
        f"DAY({LIT}) = 1 AND firings.jars > 5",
        f"HOUR({LIT}) IN (firings.jars, 6)",
        "YEAR(kilns.built_on) < 2020",
        f"YEAR({LIT}) - YEAR(kilns.built_on) >= 6",
        f"HOUR({LIT}) IS NOT NULL",
        f"HOUR({LIT}) IS NULL AND firings.jars > 20",
    ],
)
def test_the_rows_of_a_part_of_a_date_are_those_the_sql_keeps(sql):
    found = as_run(sql)
    assert found and found != {f"f{n}" for n in range(1, 13)}, "it tells the rows apart"
    assert kept(sql) == found


@pytest.mark.parametrize(
    ("sql", "same"),
    [
        # Functions of the engine that DuckDB has by another name, or counts otherwise.
        (f"FORMAT_DATETIME({LIT}, 'HH:mm') < '06:00'", f"DATE_FORMAT({LIT}, '%H:%i') < '06:00'"),
        (f"FORMAT_DATETIME({LIT}, 'yyyy-MM') > '2026-05'", f"{LIT} >= DATE '2026-06-01'"),
        (f"EXTRACT(DOW FROM {LIT}) = 7", f"DAY_OF_WEEK({LIT}) = 7"),
        # A time or a day kept as text, as it is and as a cast or a form reads it.
        ("HOUR(firings.cooled_at) >= 22", f"HOUR({LIT}) >= 22"),
        ("HOUR(CAST(firings.cooled_at AS TIMESTAMP)) >= 22", f"HOUR({LIT}) >= 22"),
        ("HOUR(FROM_ISO8601_TIMESTAMP(firings.cooled_at)) < 6", f"HOUR({LIT}) < 6"),
        (
            "HOUR(DATE_PARSE(firings.cooled_at, '%Y-%m-%dT%H:%i:%s')) IN (12, 21)",
            f"HOUR({LIT}) IN (12, 21)",
        ),
        ("DAY(CAST(firings.cooled_at AS DATE)) = 31", f"DAY({LIT}) = 31"),
        ("DAY(DATE_PARSE(firings.packed_on, '%Y%m%d')) = 1", f"DAY({LIT}) = 1"),
        ("DAY(firings.packed_on) = 1", f"DAY({LIT}) = 1"),
        (
            "DATE_TRUNC('month', DATE_PARSE(firings.packed_on, '%Y%m%d')) "
            f"= DATE_TRUNC('month', {DUE})",
            f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('month', {DUE})",
        ),
        # The day of a time that says its zone is as its rows write it.
        ("DAY(firings.sent_at) = 1", f"DAY({LIT}) = 1"),
        # Each hour before 24 there is, and a month by itself.
        (f"HOUR({LIT}) < 24", f"{LIT} IS NOT NULL"),
        (f"DATE_FORMAT({LIT}, '%H:%i') < '24:00'", f"{LIT} IS NOT NULL"),
        (f"DATE_TRUNC('month', {LIT}) = '2026-05'", f"DATE_FORMAT({LIT}, '%Y-%m') = '2026-05'"),
        (f"MONTH({LIT}) = '05'", f"MONTH({LIT}) = 5"),
    ],
)
def test_a_part_written_another_way_is_the_same_part(sql, same):
    found = as_run(same)
    assert found and kept(sql) == found


@pytest.mark.parametrize(
    "sql",
    [
        f"HOUR({LIT}) NOT BETWEEN 7 AND 21",
        f"DAY({LIT}) <> 1",
        f"DAY({LIT}) NOT IN (1, 11, 21)",
        f"DAY({LIT}) NOT IN (1)",
        f"NOT (HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6)",
        f"DATE({LIT}) <> LAST_DAY_OF_MONTH({LIT})",
        f"DATE({LIT}) <> DATE_TRUNC('month', {LIT})",
        f"DATE({LIT}) <> DATE_TRUNC('year', {LIT})",
        f"DATE_TRUNC('quarter', {LIT}) NOT IN (DATE_TRUNC('quarter', {DUE}))",
    ],
)
def test_what_is_not_so_of_a_part_keeps_the_rows_of_no_time(sql):
    """As it does of any column: nothing says it of them."""
    dated = f"{LIT} IS NULL" if DUE not in sql else f"({LIT} IS NULL OR {DUE} IS NULL)"
    assert kept(sql) == as_run(f"({sql}) OR {dated}")


def test_a_part_is_the_column_a_spec_has_for_it():
    """By its table, and by the relation the words choose where that is a name of their own."""
    reader = Reader(POTTERY)
    where = reader.rows(f"HOUR({LIT}) >= 22")
    assert isinstance(where, Condition)
    assert (where.table, where.column) == ("pottery.firings", "lit_at.hour_of_day")
    assert (where.op, where.value) == (">=", "22")
    known = reader.known(ColumnRef(table=where.table, column=where.column))
    assert (known.name, known.type) == ("lit_at.hour_of_day", "bigint")
    # One name there may be, and what is written by itself is a column of the catalog.
    for sql in (f"HOUR({LIT})", f"DATE_TRUNC('month', {LIT})"):
        with pytest.raises(NotRead, match="more than a column"):
            Reader(POTTERY).column(sql)


# ---- numbers and figures ---------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        f"HOUR({LIT}) * 60 + 5",
        f"DAY({LIT}) / 2",
        f"CASE WHEN HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6 THEN 1.5 ELSE 1 END",
        f"CASE WHEN DAY_OF_WEEK({LIT}) >= 6 THEN firings.jars * 2 ELSE firings.jars END",
        f"CASE DAY_OF_WEEK({LIT}) WHEN 6 THEN 1.5 WHEN 7 THEN 2 ELSE 1 END",
        f"(YEAR({LIT}) - YEAR({DUE})) * 12 + MONTH({LIT}) - MONTH({DUE})",
        f"CAST(DAY({LIT}) AS DOUBLE) - 0.5",
        f"COALESCE(HOUR({LIT}), 0)",
        f"LEAST(HOUR({LIT}), 12)",
    ],
)
def test_a_number_made_of_a_part_is_what_the_sql_gives(sql):
    figure = Reader(POTTERY).number(sql)
    expected = dict(raw(f"SELECT firings.firing_id, CAST({sql} AS DOUBLE) {FROM_ALL}"))
    assert each(aggregation="avg", expression=figure) == pytest.approx(expected)


@pytest.mark.parametrize(
    "sql",
    [
        f"COUNT(DISTINCT DATE({LIT}))",
        f"COUNT(DISTINCT CAST({LIT} AS DATE))",
        "COUNT(DISTINCT firings.planned_on)",
        f"COUNT(DISTINCT DATE_TRUNC('day', {LIT}))",
        f"COUNT(DISTINCT DATE_TRUNC('month', {LIT}))",
        f"COUNT(DISTINCT DATE_FORMAT({LIT}, '%Y-%m'))",
        f"COUNT(DISTINCT HOUR({LIT}))",
        f"COUNT(DISTINCT DATE({LIT})) FILTER (WHERE HOUR({LIT}) < 12)",
        f"AVG(HOUR({LIT}))",
        f"MAX(DAY({LIT}))",
        f"MIN(YEAR({LIT}))",
        f"SUM(firings.jars) FILTER (WHERE DAY({LIT}) IN (1, 11, 21))",
        f"SUM(CASE WHEN HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6 THEN firings.jars ELSE 0 END)",
        f"AVG(CASE WHEN HOUR({LIT}) < 12 THEN 1 ELSE 0 END)",
        f"COUNT(CASE WHEN DATE_TRUNC('month', {LIT}) > DATE_TRUNC('month', {DUE}) THEN 1 END)",
        f"COUNT_IF(DATE({LIT}) = LAST_DAY_OF_MONTH({LIT}))",
        f"COUNT(HOUR({LIT}))",
        f"CAST(COUNT_IF(DAY_OF_WEEK({LIT}) >= 6) AS DOUBLE) / COUNT(firings.firing_id)",
    ],
)
def test_a_figure_of_parts_of_dates_is_what_the_sql_gives(sql):
    measures = Reader(POTTERY).figures([("n", sql)])
    [row] = run(POTTERY, QuerySpec(answerable=True, measures=measures), ROWS)
    [(expected,)] = raw(f"SELECT CAST({sql} AS DOUBLE) {FROM_ALL}")
    assert row[-1] == pytest.approx(expected)


def test_the_days_of_a_time_are_counted_as_its_days():
    [n] = Reader(POTTERY).figures([("n", f"COUNT(DISTINCT DATE({LIT}))")])
    assert (n.aggregation, n.column) == ("count_distinct", "lit_at.date")
    # A column of days alone is counted as it stands.
    [n] = Reader(POTTERY).figures([("n", "COUNT(DISTINCT DATE(firings.planned_on))")])
    assert (n.aggregation, n.column) == ("count_distinct", "planned_on")


# ---- of each thing ---------------------------------------------------------------------


def limit(sql: str) -> Limit:
    """The one limit on what is computed over the firings of each kiln."""
    own, [one] = Reader(POTTERY).things(sql)
    assert own is None and (one.of.by.table, one.of.by.column) == ("pottery.kilns", "kiln_id")
    return one


def test_the_days_and_the_hours_of_each_things_rows_are_counted_over_them():
    """Two firings of one day are one: "lit on three different days"."""
    days = limit(f"EACH(kilns.kiln_id, COUNT(DISTINCT DATE({LIT}))) >= 3")
    [n] = days.of.measures
    assert (n.aggregation, n.column) == ("count_distinct", "lit_at.date")
    assert (days.op, days.value) == (">=", 3)
    night = f"COUNT(firings.*) FILTER (WHERE HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6)"
    [n] = limit(f"EACH(kilns.kiln_id, {night}) >= 2").of.measures
    [either] = n.filters
    assert isinstance(either, ConditionTree) and either.any_of is not None
    assert [(c.column, c.op, c.value) for c in either.any_of if isinstance(c, Condition)] == [
        ("lit_at.hour_of_day", ">=", "22"),
        ("lit_at.hour_of_day", "<", "6"),
    ]
    # The whole is read again for each figure in it: a part is the same part there.
    share = f"EACH(kilns.kiln_id, {night} / COUNT(firings.*)) > 0.5"
    assert [m.label is not None for m in limit(share).of.measures] == [True] * 3
    reader = Reader(POTTERY)
    [most] = reader.figures([("n", f"MAX(EACH(kilns.kiln_id, COUNT(DISTINCT DATE({LIT}))))")])
    assert most.aggregation == "max" and reader.over is not None
    assert [m.column for m in reader.over.measures] == ["lit_at.date"]
    # What each is of is a column, and a part of its date is none.
    with pytest.raises(NotRead, match=r"EACH begins with a column, and MONTH\(firings.lit_at\)"):
        Reader(POTTERY).things(f"EACH(MONTH({LIT}), COUNT(firings.*)) >= 3")


# ---- what is told, and what is not computed ----------------------------------------------


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        # A night, a weekend or a winter turned round is so of no row.
        (f"HOUR({LIT}) >= 22 AND HOUR({LIT}) < 6", "is so of no row: what runs over midnight"),
        (f"HOUR({LIT}) BETWEEN 22 AND 6", "HOUR\\(x\\) >= 22 OR HOUR\\(x\\) < 6"),
        (f"DAY_OF_WEEK({LIT}) BETWEEN 6 AND 1", "the end of a week or a year"),
        (f"MONTH({LIT}) BETWEEN 11 AND 2", "the end of a week or a year"),
        (f"MONTH({LIT}) = 5 AND MONTH({LIT}) = 6", "is so of no row"),
        (f"DATE_FORMAT({LIT}, '%H:%i') BETWEEN '22:00' AND '06:00'", "is so of no row"),
        (f"HOUR({LIT}) < 6 AND firings.jars > 1 AND HOUR({LIT}) > 6", "is so of no row"),
        # What a part cannot be.
        (f"HOUR({LIT}) = 24", "a whole number from 0 to 23"),
        (f"HOUR({LIT}) >= 9.5", "'%H:%i'"),
        (f"HOUR({LIT}) >= 24", "from 0 to 23"),
        (f"DAY_OF_WEEK({LIT}) = 0", "1 for Monday to 7 for Sunday"),
        (f"DAY_OF_WEEK({LIT}) IN (0, 6)", "1 for Monday to 7 for Sunday"),
        (f"DAY_OF_WEEK({LIT}) = 'Monday'", "1 for Monday to 7 for Sunday"),
        (f"MONTH({LIT}) = 13", "from 1 to 12"),
        (f"DAY({LIT}) = 0", "from 1 to 31"),
        (f"QUARTER({LIT}) = 5", "from 1 to 4"),
        (f"DATE_TRUNC('month', {LIT}) = DATE '2026-05-15'", "the first day of a month"),
        (f"DATE_TRUNC('year', {LIT}) >= DATE '2026-05-01'", "the first day of a year"),
        (f"DATE_FORMAT({LIT}, '%Y-%m') = '2026-05-01'", "is not written so"),
        (f"DATE_FORMAT({LIT}, '%Y-%m') = '202605'", "is not written so"),
        (f"DATE_FORMAT({LIT}, '%H:%i') >= '25:00'", "to its minute"),
        (f"DATE_FORMAT({LIT}, '%H:%i') >= '9'", "to its minute"),
        (f"CAST({LIT} AS TIME) >= TIME '09:75'", "to its minute"),
        (f"CAST({LIT} AS TIME) <= TIME '09:30:75'", "to its minute"),
        # Written by a function that counts otherwise elsewhere, or by a minute alone.
        (f"DAYOFWEEK({LIT}) = 1", "1 for Monday to 7 for Sunday"),
        (f"DATE_FORMAT({LIT}, '%W') = 'Monday'", "1 for Monday to 7 for Sunday"),
        (f"FORMAT_DATETIME({LIT}, 'EEEE') = 'Monday'", "1 for Monday to 7 for Sunday"),
        (f"HOUR({LIT}) = 9 AND MINUTE({LIT}) >= 30", "'%H:%i'\\) >= '09:30'"),
        (f"EXTRACT(MINUTE FROM {LIT}) = 0", "to its minute"),
        # A second is of its minute.
        (f"CAST({LIT} AS TIME) > TIME '22:00'", "to the second"),
        (f"CAST({LIT} AS TIME) = TIME '22:00:00'", "to the second"),
        (f"DATE_FORMAT({LIT}, '%H:%i:%s') <= '21:59:00'", "to the second"),
        # A day has no time of day.
        ("HOUR(firings.planned_on) >= 22", "a day has no time of day"),
        (f"HOUR(DATE({LIT})) >= 22", "a day has no time of day"),
        ("HOUR(firings.packed_on) >= 22", "a day has no time of day"),
        ("DATE_FORMAT(firings.planned_on, '%H:%i') > '22:00'", "a day has no time of day"),
        # Two things of different kinds, and one against itself.
        (f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('year', {DUE})", "not of one kind"),
        (f"MONTH({LIT}) = DAY({DUE})", "not of one kind"),
        (f"DATE_FORMAT({LIT}, '%Y-%m') = DATE_TRUNC('month', {DUE})", "not of one kind"),
        (f"HOUR({LIT}) = HOUR({LIT})", "against itself"),
        (f"DATE({LIT}) >= DATE_TRUNC('month', {LIT})", "every row with a date"),
        # A time against the first or the last day of its month.
        (f"{LIT} = DATE_TRUNC('month', {LIT})", "Write DATE\\(x\\)"),
        (f"{LIT} = LAST_DAY_OF_MONTH({LIT})", "Write DATE\\(x\\)"),
        # Against the end of another's month: by the months of the two.
        (f"DATE({LIT}) <= LAST_DAY_OF_MONTH({DUE})", "by the months of the two"),
        (f"DATE({LIT}) = LAST_DAY_OF_MONTH({DUE})", "by the months of the two"),
        (f"DATE_DIFF('day', {LIT}, LAST_DAY_OF_MONTH({DUE})) = 0", "by the months of the two"),
    ],
)
def test_what_no_part_of_a_date_is_or_can_be_is_told(sql, told):
    with pytest.raises(NotRead, match=told):
        Reader(POTTERY).rows(sql)


@pytest.mark.parametrize(
    ("kept", "of_one_day"),
    [
        ({"key_columns": ["kiln_id", "seen_on"], "key_verified": True}, True),
        (
            {
                "time_character": "periodic",
                "grain_columns": ["kiln_id", "seen_on"],
                "key_columns": ["count_id"],
                "key_verified": True,
            },
            True,
        ),
        # A key nobody found to hold says nothing of its rows, and rows of any day are none's.
        ({"key_columns": ["kiln_id", "seen_on"]}, False),
        ({"key_columns": ["count_id"], "key_verified": True}, False),
    ],
)
def test_where_a_row_is_the_record_of_one_day_the_last_of_a_month_is_not_its_last_day(
    kept, of_one_day
):
    """The stock at the end of a month is that of the last day it was counted on."""
    columns = [
        column("count_id", "string", "identifier"),
        column("kiln_id", "string", "identifier"),
        column("seen_on", "date", "time"),
        column("jars", "bigint", "measure"),
    ]
    reader = Reader(snapshot([table("pottery.stock", columns, **kept)]))
    sql = "stock.seen_on = LAST_DAY_OF_MONTH(stock.seen_on)"
    if of_one_day:
        with pytest.raises(NotRead, match="a row is the record of one day"):
            reader.rows(sql)
        return
    last = reader.rows(sql)
    assert isinstance(last, Condition)
    assert (last.column, last.op, last.value) == ("seen_on.days_left_in_month", "=", "0")


def test_a_night_turned_round_is_told_beside_a_number_of_each_thing():
    """The conditions of a thing's own row are read one by one there."""
    for sql in (
        f"HOUR({LIT}) >= 22 AND HOUR({LIT}) < 6",
        f"HOUR({LIT}) >= 22 AND EACH(firings.kiln_id, COUNT(*)) > 2 AND HOUR({LIT}) < 6",
    ):
        with pytest.raises(NotRead, match=r"^HOUR\(firings.lit_at\) >= 22 AND < 6 is so of no row"):
            Reader(POTTERY).things(sql)


NOTED = with_field_columns(
    snapshot(
        [
            table(
                "pottery.notes",
                [
                    column("note_id", "string", "identifier"),
                    column("glaze", "string", "attribute").model_copy(
                        update={
                            "json_fields": [
                                JsonField(
                                    path=["signed_at"],
                                    kind="text",
                                    seen=3,
                                    values=["2026-05-01T10:00:00"],
                                )
                            ]
                        }
                    ),
                ],
                key_columns=["note_id"],
            )
        ]
    )
)


@pytest.mark.parametrize(
    ("kind", "sql"),
    [
        # The hour a time in another zone is of, and a date in a text's fields.
        ("rows", "HOUR(firings.sent_at) >= 22"),
        ("rows", "DATE_FORMAT(firings.sent_at, '%H:%i') >= '22:00'"),
        ("rows", "HOUR(notes.glaze.signed_at) >= 22"),
        ("rows", "MONTH(notes.glaze.signed_at) = 5"),
        # Weeks, and quarters in their order.
        ("rows", f"DATE_TRUNC('week', {LIT}) = DATE_TRUNC('week', {DUE})"),
        ("rows", f"DATE_TRUNC('quarter', {LIT}) > DATE_TRUNC('quarter', {DUE})"),
        ("rows", f"DATE_TRUNC('quarter', {LIT}) = DATE '2026-04-01'"),
        ("figures", f"COUNT(DISTINCT DATE_TRUNC('week', {LIT}))"),
        ("figures", f"COUNT(DISTINCT DATE_TRUNC('quarter', {LIT}))"),
        ("figures", f"COUNT(DISTINCT CAST({LIT} AS TIME))"),
        # What is left of its month, otherwise than in days.
        ("rows", f"DATE_DIFF('month', {LIT}, LAST_DAY_OF_MONTH({LIT})) = 0"),
        # A moment moved, or one of two.
        ("rows", f"HOUR({LIT} + INTERVAL '9' HOUR) >= 22"),
        ("rows", f"HOUR(COALESCE({LIT}, {DUE})) >= 22"),
        ("rows", f"HOUR({LIT} AT TIME ZONE 'Asia/Seoul') >= 22"),
        ("rows", f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('month', {DUE}) + INTERVAL '1' MONTH"),
        ("rows", f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('month', CURRENT_DATE)"),
        ("rows", f"DATE_TRUNC('month', {LIT}) = {DUE}"),
        (
            "rows",
            f"LAST_DAY_OF_MONTH(DATE_TRUNC('month', {LIT})) = DATE(DATE_TRUNC('month', {LIT}))",
        ),
        ("rows", f"DATE_DIFF('month', DATE_TRUNC('month', {DUE}), DATE_TRUNC('month', {LIT})) = 1"),
        ("rows", f"HOUR({LIT}) >= HOUR(CURRENT_TIMESTAMP)"),
        # Times of day of two dates to the second, and against a column of another kind.
        ("rows", f"CAST({LIT} AS TIME) < CAST({DUE} AS TIME)"),
        ("rows", f"DATE_TRUNC('month', {LIT}) = firings.book_month"),
        ("rows", f"DATE_FORMAT({LIT}, '%Y%m') = firings.book_month"),
        ("rows", f"DATE_FORMAT({LIT}, '%Y-%m') = firings.jars"),
        ("rows", f"DATE_FORMAT({LIT}, '%Y-%m') LIKE '2026%'"),
        # A text or a day computed with, and the last of a day of several rows.
        ("number", f"DATE_FORMAT({LIT}, '%H:%i') + 1"),
        ("number", f"CAST(DATE_FORMAT({LIT}, '1%m') AS DOUBLE)"),
        ("number", f"DATE_TRUNC('month', {LIT})"),
        ("number", f"DATE_TRUNC('year', {LIT})"),
        ("figures", f"MAX(DATE_TRUNC('month', {LIT}))"),
        ("figures", f"MAX(DATE_TRUNC('year', {LIT}))"),
        ("figures", f"MAX_BY(firings.jars, DATE_TRUNC('month', {LIT}))"),
        ("figures", f"MAX_BY(HOUR({LIT}), {LIT})"),
    ],
)
def test_what_no_part_says_is_not_computed(kind, sql):
    view = NOTED if "notes." in sql else POTTERY
    with pytest.raises(NotComputed):
        reader = Reader(view)
        reader.figures([("n", sql)]) if kind == "figures" else getattr(reader, kind)(sql)


# ---- what is kept of each ----------------------------------------------------------------


def test_the_numbers_written_beside_a_part_are_kept_and_each_part_with_its_date():
    """What they are held to is what a part is (core.query.document_dates): the reader frees no
    number of them, and no 1 written elsewhere is a month's first day for being free."""
    reader = Reader(POTTERY)
    reader.rows(f"HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6 OR DATE({DUE}) = LAST_DAY_OF_MONTH({DUE})")
    reader.rows(f"HOUR({LIT}) < 24 AND DATE({LIT}) = DATE_TRUNC('month', {LIT})")
    assert {float(n) for n in reader.numbers} == {22, 6, 24}
    assert not reader.free
    assert {key: (of.column, of.kind, of.name) for key, of in reader.dates.items()} == {
        ("pottery.firings", "lit_at.hour_of_day"): ("lit_at", "hour_of_day", LIT),
        ("pottery.firings", "due_at.days_left_in_month"): ("due_at", "days_left_in_month", DUE),
        ("pottery.firings", "lit_at.day_of_month"): ("lit_at", "day_of_month", LIT),
    }
