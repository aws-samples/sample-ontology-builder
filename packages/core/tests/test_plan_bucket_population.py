"""Which buckets of a time breakdown are its rows (compiler_semantics.ko.txt empty.zero, 2026-12-08
user ruling): those a group has rows in, as GROUP BY keeps them, unless the question asks
for every bucket of the calendar (fill: a bucket of no rows a 0). A figure read along time
reads the calendar either way, and the rows are cut after it. The review's minimal case:
two cohorts over three months, one starting in the second (BIRD news_7: 102 rows for the
101 observed, and an average of monthly shares over a month a cohort had no registration
in)."""

from datetime import date

import pytest
from test_query_semantics import column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.query.plan import compile_plan
from core.query.plan.nodes import Observed, walk
from core.query.spec import Derived, Dimension, InnerQuery, Measure, QuerySpec

TODAY = date(2026, 4, 10)
SIGNUPS = "d.signups"
KNOWN = snapshot(
    [
        table(
            SIGNUPS,
            [
                column("day", "date", "time"),
                column("user_id", "bigint", "identifier"),
                column("cohort", "string", "code", values=["A", "B"]),
            ],
            earliest_date="2026-01-01",
            newest_date="2026-03-31",
        )
    ]
)
# A: 2 in January, 1 in February, 1 in March. B starts in February: 1, then 2.
SIGNED = {
    "A": {1: 2, 2: 1, 3: 1},
    "B": {2: 1, 3: 2},
}
ROWS = {
    SIGNUPS: [
        (date(2026, month, 1 + i), 100 * month + 10 * (cohort == "B") + i, cohort)
        for cohort, months in SIGNED.items()
        for month, n in months.items()
        for i in range(n)
    ]
}
JAN, FEB, MAR = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)
COUNT = Measure(table=SIGNUPS, aggregation="count", label="signups")
SHARE = Measure(label="share", derive=Derived(op="share", of=0, within=0))
RUNNING = Measure(label="so far", derive=Derived(op="running_total", of=0))
PREVIOUS = Measure(label="before", derive=Derived(op="previous", of=0))


def month(fill=False):
    return Dimension(table=SIGNUPS, column="day", label="month", time_grain="month", fill=fill)


COHORT = Dimension(table=SIGNUPS, column="cohort", label="cohort")


def asked(fill=False, *measures):
    return QuerySpec(answerable=True, measures=[COUNT, *measures], dimensions=[month(fill), COHORT])


def ran(spec):
    result = compile_plan(KNOWN, spec, today_is=TODAY)
    with loaded(KNOWN, ROWS) as db:
        rows = db.execute(to_duckdb(result.sql)).fetchall()
    return result, sorted(rows, key=lambda r: (r[0], r[1]))


def _day(value):
    return value if isinstance(value, date) else value.date()


def test_the_months_a_cohort_has_signups_in_are_its_rows_where_nothing_else_is_asked():
    result, rows = ran(asked())
    assert [(_day(m), c, n) for m, c, n in rows] == [
        (JAN, "A", 2),
        (FEB, "A", 1),
        (FEB, "B", 1),
        (MAR, "A", 1),
        (MAR, "B", 2),
    ]
    assert any(isinstance(n, Observed) for n in walk(result.plan))


def test_every_month_is_a_row_where_the_question_asks_for_the_empty_ones():
    result, rows = ran(asked(True))
    assert [(_day(m), c, n) for m, c, n in rows] == [
        (JAN, "A", 2),
        (JAN, "B", 0),
        (FEB, "A", 1),
        (FEB, "B", 1),
        (MAR, "A", 1),
        (MAR, "B", 2),
    ]
    assert not any(isinstance(n, Observed) for n in walk(result.plan))


def test_a_share_within_each_month_is_the_same_whichever_rows_are_kept():
    _, observed = ran(asked(False, SHARE))
    _, calendar = ran(asked(True, SHARE))
    kept = {(_day(m), c): share for m, c, _, share in observed}
    every = {(_day(m), c): share for m, c, _, share in calendar}
    assert kept == {k: v for k, v in every.items() if k != (JAN, "B")}
    assert every[(JAN, "B")] == 0
    assert kept[(FEB, "B")] == pytest.approx(0.5)


def _per_cohort(*measures):
    # Each cohort's monthly figures (news_7's inner query), averaged over its months.
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(measures=[COUNT, *measures], dimensions=[month(), COHORT]),
        measures=[Measure(table="over", aggregation="avg", column="m0", label="average")],
        dimensions=[Dimension(table="over", column="d1", label="cohort")],
    )
    _, rows = ran(spec)
    return dict(rows)


@pytest.mark.parametrize("extra", [(), (SHARE,)])
def test_an_average_over_an_inner_querys_months_is_over_the_months_of_rows(extra):
    # B registered in two of the three months: its average is over those two (3 / 2), as
    # the observed months of a GROUP BY are, never over a January of no row (3 / 3).
    assert _per_cohort(*extra) == {"A": pytest.approx(4 / 3), "B": pytest.approx(3 / 2)}


def test_a_figure_read_along_time_reads_the_calendar_whatever_rows_are_shown():
    _, observed = ran(asked(False, RUNNING, PREVIOUS))
    _, calendar = ran(asked(True, RUNNING, PREVIOUS))
    kept = {(_day(m), c): rest for m, c, *rest in observed}
    every = {(_day(m), c): rest for m, c, *rest in calendar}
    assert set(kept) == set(every) - {(JAN, "B")}
    assert kept == {k: every[k] for k in kept}
    # B's February reads back January's 0 of the calendar, not "no month before".
    assert kept[(FEB, "B")] == [1, 1, 0]
    assert kept[(MAR, "B")] == [2, 3, 1]


@pytest.mark.parametrize("fill", [False, True])
@pytest.mark.parametrize("extra", [(), (SHARE,), (RUNNING, PREVIOUS)])
def test_the_differential_oracle_reads_the_rows_as_the_compiler(fill, extra):
    from oracle import engine

    out = engine.differ(KNOWN, asked(fill, *extra), ROWS)
    assert out.kind == "match", out.detail
