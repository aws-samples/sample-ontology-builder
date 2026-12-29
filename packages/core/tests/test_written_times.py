"""A time written as SQL, read into a spec's moments and how long it is from one to another
(core.query.written_sql): it gives what the same SQL gives where the engine runs it, and what
SQL leaves in two senses, a day of two times by their dates or by the clock, is told back, never
picked. Synthetic data (the jobs of test_plan_elapsed)."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.query.plan import ResolveError, answer_rows, compile_plan
from core.query.spec import Between, Expression, Measure, QuerySpec
from core.query.written_sql import NotComputed, NotRead, Reader, told_as

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_elapsed import BY_JOB, JOBS, KNOWN, ROWS, T, figure, spec
from test_query_semantics import _plain, _ran, column, loaded, snapshot

FROM = "FROM fix.jobs LEFT JOIN fix.shops ON jobs.shop_id = shops.shop_id"


def raw(sql: str) -> list[tuple]:
    """What the engine gives for the SQL as it is written, the day asked of being T."""
    return [
        tuple(_plain(v) for v in r)
        for r in _ran(loaded(KNOWN, ROWS), sql.replace("CURRENT_DATE", f"DATE '{T}'"))
    ]


def answered(s: QuerySpec) -> list[tuple]:
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    return [tuple(r) for r in got]


def number(sql: str) -> Expression:
    return Reader(KNOWN).number(sql)


def kept(sql: str) -> set[str]:
    where = Reader(KNOWN).rows(sql)
    counted = {"table": "fix.jobs", "aggregation": "count", "label": "n", "filters": [where]}
    return {job for job, n in answered(spec(counted, dimensions=BY_JOB)) if n}


# ---- how long it is ------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "DATE_DIFF('minute', jobs.promised_at, jobs.finished_at)",
        "DATE_DIFF('hour', jobs.promised_at, jobs.finished_at)",
        "DATE_DIFF('second', jobs.finished_at, jobs.promised_at)",
        "DATE_DIFF('second', jobs.promised_at, jobs.finished_at) / 3600.0",
        "DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at))",
        "DATE_DIFF('day', CAST(jobs.opened_at AS DATE), jobs.due_on)",
        "DATE_DIFF('day', DATE_TRUNC('day', jobs.opened_at), jobs.due_on)",
        "DATE_DIFF('minute', CAST(jobs.promised_at AS TIMESTAMP), jobs.finished_at)",
        "DATE_DIFF('day', jobs.due_on, DATE(jobs.paid_on))",
        "DATE_DIFF('day', DATE(jobs.opened_at), CURRENT_DATE)",
        "DATE_DIFF('day', DATE '2026-07-10', DATE(jobs.opened_at)) * 2 + 1",
        "DATE_DIFF('day', DATE(jobs.opened_at), DATE(COALESCE(jobs.redone_at, jobs.finished_at)))",
        "DATE_DIFF('hour', jobs.opened_at, COALESCE(jobs.redone_at, jobs.finished_at))",
        "DATE_DIFF('minute', jobs.promised_at, GREATEST(jobs.promised_at, jobs.finished_at))",
        "DATE_DIFF('minute', LEAST(jobs.promised_at, jobs.finished_at), jobs.promised_at)",
        "DATE_DIFF('day', shops.since, DATE(jobs.opened_at))",
        "GREATEST(DATE_DIFF('minute', jobs.promised_at, jobs.finished_at), 0)",
        "COALESCE(DATE_DIFF('minute', jobs.promised_at, jobs.finished_at), 7)",
        "COALESCE(DATE_DIFF('day', DATE(jobs.opened_at), "
        "COALESCE(DATE(jobs.redone_at), CURRENT_DATE)), 9)",
        "COALESCE(DATE_DIFF('hour', jobs.opened_at, "
        "COALESCE(jobs.redone_at, jobs.finished_at)), 9)",
        "CASE WHEN DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) >= 24 THEN jobs.fee END",
        "CASE WHEN jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE THEN 1 ELSE 0 END",
    ],
)
def test_how_long_it_is_is_what_the_sql_gives(sql):
    got = dict(
        answered(spec(figure(number(sql).model_dump(exclude_defaults=True)), dimensions=BY_JOB))
    )
    want = dict(raw(f"SELECT jobs.job_id, CAST({sql} AS DOUBLE) {FROM}"))
    assert got == pytest.approx(want)


def test_what_a_column_tells_is_a_day_or_a_time_of_one_or_neither():
    known = {"opened_at": "time", "logged": "time", "due_on": "day", "paid_on": "day",
             "noted": "day", "fee": None, "job_id": None}  # fmt: skip
    assert {name: told_as(KNOWN, "fix.jobs", name) for name in known} == known
    compact = column("logged", "string", "time", values=["20260704090000"])
    jobs = JOBS.model_copy(update={"columns": [compact]})
    assert told_as(snapshot([jobs]), "fix.jobs", "logged") == "time"
    # A text read as a number is no day of it.
    assert kept("CAST(jobs.paid_on AS BIGINT) > 5") == set()


def test_a_day_less_a_day_is_the_days_between():
    """As other engines write it: Trino's own is an INTERVAL."""
    assert number("jobs.due_on - DATE(jobs.opened_at)") == number(
        "DATE_DIFF('day', DATE(jobs.opened_at), jobs.due_on)"
    )


# ---- the rows kept by it -------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        # Ten minutes and thirty seconds late: not in ten minutes, though ten whole ones.
        "jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE",
        "jobs.finished_at <= jobs.promised_at + INTERVAL '11' MINUTE",
        "jobs.promised_at + INTERVAL '10' MINUTE < jobs.finished_at",
        "jobs.finished_at <= DATE_ADD('minute', 10, jobs.promised_at)",
        "jobs.finished_at >= DATE_ADD('minute', -1, jobs.promised_at)",
        "jobs.finished_at - INTERVAL '2' HOUR > jobs.promised_at",
        "DATE_DIFF('minute', jobs.promised_at, jobs.finished_at) <= 10",
        "10 >= DATE_DIFF('minute', jobs.promised_at, jobs.finished_at)",
        "NOT (jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE)",
        "jobs.finished_at BETWEEN jobs.promised_at AND jobs.promised_at + INTERVAL '1' HOUR",
        "DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) BETWEEN 10 AND 26",
        "DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) IN (10, 26)",
        # Days by their dates.
        "DATE(jobs.finished_at) <= DATE(jobs.opened_at) + INTERVAL '1' DAY",
        "DATE(jobs.redone_at) > DATE(jobs.finished_at) + INTERVAL '1' WEEK",
        "DATE(jobs.finished_at) = DATE(jobs.promised_at)",
        "DATE(jobs.opened_at) <> DATE(jobs.promised_at)",
        "DATE(jobs.finished_at) <= jobs.due_on",
        "jobs.due_on < CURRENT_DATE - INTERVAL '10' DAY",
        "jobs.due_on >= CURRENT_DATE - INTERVAL '26' DAY",
        "CURRENT_DATE > jobs.due_on",
        "DATE(jobs.paid_on) = CURRENT_DATE",
        "DATE(jobs.opened_at) = DATE '2026-07-20'",
        "DATE(jobs.opened_at) <= DATE '2026-07-02'",
        "DATE(jobs.opened_at) BETWEEN DATE '2026-07-02' AND DATE '2026-07-05'",
        "DATE(jobs.opened_at) IN (DATE '2026-07-01', DATE '2026-07-20')",
        "DATE(COALESCE(jobs.redone_at, jobs.finished_at)) >= DATE '2026-07-12'",
        "CAST(jobs.finished_at AS DATE) = CAST(jobs.promised_at AS DATE)",
        # A day written as a text, on either side of one.
        "DATE(jobs.opened_at) <= '2026-07-02'",
        "'2026-07-05' <= DATE(jobs.opened_at)",
        # A time against a day's first instant, where that is what its date says too.
        "jobs.opened_at >= CURRENT_DATE - INTERVAL '29' DAY",
        "jobs.opened_at < CURRENT_DATE - INTERVAL '29' DAY",
        "CURRENT_DATE - INTERVAL '29' DAY <= jobs.opened_at",
        "COALESCE(jobs.redone_at, jobs.finished_at) >= DATE '2026-07-12'",
        # The latest, the earliest and the first that has a value, against another.
        "GREATEST(jobs.finished_at, jobs.promised_at) <= jobs.promised_at",
        "COALESCE(jobs.redone_at, jobs.finished_at) > jobs.promised_at + INTERVAL '24' HOUR",
        "COALESCE(jobs.redone_at, jobs.finished_at) IS NULL",
        "COALESCE(jobs.redone_at, jobs.finished_at) IS NOT NULL",
        "GREATEST(jobs.redone_at, jobs.finished_at) IS NULL",
        "DATE_DIFF('minute', jobs.promised_at, jobs.finished_at) IS NULL",
        "CAST(jobs.finished_at AS TIMESTAMP) <= CAST(jobs.promised_at AS TIMESTAMP)",
        # Numbers chosen among are no times.
        "COALESCE(jobs.fee, 0) > 20",
        "CASE WHEN jobs.fee > 20 THEN 1 END = 1",
        "IF(jobs.fee > 20, 1, 0) = 1",
    ],
)
def test_the_rows_kept_by_a_time_are_those_the_sql_keeps(sql):
    assert kept(sql) == {r[0] for r in raw(f"SELECT jobs.job_id {FROM} WHERE {sql}")}


def test_a_time_less_a_time_is_held_against_an_interval():
    """Which DuckDB computes and the translator of these tests does not."""
    late = kept("jobs.finished_at - jobs.promised_at > INTERVAL '10' MINUTE")
    assert late == {"j1", "j4"}
    assert late == kept("jobs.finished_at > jobs.promised_at + INTERVAL '10' MINUTE")
    assert late == kept("INTERVAL '10' MINUTE < jobs.finished_at - jobs.promised_at")


@pytest.mark.parametrize(
    ("sql", "same"),
    [
        (
            "DATE(jobs.finished_at) <= DATE(jobs.opened_at) + INTERVAL '30' DAY",
            "DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at)) <= 30",
        ),
        (
            "jobs.promised_at + INTERVAL '10' MINUTE >= jobs.finished_at",
            "jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE",
        ),
        (
            "jobs.due_on < CURRENT_DATE - INTERVAL '30' DAY",
            "DATE_DIFF('day', jobs.due_on, CURRENT_DATE) > 30",
        ),
        ("jobs.due_on < CURRENT_DATE", "DATE_DIFF('day', jobs.due_on, CURRENT_DATE) > 0"),
        ("jobs.due_on < DATE(NOW())", "jobs.due_on < CURRENT_DATE"),
        (
            "INTERVAL '10' MINUTES + jobs.promised_at >= jobs.finished_at",
            "jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE",
        ),
        (
            "DATE_DIFF('hours', jobs.opened_at, jobs.finished_at) > 2",
            "DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) > 2",
        ),
        # The way round it is not below zero, or as it is written where neither is.
        (
            "DATE(jobs.finished_at) <= DATE(jobs.opened_at)",
            "DATE_DIFF('day', DATE(jobs.finished_at), DATE(jobs.opened_at)) >= 0",
        ),
        (
            "DATE(jobs.finished_at) >= DATE(jobs.opened_at)",
            "DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at)) >= 0",
        ),
        # As two columns are compared already, and a column with a day written out.
        ("DATE(jobs.finished_at) <= jobs.due_on", "jobs.finished_at <= jobs.due_on"),
        ("DATE(jobs.opened_at) >= DATE '2026-07-05'", "jobs.opened_at >= DATE '2026-07-05'"),
        ("DATE '2026-07-05' <= DATE(jobs.opened_at)", "jobs.opened_at >= DATE '2026-07-05'"),
    ],
)
def test_one_thing_written_two_ways_is_read_as_one(sql, same):
    assert Reader(KNOWN).rows(sql) == Reader(KNOWN).rows(same)


# ---- what SQL leaves in two senses ---------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        ("DATE_DIFF('day', jobs.opened_at, jobs.finished_at) <= 2", "by the clock, in hours"),
        ("jobs.finished_at <= jobs.opened_at + INTERVAL '2' DAY", "by the clock, in hours"),
        ("jobs.finished_at - jobs.opened_at > INTERVAL '2' DAY", "by the clock, in hours"),
        # A day and a time of one: counted neither way until the writer says which.
        ("DATE_DIFF('day', DATE(jobs.opened_at), jobs.finished_at) <= 2", "by the clock, in hours"),
        ("DATE_DIFF('day', jobs.opened_at, jobs.due_on) <= 2", "by the clock, in hours"),
        (
            "DATE_DIFF('day', COALESCE(jobs.due_on, jobs.finished_at), CURRENT_DATE) > 2",
            "by the clock, in hours",
        ),
        ("jobs.due_on - jobs.opened_at > 2", "is DATE_DIFF('minute', start, end)"),
        ("jobs.opened_at - jobs.due_on > 2", "is DATE_DIFF('minute', start, end)"),
        ("CAST(jobs.opened_at AS DATE) < jobs.finished_at", "Write DATE(x) of the time"),
        ("jobs.opened_at <= CURRENT_DATE", "Write DATE(x) of the time"),
        ("jobs.opened_at = CURRENT_DATE", "Write DATE(x) of the time"),
        ("jobs.finished_at - jobs.opened_at > 2", "is DATE_DIFF('minute', start, end)"),
        ("DATE_DIFF('hour', jobs.opened_at, jobs.due_on) > 2", "with no time of day"),
        ("DATE_DIFF('hour', DATE(jobs.opened_at), jobs.finished_at) > 2", "with no time of day"),
        (
            "DATE_DIFF('hour', jobs.opened_at, COALESCE(jobs.finished_at, jobs.due_on)) > 2",
            "with no time of day",
        ),
        ("DATE_DIFF('hour', jobs.opened_at, CURRENT_DATE) > 2", "with no time of day"),
        ("jobs.due_on < CURRENT_DATE - INTERVAL '5' HOUR", "a day has no hours"),
        ("jobs.opened_at > NOW() - INTERVAL '1' DAY", "with CURRENT_DATE and DATE(x)"),
        ("jobs.opened_at > CURRENT_TIMESTAMP", "with CURRENT_DATE and DATE(x)"),
        ("jobs.finished_at <= jobs.promised_at + jobs.fee * INTERVAL '1' DAY", "a column says"),
        ("DATE(jobs.finished_at) <= DATE_ADD('day', jobs.fee, jobs.due_on)", "a column says"),
        ("DATE_DIFF('minute', jobs.fee, jobs.finished_at) > 2", "is no date or time of a row"),
        ("jobs.fee + INTERVAL '1' DAY > jobs.due_on", "is no date or time to put a length on"),
        ("COALESCE(jobs.finished_at, jobs.opened_at) > 5", "is no date or time, and one is held"),
        ("jobs.fee > INTERVAL '1' DAY", "is held against an INTERVAL"),
        ("jobs.finished_at - jobs.fee > INTERVAL '5' MINUTE", "is held against an INTERVAL"),
        ("jobs.fee - jobs.finished_at > INTERVAL '5' MINUTE", "is held against an INTERVAL"),
        (
            "INTERVAL '5' MINUTE - jobs.promised_at < jobs.finished_at",
            "is no date or time, and one",
        ),
        # The date of a time in another zone is not its own date.
        ("DATE(jobs.opened_at, 'Asia/Seoul') = DATE '2026-07-20'", "is no date or time, and one"),
        ("DATE(2026, 7, 20) = DATE(jobs.opened_at)", "is no date or time, and one is held"),
        ("DATE_DIFF('minute', jobs.opened_at, jobs.finished_at) > INTERVAL '5' MINUTE", "INTERVAL"),
        ("GREATEST(jobs.finished_at, jobs.fee) > jobs.promised_at", "among times and what is no"),
        (
            "DATE_DIFF('minute', CASE WHEN jobs.fee > 5 THEN jobs.opened_at ELSE jobs.promised_at "
            "END, jobs.finished_at) > 5",
            "COALESCE(a, b)",
        ),
        (
            "DATE_DIFF('minute', IF(jobs.fee > 5, NULL, jobs.promised_at), jobs.finished_at) > 5",
            "COALESCE(a, b)",
        ),
        (
            "DATE_DIFF('minute', CASE WHEN jobs.fee > 5 THEN jobs.opened_at END, "
            "jobs.finished_at) > 5",
            "COALESCE(a, b)",
        ),
        (
            "DATE_DIFF('minute', CASE WHEN jobs.fee > 5 THEN NULL ELSE jobs.opened_at END, "
            "jobs.finished_at) > 5",
            "COALESCE(a, b)",
        ),
        (
            "DATE_DIFF('minute', jobs.promised_at + INTERVAL '5' MINUTE, jobs.finished_at) > 0",
            "beside what is counted",
        ),
        (
            "DATE_DIFF('day', DATE(jobs.opened_at) + INTERVAL '1' DAY, DATE(jobs.finished_at)) > 0",
            "beside what is counted",
        ),
        ("EXTRACT(EPOCH FROM jobs.finished_at - jobs.opened_at) > 60", "DATE_DIFF('minute', start"),
        ("TO_UNIXTIME(jobs.finished_at) - TO_UNIXTIME(jobs.opened_at) > 60", "DATE_DIFF('minute'"),
        ("DATE(jobs.opened_at) > DATE 'next week'", "is no day"),
        ("jobs.finished_at <= jobs.opened_at + INTERVAL '1 02:00' DAY TO MINUTE", "in one unit"),
        ("DATE(jobs.opened_at) > jobs.fee", "is no date or time, and one is held"),
    ],
)
def test_what_may_be_read_two_ways_or_none_is_told_back(sql, told):
    with pytest.raises(NotRead) as unread:
        Reader(KNOWN).rows(sql)
    assert told in str(unread.value)


@pytest.mark.parametrize(
    "sql",
    [
        "DATE_DIFF('week', DATE(jobs.opened_at), DATE(jobs.finished_at)) > 2",
        "jobs.finished_at <= jobs.opened_at + INTERVAL '2' MONTH",
        # A part of a moment is a column (test_written_parts), a week of one is none.
        "DATE_TRUNC('week', jobs.opened_at) = DATE_TRUNC('week', jobs.finished_at)",
        # A time kept as text: its hours are not read.
        "DATE_DIFF('minute', jobs.opened_at, jobs.logged) > 2",
        "jobs.opened_at < CURRENT_DATE - INTERVAL '5' HOUR",
        "DATE(jobs.opened_at + INTERVAL '5' HOUR) = jobs.due_on",
        "COALESCE(jobs.redone_at, jobs.finished_at + INTERVAL '5' HOUR) > jobs.promised_at",
        "COALESCE(DATE(jobs.redone_at), DATE(jobs.finished_at) + INTERVAL '1' DAY) > jobs.due_on",
        "DATE(SUBSTR(jobs.paid_on, 1, 10)) < CURRENT_DATE",
        "DATE(jobs.finished_at) <= DATE(jobs.opened_at) + INTERVAL '1.5' DAY",
        "jobs.finished_at <= jobs.promised_at + INTERVAL '10'",
        # A number less another in it is no length of a time.
        "MOD(jobs.fee, jobs.fee - 5) > 1",
        "EXTRACT(HOUR FROM jobs.opened_at + INTERVAL '5' HOUR) < 9",
    ],
)
def test_a_time_no_spec_computes_is_said_as_it_is_written(sql):
    with pytest.raises(NotComputed):
        Reader(KNOWN).rows(sql)


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DATE(jobs.fee) < CURRENT_DATE", "elapsed.not_time"),
        ("jobs.due_on - 1 > 5", "expression.not_number"),
        ("10 - jobs.due_on > 5", "expression.not_number"),
    ],
)
def test_what_is_no_time_or_no_number_is_refused_where_it_is_compiled(sql, code):
    with pytest.raises(ResolveError) as refused:
        kept(sql)
    assert refused.value.code == code


# ---- the numbers it is written with --------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "numbers", "free", "lengths"),
    [
        ("jobs.finished_at <= jobs.promised_at + INTERVAL '10' MINUTE", {10}, {10}, {10}),
        ("DATE(jobs.finished_at) <= jobs.due_on - INTERVAL '2' WEEK", {2}, {14}, {2}),
        # One of a unit is said by the unit alone: "within an hour".
        ("jobs.finished_at <= jobs.promised_at + INTERVAL '1' HOUR", {1}, {1}, set()),
        ("jobs.finished_at <= jobs.promised_at + INTERVAL '1.5' HOUR", {1.5}, {90}, {1.5}),
        ("DATE_DIFF('minute', jobs.promised_at, jobs.finished_at) <= 10", {10}, set(), set()),
        ("DATE_DIFF('second', jobs.promised_at, jobs.finished_at) / 3600.0 <= 10", {10, 3600},
         {3600}, set()),
        ("DATE_DIFF('second', jobs.promised_at, jobs.finished_at) / 60.0 / 60 / 24 <= 10",
         {10, 60, 24}, {60, 24}, set()),
        # Of no unit, a number as any other.
        ("DATE_DIFF('minute', jobs.promised_at, jobs.finished_at) / 50 <= 10", {10, 50}, set(),
         set()),
        ("DATE_DIFF('second', jobs.promised_at, jobs.finished_at) * 60 <= 10", {10, 60}, set(),
         set()),
        ("DATE_DIFF('second', jobs.promised_at, jobs.finished_at) / jobs.fee / 60 <= 10", {10, 60},
         set(), set()),
        ("jobs.fee / 60 <= 10", {10, 60}, set(), set()),
    ],
)  # fmt: skip
def test_the_numbers_of_a_length_are_those_it_is_written_with(sql, numbers, free, lengths):
    reader = Reader(KNOWN)
    reader.rows(sql)
    said = [{Decimal(str(n)) for n in each} for each in (numbers, free, lengths)]
    assert [reader.numbers, reader.free, reader.lengths] == said


# ---- many rows of it -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "as_run"),
    [
        ("AVG(DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at)))", None),
        ("AVG(CAST(DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) AS DOUBLE))", None),
        ("MEDIAN(DATE_DIFF('hour', jobs.opened_at, jobs.finished_at))", None),
        ("AVG(DATE_DIFF('second', jobs.opened_at, jobs.finished_at) / 86400.0)", None),
        ("SUM(DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at)) + 1)", None),
        ("MAX(DATE_DIFF('day', DATE(jobs.opened_at), DATE(COALESCE(jobs.redone_at, "
         "jobs.finished_at))))", None),
        ("AVG(DATE_DIFF('day', shops.since, DATE(jobs.opened_at)))", None),
        ("AVG(CASE WHEN jobs.finished_at <= jobs.promised_at + INTERVAL '11' MINUTE THEN 1 "
         "ELSE 0 END)", None),
        ("AVG(CASE WHEN jobs.redone_at IS NULL THEN DATE_DIFF('minute', jobs.opened_at, "
         "jobs.finished_at) END)", None),
        ("COUNT(jobs.*) FILTER (WHERE jobs.due_on < CURRENT_DATE - INTERVAL '26' DAY)",
         "COUNT(*) FILTER (WHERE jobs.due_on < CURRENT_DATE - INTERVAL '26' DAY)"),
    ],
)  # fmt: skip
def test_an_aggregate_of_how_long_is_what_the_sql_gives(sql, as_run):
    measures = Reader(KNOWN).figures([("n", sql)])
    [row] = answered(QuerySpec(answerable=True, measures=measures))
    [(expected,)] = raw(f"SELECT CAST({as_run or sql} AS DOUBLE) {FROM}")
    assert row[-1] == pytest.approx(expected)


def test_the_time_between_two_columns_is_the_measure_a_spec_had_for_it():
    """As it was read before an expression held it: an earlier release computes it still."""
    [plain] = Reader(KNOWN).figures(
        [("n", "AVG(DATE_DIFF('hour', jobs.opened_at, jobs.finished_at))")]
    )
    assert isinstance(plain, Measure) and plain.expression is None
    assert isinstance(plain.between, Between) and plain.between.unit == "hour"
    for sql in (
        "AVG(DATE_DIFF('second', jobs.opened_at, jobs.finished_at))",
        "AVG(DATE_DIFF('day', shops.since, DATE(jobs.opened_at)))",
    ):
        [other] = Reader(KNOWN).figures([("n", sql)])
        assert other.between is None and other.expression is not None


def test_the_days_of_a_column_of_times_are_not_its_times():
    for day, name in (
        ("DATE(jobs.opened_at)", "opened_at.date"),
        ("CAST(jobs.opened_at AS DATE)", "opened_at.date"),
        ("jobs.opened_at", "opened_at"),
        ("CAST(jobs.due_on AS DATE)", "due_on"),
    ):
        [days] = Reader(KNOWN).figures([("n", f"COUNT(DISTINCT {day})")])
        assert (days.aggregation, days.column) == ("count_distinct", name)


def test_the_day_asked_of_is_the_questions_own():
    since = number("DATE_DIFF('day', DATE(jobs.opened_at), CURRENT_DATE)")
    of = spec(figure(since.model_dump(exclude_defaults=True)), dimensions=BY_JOB)
    planned = compile_plan(KNOWN, of, today_is=date(2026, 8, 1))
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert dict(map(tuple, got)) == {"j1": 31, "j2": 30, "j3": 27, "j4": 12}
