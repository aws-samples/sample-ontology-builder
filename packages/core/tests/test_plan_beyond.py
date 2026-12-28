"""Rows of buckets outside the days the data was measured to hold (definition table
spine.beyond, D59): a question with no period is laid on a calendar of those days, and a row
dated by another date than the one measured, or written since, is of a week or a month past
its end. It keeps its bucket, and what is read along time from it is the bucket just before,
never the nearest row before. Both the compiled SQL (on DuckDB) and the interpreter answer.
Synthetic data."""

from dataclasses import replace
from datetime import date

import pytest
from oracle.engine import differ
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import TimeSpine, walk
from core.query.plan.periods import buckets_in
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
)

ORDERS = "d.orders"
T = date(2026, 9, 27)


def orders(**known):
    """Orders by the day they were placed, the day measured, and the day they were sent."""
    columns = [
        column("placed", "date", "time"),
        column("sent", "date", "time"),
        column("shop", "string", "code"),
        column("amount", "double", "measure"),
    ]
    known = known or {"earliest_date": "2026-07-06", "newest_date": "2026-07-25"}
    return snapshot([table(ORDERS, columns, **known)])


KNOWN = orders()
# By week: of June 22 and 29, the four measured, then none until August 10 and 17.
WEEKS = {
    date(2026, 6, 24): 32.0,
    date(2026, 7, 1): 64.0,
    date(2026, 7, 7): 1.0,
    date(2026, 7, 14): 2.0,
    date(2026, 7, 22): 4.0,
    date(2026, 8, 12): 8.0,
    date(2026, 8, 19): 16.0,
}


def rows(amounts, shop="a") -> dict:
    return {ORDERS: [(day, day, shop, amount) for day, amount in amounts.items()]}


def total(aggregation: str = "sum", **extra) -> Measure:
    if aggregation != "count":
        extra["column"] = "amount"
    return Measure(table=ORDERS, aggregation=aggregation, label=aggregation, **extra)


def along(op: str, of: int = 0, periods: int | None = None) -> Measure:
    return Measure(label=f"{op} {of} {periods}", derive=Derived(op=op, of=of, periods=periods))


def by(grain: str, day: str = "sent", *more: str, fill: bool = False) -> list[Dimension]:
    first = Dimension(table=ORDERS, column=day, label=day, time_grain=grain, fill=fill)
    return [first, *(Dimension(table=ORDERS, column=x, label=x) for x in more)]


def asked(*measures: Measure, dimensions=None, **fields) -> QuerySpec:
    dimensions = dimensions or by("week")
    return QuerySpec(answerable=True, measures=[*measures], dimensions=dimensions, **fields)


def answered(spec: QuerySpec, data: dict, known=KNOWN) -> dict:
    """Each row's figures by its bucket (and what is beside it), once both agree on them."""
    out = differ(known, spec, data)
    assert out.kind == "match", (out.kind, out.detail)
    keys = len(spec.dimensions)
    held = [(*(k.isoformat() if isinstance(k, date) else k for k in r[:keys]),) for r in out.actual]
    return {k[0] if keys == 1 else k: r[keys:] for k, r in zip(held, out.actual, strict=True)}


def spine(spec: QuerySpec, known=KNOWN) -> TimeSpine:
    planned = compile_plan(known, spec, today_is=T)
    assert planned.plan is not None
    [found] = [n for n in walk(planned.plan) if isinstance(n, TimeSpine)]
    return found


# ---- the bucket just before ----------------------------------------------------------


@pytest.mark.parametrize("day", ["placed", "sent"])
def test_a_row_past_the_measured_days_reads_the_week_before_it(day):
    """Written since the data was measured, or dated by the day sent."""
    figures = [total(), along("previous"), along("change_rate"), along("running_total")]
    got = answered(asked(*figures, dimensions=by("week", day)), rows(WEEKS))
    assert got == {
        "2026-06-22": (32.0, None, None, 32.0),
        "2026-06-29": (64.0, 32.0, 1.0, 96.0),
        "2026-07-06": (1.0, 64.0, -63 / 64, 97.0),
        "2026-07-13": (2.0, 1.0, 1.0, 99.0),
        "2026-07-20": (4.0, 2.0, 1.0, 103.0),
        # Three weeks past the last one measured: of the week before it nothing is known.
        "2026-08-10": (8.0, None, None, 111.0),
        "2026-08-17": (16.0, 8.0, 1.0, 127.0),
    }


def test_an_average_is_of_weeks_one_after_another():
    figures = [total(), along("moving_average", periods=2), along("moving_average", periods=3)]
    one = along("moving_average", periods=1)
    got = answered(asked(*figures, one), rows(WEEKS))
    assert {k: v[1:3] for k, v in got.items()} == {
        "2026-06-22": (None, None),
        "2026-06-29": (48.0, None),
        "2026-07-06": (32.5, pytest.approx(97 / 3)),
        "2026-07-13": (1.5, pytest.approx(67 / 3)),
        "2026-07-20": (3.0, pytest.approx(7 / 3)),
        "2026-08-10": (None, None),
        "2026-08-17": (12.0, None),
    }
    assert all(v[0] == v[3] for v in got.values())


def test_a_week_of_the_calendar_with_no_row_is_still_0_and_of_an_average_none():
    """Measured, and nothing happened: what the week after it reads is that 0."""
    fewer = {day: amount for day, amount in WEEKS.items() if day != date(2026, 7, 14)}
    figures = [total(), total("avg"), along("previous", 0), along("previous", 1)]
    got = answered(asked(*figures), rows(fewer))
    assert got["2026-07-20"] == (4.0, 4.0, 0, None)
    assert got["2026-08-10"] == (8.0, 8.0, None, None)
    filled = answered(asked(*figures, dimensions=by("week", fill=True)), rows(fewer))
    assert filled["2026-07-13"] == (0, None, 1.0, 1.0)
    assert "2026-08-03" not in filled


def test_each_group_reads_its_own_weeks():
    """Of a shop with no row in the week before, nothing outside the calendar and 0 on it."""
    b = {date(2026, 7, 22): 5.0, date(2026, 8, 19): 7.0}
    data = {ORDERS: [*rows(WEEKS)[ORDERS], *rows(b, "b")[ORDERS]]}
    got = answered(asked(total(), along("previous"), dimensions=by("week", "sent", "shop")), data)
    assert got["2026-07-20", "b"] == (5.0, 0)
    assert got["2026-08-17", "b"] == (7.0, None)
    assert got["2026-08-17", "a"] == (16.0, 8.0)


@pytest.mark.parametrize(
    "grain, days, before",
    [
        ("day", {"2026-07-31": 1, "2026-08-01": 2, "2026-08-03": 4}, [None, 1, None]),
        ("month", {"2026-08-31": 1, "2026-09-01": 2, "2026-11-30": 4}, [0, 1, None]),
        ("year", {"2025-12-31": 1, "2027-01-01": 2, "2029-06-30": 4}, [None, 0, None]),
    ],
)
def test_the_bucket_before_is_a_day_a_month_or_a_year(grain, days, before):
    amounts = {date.fromisoformat(day): float(amount) for day, amount in days.items()}
    figures = asked(total(), along("previous"), dimensions=by(grain))
    got = answered(figures, rows(amounts))
    assert [v[1] for _, v in sorted(got.items())] == before


def test_what_a_row_computes_is_read_from_the_week_before_as_well():
    mean = Measure(label="mean", derive=Derived(op="ratio", of=0, other=1))
    figures = [total(), total("count"), mean, along("previous", 2), along("change_rate", 2)]
    got = answered(asked(*figures), rows(WEEKS))
    assert got["2026-08-10"][2:] == (8.0, None, None)
    assert got["2026-08-17"][2:] == (16.0, 8.0, 1.0)


# ---- the days a question leaves out --------------------------------------------------


def left_out(*days: str, op: str = "not in") -> list[Condition]:
    value = [*days] if op in ("in", "not in", "between") else days[0]
    return [Condition(table=ORDERS, column="sent", op=op, value=value)]


DAILY = {date(2026, 7, day): float(day) for day in (22, 23, 25, 28, 29, 31)} | {
    date(2026, 8, day): float(day) for day in (2, 3)
}


def test_days_left_out_are_passed_over_on_the_calendar_and_past_it():
    """The 24th of July, on the calendar, and the 1st of August past it, are no days of the
    question: the day before the 25th is the 23rd, and the day before the 2nd the 31st."""
    figures = asked(
        total(),
        along("previous"),
        along("moving_average", periods=2),
        dimensions=by("day"),
        filters=left_out("2026-07-24", "2026-08-01"),
    )
    got = answered(figures, rows(DAILY))
    assert {k: v[1:] for k, v in got.items()} == {
        "2026-07-22": (0, 11.0),
        "2026-07-23": (22.0, 22.5),
        "2026-07-25": (23.0, 24.0),
        "2026-07-28": (None, None),
        "2026-07-29": (28.0, 28.5),
        "2026-07-31": (None, None),
        "2026-08-02": (31.0, 16.5),
        "2026-08-03": (2.0, 2.5),
    }


def test_a_run_of_days_left_out_is_counted_whole_where_it_leaves_the_calendar():
    """From the 24th of July, on the calendar, to the 30th, past its end."""
    run = [f"2026-07-{day}" for day in range(24, 31)]
    figures = asked(total(), along("previous"), dimensions=by("day"), filters=left_out(*run))
    assert spine(figures).skipped == ((date(2026, 7, 24), date(2026, 7, 30)),)
    got = answered(figures, rows(DAILY))
    assert got["2026-07-31"] == (31.0, 23.0)
    assert got["2026-08-02"] == (2.0, None)
    three = asked(
        total(),
        along("moving_average", periods=3),
        dimensions=by("day"),
        filters=left_out(*run),
    )
    assert answered(three, rows(DAILY))["2026-07-31"] == (31.0, pytest.approx(76 / 3))


def test_weeks_wholly_left_out_are_passed_over_and_a_week_in_part_is_not():
    days = [f"2026-07-{day}" for day in range(27, 32)] + ["2026-08-01", "2026-08-02"]
    figures = asked(total(), along("previous"), filters=left_out(*days, "2026-08-05"))
    amounts = {**WEEKS, date(2026, 8, 4): 3.0}
    got = answered(figures, rows(amounts))
    assert spine(figures).skipped == ((date(2026, 7, 27), date(2026, 7, 27)),)
    assert got["2026-08-03"] == (3.0, 4.0)
    assert got["2026-08-10"] == (8.0, 3.0)


def test_the_days_before_the_first_one_kept_are_none_passed_over():
    figures = asked(
        total(),
        along("previous"),
        dimensions=by("day"),
        filters=left_out("2026-07-28", op=">="),
    )
    assert spine(figures).skipped == ()
    got = answered(figures, rows(DAILY))
    assert got["2026-07-28"] == (28.0, None)
    assert got["2026-07-29"] == (29.0, 28.0)


# ---- where it is asked ---------------------------------------------------------------


def test_only_a_calendar_of_the_measured_days_asks_how_far_apart_two_rows_are():
    """A question's own period bounds its rows as it does its calendar, and rows measured by
    no table bound theirs: the row before is of the bucket before, and nothing is asked."""
    figures = (total(), along("previous"), along("moving_average", periods=2))
    july = Period(start=date(2026, 7, 6), end=date(2026, 7, 26))
    within = asked(*figures, dimensions=by("week", "placed"), period=july)
    unmeasured = orders(earliest_date=None, newest_date=None)
    for spec, known in ((within, KNOWN), (asked(*figures), unmeasured)):
        found = spine(spec, known)
        assert (found.beyond, found.skipped) == (False, ())
        assert "DATE_ADD('week', -1, \"d0\")" not in compile_plan(known, spec, today_is=T).sql
        answered(spec, rows(WEEKS), known)
    beyond = asked(*figures)
    assert spine(beyond).beyond
    assert "DATE_ADD('week', -1, \"d0\")" in compile_plan(KNOWN, beyond, today_is=T).sql


def test_a_period_of_another_date_is_laid_on_no_calendar():
    """Orders placed in July by the week they were sent are read along those weeks by a later
    path: a question with a period never has rows outside its calendar."""
    placed = {"table": ORDERS, "column": "placed"}
    july = Period(start=date(2026, 7, 6), end=date(2026, 7, 26), column=placed)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, asked(total(), along("previous"), period=july), today_is=T)
    assert refused.value.code == "plan.unplanned"


def test_a_total_so_far_alone_asks_nothing():
    """It is of every row up to its own, wherever the calendar ends."""
    spec = asked(total(), along("running_total"), filters=left_out("2026-07-24"))
    assert (spine(spec).beyond, spine(spec).skipped) == (True, ())
    assert "DATE_DIFF" not in compile_plan(KNOWN, spec, today_is=T).sql


def test_a_total_so_far_of_no_known_value_is_none_after_weeks_no_row_is_of():
    """Of a sum, of what is made of two figures, and in what is made of it: weeks outside the
    calendar hold no 0 to add, and those of it do."""
    net = Measure(label="net", derive=Derived(op="difference", of=0, other=1))
    left = Measure(label="left", derive=Derived(op="difference", of=1, other=3))
    figures = [total(), total("count"), net, along("running_total", 2), left]
    figures.append(along("running_total"))
    spec = asked(*figures, dimensions=by("week", fill=True))
    data = rows({date(2026, 7, 7): None, date(2026, 7, 29): None, date(2026, 8, 5): 4.0})
    one_week = orders(earliest_date="2026-07-06", newest_date="2026-07-12")
    assert answered(spec, data, one_week) == {
        "2026-07-06": (None, 1, None, None, None, None),
        "2026-07-27": (None, 1, None, None, None, None),
        "2026-08-03": (4, 1, 3, 3, -2, 4),
    }
    assert answered(spec, data) == {
        "2026-07-06": (None, 1, None, None, None, None),
        "2026-07-13": (0, 0, 0, 0, 0, 0),
        "2026-07-20": (0, 0, 0, 0, 0, 0),
        "2026-07-27": (None, 1, None, 0, 1, 0),
        "2026-08-03": (4, 1, 3, 3, -2, 4),
    }


# ---- the calendar's own rules --------------------------------------------------------


def test_rows_are_outside_a_calendar_of_the_measured_days_alone():
    found = spine(asked(total(), along("previous")))
    run = ((date(2026, 8, 1), date(2026, 8, 3)),)
    assert replace(found, skipped=run).skipped == run
    wrong = [
        {"start": None, "end": None},
        {"question_start": date(2026, 7, 1)},
        {"beyond": False, "skipped": run},
        {"skipped": ((date(2026, 8, 3), date(2026, 8, 1)),)},
        {"off": ((date(2026, 7, 3), date(2026, 7, 1)),)},
    ]
    for change in wrong:
        with pytest.raises(PlanBug) as bug:
            replace(found, **change)
        assert bug.value.code == "bug.node"


@pytest.mark.parametrize(
    "first, last, grain, many",
    [
        ("2026-07-24", "2026-07-24", "day", 1),
        ("2026-07-24", "2026-08-02", "day", 10),
        ("2026-07-27", "2026-08-10", "week", 3),
        ("2025-11-01", "2026-02-01", "month", 4),
        ("2024-01-01", "2026-01-01", "year", 3),
    ],
)
def test_how_many_buckets_a_run_holds(first, last, grain, many):
    assert buckets_in(date.fromisoformat(first), date.fromisoformat(last), grain) == many


VISITS, STOCK = "d.visits", "d.stock"


def _two_tables(period: Period | None = None):
    """Orders of three weeks, visits measured from the second of them on, by the week."""
    seen = [column("seen", "date", "time"), column("shop", "string", "code")]
    known = snapshot(
        [
            *orders(earliest_date="2026-07-06", newest_date="2026-07-26").tables,
            table(VISITS, seen, earliest_date="2026-07-13", newest_date="2026-07-26"),
        ]
    )
    held = {
        ORDERS: [(date(2026, 7, d), None, "a", 1.0) for d in (7, 8, 22)],
        VISITS: [(date(2026, 7, 14), "a")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[total("count"), Measure(table=VISITS, aggregation="count", label="visits")],
        dimensions=[Dimension(table=ORDERS, column="placed", time_grain="week", label="week")],
        period=period,
    )
    return known, spec, held


@pytest.mark.parametrize("period", [None, Period(start=date(2026, 7, 6), end=date(2026, 7, 26))])
def test_a_table_measured_from_a_later_day_has_no_count_before_it(period):
    """Orders: two in the first week, none in the second (measured, so 0), one in the third.
    Visits: nothing is known of the first week, before the data; one in the second, none (0) in the
    third."""
    out = differ(*_two_tables(period))
    assert out.kind == "match", (out.kind, out.detail, out.refusal)
    assert [row[-2:] for row in sorted(out.actual)] == [(2, None), (0, 1), (1, 0)]


def test_a_period_begun_before_any_table_was_measured_is_unknown_there():
    """A visit written since in a week before either table's data: of that week's orders nothing is
    known, though no other table was measured any earlier."""
    known, spec, held = _two_tables(Period(start=date(2026, 6, 29), end=date(2026, 7, 26)))
    held[VISITS] = [*held[VISITS], (date(2026, 6, 30), "a")]
    out = differ(known, spec, held)
    assert out.kind == "match", (out.kind, out.detail, out.refusal)
    rows = [row[-2:] for row in sorted(out.actual)]
    assert rows == [(None, 1), (2, None), (0, 1), (1, 0)]


# A shelf counted on two of three days, each item with the day it was put there; the items, each
# with the day it was listed (a column of the shelf's day's name); an order of an item a day.
ITEMS = "d.items"
SHELVES = snapshot(
    [
        table(
            ORDERS,
            [
                column("placed", "date", "time"),
                column("item", "string", "identifier"),
                column("amount", "double", "measure"),
            ],
            earliest_date="2026-07-06",
            newest_date="2026-07-08",
        ),
        table(
            STOCK,
            [
                column("day", "date", "time", partition_key=True),
                column("item", "string", "identifier"),
                column("put_on", "date", "time"),
            ],
            "snapshot",
            temporal_partition_keys=["day"],
            earliest_partition={"day": "2026-07-06"},
            latest_partition={"day": "2026-07-08"},
            key_columns=["day", "item"],
            key_verified=True,
        ),
        table(
            ITEMS,
            [column("item", "string", "identifier"), column("day", "date", "time")],
            "dimension",
            key_columns=["item"],
            key_verified=True,
        ),
    ],
    [join(ORDERS, ITEMS, ["item", "item"]), join(STOCK, ITEMS, ["item", "item"])],
)
ON_SHELVES = {
    ORDERS: [
        (date(2026, 7, 6), "x", 1.0),
        (date(2026, 7, 7), "y", 1.0),
        (date(2026, 7, 8), "x", 1.0),
    ],
    STOCK: [
        (date(2026, 7, 6), "x", date(2026, 7, 6)),
        (date(2026, 7, 8), "x", date(2026, 7, 6)),
        (date(2026, 7, 8), "z", date(2026, 7, 8)),
    ],
    ITEMS: [("x", date(2026, 7, 6)), ("y", date(2026, 7, 7)), ("z", date(2026, 7, 8))],
}
THREE_DAYS = Period(start=date(2026, 7, 6), end=date(2026, 7, 8))


@pytest.mark.parametrize("period", [None, THREE_DAYS])
@pytest.mark.parametrize(
    ("of", "day", "each"),
    [
        # By the day it was counted: of a day it was not, nothing is known.
        (ORDERS, "placed", [(1, 1), (1, None), (1, 2)]),
        (STOCK, "day", [(1, 1), (1, None), (1, 2)]),
        # By the day each was put there, of the newest count: none on the seventh.
        (STOCK, "put_on", [(1, 1), (1, 0), (1, 1)]),
        # By the day its item was listed, that column named as the shelf's own day: the item of
        # the seventh is ordered and is on no shelf; that of the eighth is there and not ordered.
        (ITEMS, "day", [(2, 1), (1, 0), (0, 1)]),
    ],
)
def test_a_day_no_count_was_taken_is_unknown_and_one_nothing_is_of_is_none(of, day, each, period):
    spec = QuerySpec(
        answerable=True,
        measures=[total("count"), Measure(table=STOCK, aggregation="count", label="items")],
        dimensions=[Dimension(table=of, column=day, time_grain="day", label="day")],
        period=period,
    )
    out = differ(SHELVES, spec, ON_SHELVES)
    assert out.kind == "match", (out.kind, out.detail, out.refusal, out.undefined)
    assert [row[-2:] for row in sorted(out.actual)] == each


# ---- a bucket of rows, none of them a figure's own ------------------------------------

OVER_3 = [Condition(table=ORDERS, column="amount", op=">", value="3")]
OF_A = MetricKnowledge(
    id="d.orders.of_a",
    name="of_a",
    label="of a",
    table=ORDERS,
    aggregation="sum",
    target_column="amount",
    time_column="placed",
    filters=[Filter(column="shop", op="=", value="a")],
)
PLACED = ColumnRef(table=ORDERS, column="placed")
AUTUMN = Period(start=date(2026, 7, 1), end=date(2026, 9, 30), column=PLACED)


def two_shops() -> dict:
    """Orders of shop a in two of the weeks measured, of b in the one between and one far past."""
    held = [(7, "a", 7, 1.0), (7, "a", 22, 4.0), (7, "b", 14, 2.0), (8, "b", 12, 8.0)]
    return {ORDERS: [(*[date(2026, m, d)] * 2, shop, amount) for m, shop, d, amount in held]}


@pytest.mark.parametrize("day", ["placed", "sent"])
@pytest.mark.parametrize("fill", [False, True])
def test_a_definition_takes_no_week_of_the_rows_away(day, fill):
    """The week of August is of rows no day was measured to hold: none of them is one the
    definition counts, as none is in the week of July 13, and it is a week of 0 the same."""
    known = KNOWN.model_copy(update={"metrics": [OF_A]})
    spec = asked(Measure(metric=OF_A.id, label="a"), dimensions=by("week", day, fill=fill))
    by_week = {"2026-07-06": 1.0, "2026-07-13": 0, "2026-07-20": 4.0, "2026-08-10": 0}
    assert answered(spec, two_shops(), known) == {k: (v,) for k, v in by_week.items()}
    # Of a period, the same weeks up to its end.
    weeks = Period(start=date(2026, 7, 6), end=date(2026, 7, 26), column=PLACED)
    if day == "placed":
        del by_week["2026-08-10"]
        asked_of = spec.model_copy(update={"period": weeks})
        assert answered(asked_of, two_shops(), known) == {k: (v,) for k, v in by_week.items()}


def test_the_weeks_of_a_table_of_no_first_day_are_of_all_its_rows():
    """Where the first day was never measured the calendar is of the question's rows. A figure's
    own conditions neither shorten it nor take a week or a shop away."""
    known = orders(newest_date="2026-07-25")
    figures = [total(filters=OVER_3), total("count", filters=OVER_3), total("avg", filters=OVER_3)]
    got = answered(asked(*figures, dimensions=by("week", "placed", "shop")), two_shops(), known)
    assert got == {
        ("2026-07-06", "a"): (0, 0, None),
        ("2026-07-13", "b"): (0, 0, None),
        ("2026-07-20", "a"): (4.0, 1, 4.0),
        ("2026-08-10", "b"): (8.0, 1, 8.0),
    }
    every = by("week", "placed", "shop", fill=True)
    filled = answered(asked(figures[1], dimensions=every), two_shops(), known)
    weeks = ["07-06", "07-13", "07-20", "07-27", "08-03", "08-10"]
    counted = {("2026-07-20", "a"), ("2026-08-10", "b")}
    held = {(f"2026-{week}", shop) for week in weeks for shop in "ab"}
    assert filled == {key: (int(key in counted),) for key in held}


@pytest.mark.parametrize(
    ("day", "period", "none"),
    [
        # Whose rows are of the week, whichever day it goes by and however far it was measured.
        ("placed", None, 0),
        ("sent", None, 0),
        # Of the orders placed in the period, however far past it they were sent.
        ("sent", AUTUMN, 0),
        # Of days asked about that the data was not measured to hold, there may be more to come.
        ("placed", AUTUMN, None),
    ],
)
def test_a_week_of_rows_past_the_measured_days_is_0_where_its_rows_are_all_there(day, period, none):
    """How many of the orders of August 10's week are under 5: none of the one there is."""
    under_5 = [Condition(table=ORDERS, column="amount", op="<", value="5")]
    few = total("count").model_copy(update={"label": "few", "filters": under_5})
    figures = [total("count"), few, total(filters=under_5)]
    got = answered(asked(*figures, dimensions=by("week", day), period=period), two_shops(), KNOWN)
    assert {week: held for week, held in got.items() if held[0]} == {
        "2026-07-06": (1, 1, 1.0),
        "2026-07-13": (1, 1, 2.0),
        "2026-07-20": (1, 1, 4.0),
        "2026-08-10": (1, none, none),
    }


def test_a_week_before_the_measured_days_is_read_by_the_period_of_another_date():
    """Orders placed in July by the week they were sent, one dated before the first day measured:
    the period begins before that day too, and the week is 0 all the same."""
    held = [
        (d, date(2026, m, s), shop, 1.0)
        for d, m, s, shop in ((date(2026, 7, 7), 6, 24, "b"), (date(2026, 7, 8), 7, 9, "a"))
    ]
    of_a = [Condition(table=ORDERS, column="shop", op="=", value="a")]
    figures = [total("count"), total("count").model_copy(update={"label": "a", "filters": of_a})]
    for first in (date(2026, 7, 1), date(2026, 7, 7)):
        july = Period(start=first, end=date(2026, 7, 25), column=PLACED)
        got = answered(asked(*figures, period=july), {ORDERS: held}, KNOWN)
        assert got == {"2026-06-22": (1, 0), "2026-07-06": (1, 1)}


@pytest.mark.parametrize("measured", [True, False])
def test_the_days_a_shelf_was_counted_on_bound_none_of_its_other_dates(measured):
    """By the day each item was put there, every day filled: from the first of the items' days to
    their last, never to the day the shelf was last counted, whether or not the first day it was
    counted on is known."""
    known = SHELVES.model_copy(deep=True)
    if not measured:
        known.tables[1].earliest_partition = {}
    held = {
        **ON_SHELVES,
        STOCK: [
            (date(2026, 7, 8), "x", date(2026, 6, 29)),
            (date(2026, 7, 8), "y", date(2026, 7, 2)),
            (date(2026, 7, 8), "z", date(2026, 7, 2)),
        ],
    }
    first = Condition(table=STOCK, column="item", op="=", value="x")
    items = Measure(table=STOCK, aggregation="count", label="items")
    of_x = items.model_copy(update={"label": "x", "filters": [first]})
    put_on = Dimension(table=STOCK, column="put_on", time_grain="day", label="day", fill=True)
    spec = QuerySpec(answerable=True, measures=[items, of_x], dimensions=[put_on])
    assert answered(spec, held, known) == {
        "2026-06-29": (1, 1),
        "2026-06-30": (0, 0),
        "2026-07-01": (0, 0),
        "2026-07-02": (2, 0),
    }
    assert spine(spec, known).start is None
    # Nothing is said of it as not measured yet: measuring the shelf's days would not bound it.
    planned = compile_plan(known, spec, today_is=T)
    assert "period.spine_from_rows" not in [n.code for n in planned.notes]


def test_a_shelf_by_the_day_it_was_counted_is_laid_on_the_days_measured():
    """Every day it was counted from the first to the last, whichever item is asked of: 0 of one
    that was not there yet, and nothing known of the day between, when no count was taken."""
    of_z = Condition(table=STOCK, column="item", op="=", value="z")
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=STOCK, aggregation="count", label="items")],
        dimensions=[Dimension(table=STOCK, column="day", time_grain="day", label="day", fill=True)],
        filters=[of_z],
    )
    assert answered(spec, ON_SHELVES, SHELVES) == {
        "2026-07-06": (0,),
        "2026-07-07": (None,),
        "2026-07-08": (1,),
    }
