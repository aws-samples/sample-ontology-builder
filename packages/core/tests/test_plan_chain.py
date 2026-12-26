"""Figures made of figures made of others (definition table derive.chain, D58): a rate of what
two sums come to, how a rate moved from the month before, the share of a net amount, the gap
between two places. Each is made after every figure it reads, in whatever order they are
written, and read as the answer's row holds it: of no value where one it reads has none or a
divisor is 0. What adds up over other rows too (a share, a total so far) reads amounts made by
sums and differences alone, and what is read along time a figure each bucket's row computes of
its own counted ones. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.check import check_i5, project_of
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import (
    Derive,
    DerivedFigure,
    Observed,
    TimeSpine,
    Trim,
    Window,
    WindowFigure,
    walk,
)
from core.query.plan.render import describe
from core.query.spec import DERIVE_STEPS, Measure, QuerySpec, comes_to, made_from

sys.path.insert(0, str(Path(__file__).parent))
import test_plan_derived as events
from test_plan_formula import DAY, DEALS, MONTH, WON, by_rep, computed
from test_plan_ranks import KNOWN, REP, ROWS, TEAM, T, answered, place, spec, total
from test_query_semantics import column, snapshot, table


def two(op: str, of: int, other: int | None = None, label: str = "", **extra) -> dict:
    derive = {"op": op, "of": of, "other": other, **extra}
    return {"label": label or f"{op} {of} {other}", "derive": derive}


def layers(planned) -> list[list[str]]:
    """The figures each Derive makes, the first made first."""
    found = [[f.name for f in n.figures] for n in walk(planned.plan) if isinstance(n, Derive)]
    return found[::-1]


# ---- one on another ------------------------------------------------------------------


def test_a_rate_of_what_two_and_three_figures_come_to():
    """The part of a team's deals and amount: sums on sums, then the ratio of the last of them."""
    least = total("least", aggregation="min")
    most = total("most", aggregation="max")
    made = [two("sum", 0, 1), two("sum", 4, 1), two("difference", 5, 0), two("ratio", 6, 4)]
    planned, got = answered(spec(total(), DEALS, least, most, *made, dimensions=[TEAM]))
    # Team A: 350 of 5 deals, its deals 40 to 95; B: 210 of 4, 50 to 90.
    assert got == [
        ("A", 350.0, 5, 40.0, 95.0, 355.0, 360.0, 10.0, pytest.approx(10 / 355)),
        ("B", 210.0, 4, 50.0, 90.0, 214.0, 218.0, 8.0, pytest.approx(8 / 214)),
    ]
    assert layers(planned) == [["m4"], ["m5"], ["m6"], ["m7"]]


def test_what_is_made_of_no_later_one_is_made_with_it():
    """A layer of rows for each step, not for each figure."""
    made = [two("ratio", 0, 1), two("ratio", 1, 0), two("difference", 2, 3), two("ratio", 2, 3)]
    planned, got = answered(spec(total(), DEALS, *made, dimensions=[TEAM]))
    assert layers(planned) == [["m2", "m3"], ["m4", "m5"]]
    assert got[0] == ("A", 350.0, 5, 70.0, 5 / 350, 70 - 5 / 350, 4900.0)


def test_each_is_made_after_what_it_reads_wherever_it_is_written():
    first = [two("ratio", 1, 3, "q"), two("sum", 2, 3, "s"), total(), DEALS]
    last = [total(), DEALS, two("sum", 0, 1, "s"), two("ratio", 2, 1, "q")]
    _, before = answered(spec(*first))
    _, after = answered(spec(*last))
    assert [(rep, q, s) for rep, q, s, *_ in before] == [(rep, q, s) for rep, _, _, s, q in after]
    assert before[0] == ("R1", 51.0, 102.0, 100.0, 2)


def test_a_formula_is_made_after_the_last_figure_it_reads_as_after_the_first():
    part = computed(("m0", "/", "m2"), "part")
    planned, got = answered(spec(total(), DEALS, two("sum", 0, 1), part, dimensions=[TEAM]))
    assert layers(planned) == [["m2"], ["m3"]]
    assert got == [
        ("A", 350.0, 5, 355.0, pytest.approx(350 / 355)),
        ("B", 210.0, 4, 214.0, pytest.approx(210 / 214)),
    ]


def test_each_step_is_made_once_however_many_are_made_of_it():
    """Each of the two before it: written into one another, the last would be two million
    sums. A layer for each is one select for each."""
    steps = [two("sum", n, n + 1) for n in range(DERIVE_STEPS)]
    planned, got = answered(spec(WON, DEALS, *steps, dimensions=[TEAM]))
    a, b = [4, 5], [2, 4]
    for made in (a, b):
        while len(made) < DERIVE_STEPS + 2:
            made.append(made[-2] + made[-1])
    assert sorted(got) == [("A", *a), ("B", *b)]
    assert planned.sql.count("SELECT") <= DERIVE_STEPS + 4


def test_no_value_where_a_figure_under_it_has_none_or_a_divisor_is_0():
    """R8's one deal has no amount; every rep but R1 has one deal, so none beside the first."""
    beside = [two("difference", 1, 1, "none"), two("ratio", 0, 2, "over none")]
    made = [*beside, two("sum", 0, 1), two("difference", 3, 4), two("ratio", 4, 1)]
    _, got = answered(spec(total(), DEALS, *made))
    rows = {row[0]: row[3:] for row in got}
    # Of a divisor of 0: none, and none of what is made of it.
    assert rows["R1"] == (0, None, 102.0, None, 51.0)
    assert rows["R8"] == (0, None, None, None, None)


def test_a_change_between_two_rates_and_a_formula_of_them():
    each = [two("ratio", 0, 1, "won rate"), two("ratio", 1, 0, "deals a win")]
    formula = computed((("m3", "-", 1), "*", ("m2", "*", 100)), "left")
    asked = spec(WON, DEALS, *each, two("change_rate", 2, 3), formula, dimensions=[TEAM])
    planned, got = answered(asked)
    a, b = (4 / 5, 5 / 4), (2 / 4, 4 / 2)
    assert got == [
        ("A", 4, 5, *a, pytest.approx((a[0] - a[1]) / a[1]), pytest.approx(20.0)),
        ("B", 2, 4, *b, pytest.approx((b[0] - b[1]) / b[1]), pytest.approx(50.0)),
    ]
    [said] = [n.params for n in planned.notes if n.code == "measure.formula"]
    assert said["formula"] == "(deals a win - 1) * (won rate * 100)"


def test_a_whole_number_made_of_whole_numbers_stays_one():
    asked = spec(WON, DEALS, two("sum", 0, 1), two("difference", 2, 0), two("ratio", 3, 2))
    planned, _ = answered(asked)
    types = [o.sql_type for o in project_of(planned.plan).outputs]
    assert types == ["VARCHAR", *["BIGINT"] * 4, "DOUBLE"]


# ---- what adds others up, and the places among the rows ------------------------------


def test_a_share_of_a_net_amount_and_what_is_made_of_the_share():
    net = two("difference", 0, 1, "net")
    share = two("share", 2, label="share")
    _, got = answered(spec(total(), DEALS, net, share, two("ratio", 3, 1), dimensions=[TEAM]))
    # The net of the two teams: 345 and 206, 551 together.
    assert [row[3:] for row in got] == [
        (345.0, pytest.approx(345 / 551), pytest.approx(345 / 551 / 5)),
        (206.0, pytest.approx(206 / 551), pytest.approx(206 / 551 / 4)),
    ]
    within = two("share", 2, label="share", within=1)
    _, got = answered(spec(total(), DEALS, net, within, dimensions=[REP, TEAM]))
    assert {row[0]: row[-1] for row in got}["R2"] == pytest.approx(94 / 345)


def test_the_places_by_two_rates_and_the_gap_between_them():
    """A place is taken when every figure of the rows is made, and read as any other after."""
    rates = [two("ratio", 0, 1), two("ratio", 1, 0)]
    places = [place("rank", 2, label="by rate"), place("rank", 3, label="by other")]
    gap = two("difference", 4, 5)
    planned, got = answered(spec(total(), DEALS, *rates, *places, gap, two("ratio", 6, 1)))
    assert layers(planned) == [["m2", "m3"], ["m4", "m5"], ["m6"], ["m7"]]
    # R1's rate, 100 over two deals, is the lowest with R7's 50.
    assert {row[0]: row[5:] for row in got} == {
        "R1": (6, 1, 5, 2.5),
        "R2": (1, 7, -6, -6.0),
        "R3": (2, 6, -4, -4.0),
        "R4": (3, 5, -2, -2.0),
        "R5": (4, 3, 1, 1.0),
        "R6": (4, 3, 1, 1.0),
        "R7": (6, 1, 5, 5.0),
        "R8": (None, None, None, None),
    }


def test_a_place_by_what_two_places_make_is_taken_after_it():
    asked = spec(total(), DEALS, place("rank", 0), place("dense_rank", 1), two("sum", 0, 1))
    planned, _ = answered(asked)
    assert layers(planned) == [["m4"], ["m2", "m3"]]
    gap = [two("ratio", 2, 3, "gap"), place("rank", 5, label="by gap")]
    planned, got = answered(asked.model_copy(update={"measures": [*asked.measures, *_read(gap)]}))
    assert layers(planned) == [["m4"], ["m2", "m3"], ["m5"], ["m6"]]
    # The place by the amount over that by the deals: 7 over 2 of R7, 1 over 1 of R1.
    placed = {"R7": 1, "R5": 2, "R6": 2, "R4": 4, "R3": 5, "R1": 6, "R2": 6, "R8": None}
    assert by_rep(got) == placed
    # A place by a day is a number: R1's last deal is the latest, its amount the most.
    last = total("last", column="closed_on", aggregation="max")
    late = [place("rank", 0), place("rank", 1, label="late"), two("difference", 3, 2, "later")]
    _, got = answered(spec(total(), last, *late))
    assert {rep: n for rep, n in by_rep(got).items() if rep in ("R1", "R2", "R7")} == {
        "R1": 0,
        "R2": 5,
        "R7": -5,
    }


def _read(written: list[dict]) -> list[Measure]:
    return [Measure.model_validate(m) for m in written]


# ---- along time ----------------------------------------------------------------------


def monthly(*made: dict, dims: list | None = None, period=events.FEB_MAR, **extra) -> QuerySpec:
    base = [events.TOTAL, events.ROWS]
    return events.spec([*base, *_read(list(made))], dims or [events.month()], period, **extra)


def test_a_rate_is_read_in_the_month_before_as_that_month_computes_it():
    rate = two("ratio", 0, 1, "rate")
    asked = monthly(rate, two("previous", 2), two("change_rate", 2), two("difference", 2, 3))
    got, _ = events.answer(asked)
    # January: 107 of two rows, before the question; February 10 of one; March 35 of two.
    assert got == [
        (date(2026, 2, 1), 10.0, 1, 10.0, 53.5, round(10 / 53.5 - 1, 6), -43.5),
        (date(2026, 3, 1), 35.0, 2, 17.5, 10.0, 0.75, 7.5),
    ]
    planned = events.compiled(asked, rewrite=False)
    # The rate on every bucket, the one before the question's too; then what is read back, the
    # question's own buckets, and what is made of what was read.
    below, above = [n for n in walk(planned.plan) if isinstance(n, Derive)][::-1]
    assert [f.name for f in below.figures] == ["m2"] and isinstance(below.input, TimeSpine)
    assert [f.name for f in above.figures] == ["m5"] and isinstance(above.input, Observed)
    assert isinstance(above.input.input, Trim)
    [window] = [n for n in walk(planned.plan) if isinstance(n, Window)]
    assert window.input is below and {f.of for f in window.figures} == {"m2"}


def test_a_net_amount_runs_up_and_is_averaged_over_the_months():
    net, running = two("difference", 0, 1, "net"), two("running_total", 2)
    mean = two("moving_average", 2, periods=2)
    got, _ = events.answer(monthly(net, running, mean, two("ratio", 4, 3)))
    # January's net of 105 is in the average of two months and in no total of the question's.
    assert got == [
        (date(2026, 2, 1), 10.0, 1, 9.0, 9.0, 57.0, round(57 / 9, 6)),
        (date(2026, 3, 1), 35.0, 2, 33.0, 42.0, 21.0, 0.5),
    ]
    by_kind = [events.month(), events.KIND]
    got, _ = events.answer(monthly(net, running, mean, dims=by_kind))
    assert sorted(got) == [
        (date(2026, 2, 1), "A", 10.0, 1, 9.0, 9.0, 54.0),
        (date(2026, 3, 1), "A", 30.0, 1, 29.0, 38.0, 19.0),
        (date(2026, 3, 1), "C", 5.0, 1, 4.0, 4.0, 2.0),
    ]


def test_what_an_amount_was_before_and_so_far_is_added_to_it():
    """A sum of its own row alone: of two days, and of the total so far."""
    along = [two("previous", 0), two("running_total", 0)]
    days = {"start": date(2026, 7, 1), "end": date(2026, 7, 9)}
    made = [two("sum", 0, 1), two("sum", 2, 0)]
    _, got = answered(spec(total(), *along, *made, dimensions=[DAY], period=days))
    # The deal of the 7th has no amount: none of that day, nor of it and the next.
    assert [(row[1], row[4], row[5]) for row in got][1:] == [
        (70.0, 130.0, 200.0),
        (95.0, 165.0, 320.0),
        (90.0, 185.0, 405.0),
        (85.0, 175.0, 485.0),
        (70.0, 155.0, 540.0),
        (None, None, None),
        (50.0, None, 570.0),
        (40.0, 90.0, 600.0),
    ]


def test_a_total_so_far_of_an_amount_and_a_count_starts_where_both_are_known():
    """R8's first deal has no amount, so the two make nothing on its day and there is no total up
    to it: the days before it, of no deal, are none of R8's and add no 0 (D10)."""
    later = ("d10", "R8", "B", "won", 30.0, date(2026, 7, 9))
    days = {"start": date(2026, 7, 1), "end": date(2026, 7, 9)}
    made = [two("sum", 0, 1), two("running_total", 2)]
    asked = spec(total(), DEALS, *made, dimensions=[DAY, REP], period=days)
    _, got = answered(asked, rows={"crm.deals": [*ROWS["crm.deals"], later]})
    assert [row[2:] for row in got if row[1] == "R8"] == [
        (None, 1, None, None),
        (30.0, 1, 31.0, 31.0),
    ]
    assert [row[2:] for row in got if row[1] == "R1"] == [
        (60.0, 1, 61.0, 61.0),
        (40.0, 1, 41.0, 102.0),
    ]


def test_a_month_one_of_its_figures_is_not_known_in_is_in_no_average_of_what_they_make():
    """The visits are held up to the 2nd of March, the events after it too."""
    held = events.VISITS.model_copy(update={"newest_date": "2026-03-02"})
    known = snapshot([events.EVENTS, held, events.TAKEN])
    rows = {
        "x.events": [
            events.event(date(2026, 2, 3), "A", 10.0),
            events.event(date(2026, 3, 3), "A", 30.0),
            events.event(date(2026, 4, 3), "A", 50.0),
        ],
        "x.visits": [(date(2026, 2, 20), "u1"), (date(2026, 3, 2), "u1")],
    }
    sides = [events.TOTAL, events.VISITED]
    made = _read([two("difference", 0, 1, "net"), two("moving_average", 2, periods=2)])
    spring = events.Period(start=date(2026, 3, 1), end=date(2026, 4, 30))
    asked = events.spec([*sides, *made], [events.month()], spring)
    got, _ = events.answer(asked, rows, known)
    assert got == [
        (date(2026, 3, 1), 30.0, 1, 29.0, 19.0),
        (date(2026, 4, 1), 50.0, None, None, None),
    ]
    alone = _read([two("moving_average", 0, periods=2)])
    got, _ = events.answer(events.spec([*sides, *alone], [events.month()], spring), rows, known)
    assert [row[-1] for row in got] == [20.0, 40.0]
    # Measured to February, a visit of March is counted, but March is no month held of them.
    before = events.VISITS.model_copy(update={"newest_date": "2026-02-28"})
    got, _ = events.answer(asked, rows, snapshot([events.EVENTS, before, events.TAKEN]))
    assert got[0] == (date(2026, 3, 1), 30.0, 1, 29.0, None)


def test_a_month_before_a_table_s_first_day_is_unknown_beside_another_table_s_rows():
    """February has events and is before the first day visits were kept: not 0 visits, for a
    figure of them alone or for one made of both."""
    kept = {"temporal_partition_keys": ["day"], "latest_partition": {"day": "2026-04-30"}}
    kept["earliest_partition"] = {"day": "2026-03-01"}
    known = snapshot([events.EVENTS, events.VISITS.model_copy(update=kept), events.TAKEN])
    rows = {
        "x.events": [events.event(date(2026, m, 3), "A", 10.0 * m) for m in (2, 3, 4)],
        "x.visits": [(date(2026, 3, 2), "u1"), (date(2026, 4, 2), "u1")],
    }
    sides = [events.TOTAL, events.VISITED, *_read([two("difference", 0, 1)])]
    before = _read([two("previous", 1), two("previous", 2)])
    spring = events.Period(start=date(2026, 3, 1), end=date(2026, 4, 30))
    asked = events.spec([*sides, *before], [events.month()], spring)
    got, _ = events.answer(asked, rows, known)
    assert got == [
        (date(2026, 3, 1), 30.0, 1, 29.0, None, None),
        (date(2026, 4, 1), 40.0, 1, 39.0, 1, 29.0),
    ]


def test_a_total_so_far_has_no_value_before_the_first_month_shown_its_count_is_known_in():
    """Counted to the end of February, of no row then: March is the first month shown, of rows
    another table has or of rows none of which hold the count's condition (D10)."""
    held = {"newest_date": "2026-02-28"}
    counted = [events.TOTAL, events.VISITED]
    visits = events.VISITS.model_copy(update=held)
    rows = {"x.events": [events.event(date(2026, 3, 3), "B", 30.0)], "x.visits": []}
    so_far = _read([two("running_total", 1)])
    got, _ = events.answer(
        events.spec([*counted, *so_far], [events.month()]),
        rows,
        snapshot([events.EVENTS, visits, events.TAKEN]),
    )
    assert got == [(date(2026, 3, 1), 30.0, None, None)]
    kind = events.Condition(table="x.events", column="kind", op="=", value="A")
    of_a_kind = events.ROWS.model_copy(update={"label": "A", "filters": [kind]})
    got, _ = events.answer(
        events.spec([events.TOTAL, of_a_kind, *so_far], [events.month()]),
        rows,
        snapshot([events.EVENTS.model_copy(update=held), events.TAKEN]),
    )
    assert got == [(date(2026, 3, 1), 30.0, None, None)]


def test_an_average_over_the_months_of_whole_numbers_is_a_fraction():
    counted = [events.ROWS, events.ROWS.model_copy(update={"label": "건수 둘"})]
    kept = events.Condition(table="x.events", column="kind", op="!=", value="B")
    counted[1] = counted[1].model_copy(update={"filters": [kept]})
    made = _read([two("sum", 0, 1), two("moving_average", 2, periods=2)])
    asked = events.spec([*counted, *made], [events.month()])
    got, _ = events.answer(asked)
    # Two rows and one in January, one and one in February, two and two in March.
    assert [row[1:] for row in got] == [(1, 1, 2, 2.5), (2, 2, 4, 3.0)]
    # Read as a DOUBLE: Trino cuts the average of exact numbers to their own places.
    assert 'AVG(CAST("m2" AS DOUBLE))' in events.compiled(asked).sql


# ---- what is done with it ------------------------------------------------------------


def test_the_rows_are_first_by_the_last_of_them_when_no_order_is_asked():
    """The rate, not the sums it is made of; of two that nothing is made of, the first."""
    sums = [two("sum", 0, 1), two("difference", 0, 1)]
    planned, _ = answered(spec(total(), DEALS, *sums, two("ratio", 2, 3)))
    assert "ORDER BY 6 DESC" in planned.sql  # after the group, the two and the two of them
    planned, _ = answered(spec(total(), DEALS, *sums))
    assert "ORDER BY 4 DESC" in planned.sql
    # A share and a figure read along time are made of others and are not the answer's final one.
    planned, _ = answered(spec(total(), DEALS, sums[0], two("share", 2, label="part")))
    assert "ORDER BY 4 DESC" in planned.sql


def test_it_cuts_keeps_labels_and_is_shown_rounded():
    rate = {**two("ratio", 0, 1, "rate"), "decimals": 0}
    twice = {**two("difference", 2, 1, "less"), "decimals": 1}
    named = {"figure": {"measure": 3, "op": ">=", "value": 88.5}}
    asked = spec(
        total(),
        DEALS,
        rate,
        twice,
        {"label": "size", "labels": {"branches": [{"when": named, "label": "big"}]}},
        compare=[{"measure": 3, "op": ">", "value": 49}],
        top={"n": 4, "measure": 3},
        sort={"measure": 3, "lowest": True},
    )
    _, got = answered(asked)
    assert got == [
        ("R2", 95.0, 1, 95.0, 94.0, "big"),
        ("R3", 90.0, 1, 90.0, 89.0, "big"),
        ("R4", 85.0, 1, 85.0, 84.0, None),
        ("R5", 70.0, 1, 70.0, 69.0, None),
    ]
    # Computed of the values, not of what is shown of them.
    third = {**two("ratio", 1, 0, "third"), "decimals": 0}
    _, got = answered(spec(DEALS, WON, third, two("sum", 0, 1), two("ratio", 2, 3)))
    assert by_rep(got)["R1"] == pytest.approx(1 / 4)
    _, got = answered(spec(WON, DEALS, third, two("ratio", 2, 1), dimensions=[TEAM]))
    assert by_rep(got) == {"A": pytest.approx(5 / 4 / 5), "B": pytest.approx(2 / 4)}


def test_inside_an_inner_query_and_outside_one():
    rate = [two("sum", 0, 1, "sum"), two("ratio", 2, 1, "rate")]
    each = {"measures": [total(), DEALS, *rate], "dimensions": [REP, TEAM]}
    outer = [
        {"table": "over", "aggregation": "avg", "column": "m3", "label": "mean"},
        {"table": "over", "aggregation": "count", "label": "reps"},
        {"table": "over", "aggregation": "sum", "column": "m2", "label": "sums"},
        two("ratio", 2, 1, "a rep"),
        two("difference", 3, 0, "apart"),
    ]
    team = {"table": "over", "column": "d1", "label": "team"}
    _, got = answered(spec(*outer, over=each, dimensions=[team]))
    # Team A's reps: 102 over 2 deals, 96, 86 and 71 over one; B's: 91, 71, 51 and one of none.
    assert got == [
        ("A", 76.0, 4, 355.0, 88.75, 12.75),
        ("B", 71.0, 4, 213.0, 53.25, -17.75),
    ]


def test_a_whole_number_of_an_inner_query_is_one_outside():
    """Counts added and taken away one on another are counts still; with an amount, or a rate of
    two of them, none."""
    counted = (two("sum", 0, 1), two("difference", 2, 0), two("sum", 3, 2))
    apart = (two("ratio", 0, 1), two("difference", 2, 1), two("difference", 3, 0))
    team = {"table": "over", "column": "d1", "label": "team"}

    def of(first: dict, made: tuple[dict, ...] = counted) -> str:
        each = {"measures": [first, DEALS, *made], "dimensions": [REP, TEAM]}
        most = {"table": "over", "aggregation": "max", "column": "m4", "label": "most"}
        planned, _ = answered(spec(most, over=each, dimensions=[team]))
        return project_of(planned.plan).outputs[-1].sql_type

    assert (of(WON), of(total("won")), of(WON, apart)) == ("BIGINT", "DOUBLE", "DOUBLE")


@pytest.mark.parametrize(
    "first, second, outside",
    [
        ("seats", "floor", "BIGINT"),  # whole numbers of two sizes
        ("price", "fee", "DECIMAL(12,2)"),
        ("price", "rate", "DOUBLE"),
    ],
)
def test_what_is_left_of_two_inner_figures_is_of_their_one_type(first, second, outside):
    """A number with a point of its own keeps it, twice taken away from too."""
    kinds = {"price": "decimal(12,2)", "fee": "decimal(12,2)", "rate": "decimal(5,4)"}
    kinds |= {"seats": "int", "floor": "smallint"}
    amounts = [column(name, kind, "measure") for name, kind in kinds.items()]
    keys = [column(name, "string", "code") for name in ("rep_id", "team")]
    most = [total(f"most {x}", column=x, aggregation="max") for x in (first, second)]
    left = [two("difference", 0, 1), two("difference", 2, 1)]
    each = {"measures": [*most, *left], "dimensions": [REP, TEAM]}
    top = {"table": "over", "aggregation": "max", "column": "m3", "label": "top"}
    asked = spec(top, over=each, dimensions=[{"table": "over", "column": "d1", "label": "team"}])
    known = snapshot([table("crm.deals", [*keys, *amounts])])
    planned = compile_plan(known, asked, today_is=T)
    assert project_of(planned.plan).outputs[-1].sql_type == outside


def test_a_figure_over_every_row_is_read_beside_them():
    """A team's part of all, and how far that is from its part of the deals."""
    everyone, all_deals = total("all", overall={}), {**DEALS, "label": "all deals", "overall": {}}
    parts = [two("ratio", 0, 2), two("ratio", 1, 3), two("difference", 4, 5)]
    _, got = answered(spec(total(), DEALS, everyone, all_deals, *parts, dimensions=[TEAM]))
    assert by_rep(got) == {
        "A": pytest.approx(350 / 560 - 5 / 9),
        "B": pytest.approx(210 / 560 - 4 / 9),
    }
    # Placed by its part of all, beside a share of the amounts alone: each is of its groups.
    beside = [two("ratio", 0, 1), place("rank", 2), two("share", 0)]
    _, got = answered(spec(total(), everyone, *beside, dimensions=[TEAM]))
    assert [(team, place_, part) for team, *_, place_, part in got] == [
        ("A", 1, pytest.approx(350 / 560)),
        ("B", 2, pytest.approx(210 / 560)),
    ]
    with pytest.raises(PlanRefusal) as refused:
        # Its share is of every group again: a figure over every row is no group's.
        compile_plan(
            KNOWN,
            spec(total(), everyone, two("difference", 0, 1), two("share", 2), dimensions=[TEAM]),
            today_is=T,
        )
    assert refused.value.code == "overall.along"


def test_the_explain_tree_says_each_step():
    planned, _ = answered(spec(WON, DEALS, two("sum", 0, 1), two("ratio", 2, 1)))
    made = [describe(n)["figures"] for n in walk(planned.plan) if isinstance(n, Derive)]
    assert made == [["m3=ratio(m2, m1)"], ["m2=sum(m0, m1)"]]


# ---- what is refused -----------------------------------------------------------------


def long(steps: int) -> QuerySpec:
    """The deals added on to the amount so many times, each time on the one before."""
    made = [two("sum", i + 1 if i else 0, 1, f"s{i + 1}") for i in range(steps)]
    return spec(total(), DEALS, *made)


def chains_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    last = {"table": "crm.deals", "column": "closed_on", "aggregation": "max", "label": "last"}
    first = {**last, "aggregation": "min", "label": "first"}
    pair = [two("ratio", 2, 0, "one"), two("sum", 1, 0, "other")]
    each = {"measures": [total(), *pair], "dimensions": [REP]}
    mean = {"table": "over", "aggregation": "avg", "column": "m1", "label": "mean"}
    rate = two("ratio", 0, 1, "rate")
    return [
        (spec(total(), *pair), KNOWN),
        (spec(mean, over=each, dimensions=[]), KNOWN),
        (spec(total(), two("sum", 0, 1), two("ratio", 1, 9, "missing")), KNOWN),
        (long(DERIVE_STEPS + 1), KNOWN),
        (spec(first, last, two("difference", 1, 0, "days")), KNOWN),
        (spec(total(), DEALS, rate, two("share", 2, label="part")), KNOWN),
        (spec(total(), DEALS, rate, two("sum", 0, 2, "added")), KNOWN),
        (spec(total(), DEALS, two("share", 0), two("sum", 1, 2, "added")), KNOWN),
        (spec(total(), DEALS, rate, two("running_total", 2), dimensions=[DAY]), KNOWN),
        (spec(total(), two("previous", 0), two("share", 1), dimensions=[DAY]), KNOWN),
        (spec(total(), last, two("sum", 1, 0, "added")), KNOWN),
        (spec(last, two("share", 0)), KNOWN),
        (spec(last, two("running_total", 0), dimensions=[DAY]), KNOWN),
    ]


def test_each_refusal_is_said_by_its_code_and_what_it_names():
    said = []
    for s, known in chains_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        said.append((refused.value.code, {k: str(v) for k, v in refused.value.params.items()}))
    of = {"derive.not_additive": ("measure", "of")}
    assert [(code, {k: p[k] for k in of.get(code, p)}) for code, p in said] == [
        ("derive.cycle", {"measure": "one"}),
        ("derive.cycle", {"measure": "one"}),
        ("derive.of", {"measure": "missing", "ref": "9"}),
        ("derive.too_deep", {"measure": f"s{DERIVE_STEPS + 1}", "steps": str(DERIVE_STEPS)}),
        ("derive.formula_kind", {"measure": "days", "of": "last", "kind": "date"}),
        ("derive.not_additive", {"measure": "part", "of": "rate"}),
        ("derive.not_additive", {"measure": "added", "of": "rate"}),
        ("derive.not_additive", {"measure": "added", "of": "share 0 None"}),
        ("derive.not_additive", {"measure": "running_total 2 None", "of": "rate"}),
        ("derive.not_additive", {"measure": "share 1 None", "of": "previous 0 None"}),
        # A day is no number, and no amount either: the reason that names what to do is said.
        ("derive.not_additive", {"measure": "added", "of": "last"}),
        ("derive.not_additive", {"measure": "share 0 None", "of": "last"}),
        ("derive.not_additive", {"measure": "running_total 0 None", "of": "last"}),
    ]


def test_as_many_steps_as_a_formula_holds_operations_are_made():
    assert DERIVE_STEPS == 32
    planned, got = answered(long(DERIVE_STEPS))
    assert len(layers(planned)) == DERIVE_STEPS
    assert by_rep(got)["R1"] == 100 + 2 * DERIVE_STEPS


@pytest.mark.parametrize(
    "first", [two("previous", 0), two("change_rate", 0), two("share", 0), place("rank", 0)]
)
@pytest.mark.parametrize("second", ["previous", "change_rate", "moving_average"])
def test_what_is_read_along_time_of_another_read_so_is_not_planned(first, second):
    """Nor of a share or a place: in its other buckets those are of other rows."""
    more = {"periods": 2} if second == "moving_average" else {}
    between = two("ratio", 2, 1, "between")
    for made in ([two(second, 2, **more)], [between, two(second, 3, **more)]):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(
                KNOWN,
                spec(total(), DEALS, first, *made, dimensions=[DAY], period=MONTH),
                today_is=T,
            )
        assert refused.value.code == "plan.unplanned"
        assert refused.value.params == {"field": f"measures[{len(made) + 2}].derive"}


# ---- the plan's own rules ------------------------------------------------------------


def test_the_plan_adds_up_no_figure_that_is_no_amount():
    """What the resolver refuses is no plan either, if one were built (I5)."""
    planned, _ = answered(spec(total(), DEALS, two("sum", 0, 1), two("ratio", 0, 1)))
    [below] = [n for n in walk(planned.plan) if isinstance(n, Derive)]

    def over(op: str, of: str, other: str | None = None) -> Derive:
        figures = (DerivedFigure(name="x", op=op, of=of, other=other),)
        return Derive(input=below, figures=figures)

    check_i5(over("share", "m2"))
    check_i5(over("sum", "m2", "m0"))
    for wrong in (over("share", "m3"), over("sum", "m2", "m3"), over("sum", "m3", "m0")):
        with pytest.raises(PlanBug) as bug:
            check_i5(wrong)
        assert (bug.value.code, bug.value.params["measure"]) == ("bug.additive", "m3")


def test_the_plan_adds_to_its_own_row_what_an_amount_was_before_and_so_far():
    """And no rate or mean of it, and shares none of them out: over other rows those are of
    other buckets (I5)."""
    along = [two("previous", 0), two("running_total", 0), two("change_rate", 0)]
    mean = total("mean", aggregation="avg")
    rolled = [two("moving_average", 0, periods=2), mean, two("previous", 6)]
    asked = spec(total(), DEALS, *along, *rolled, dimensions=[DAY], period=MONTH)
    planned, _ = answered(asked)
    below = next(n for n in walk(planned.plan) if isinstance(n, Window))

    def over(op: str, of: str, other: str | None = None) -> Derive:
        figures = (DerivedFigure(name="x", op=op, of=of, other=other),)
        return Derive(input=below, figures=figures)

    for right in (("m2", "m0"), ("m1", "m3"), ("m2", "m3")):
        check_i5(over("sum", *right))
    again = WindowFigure(name="x", op="running_total", of="m2")
    for wrong, said in (
        (over("sum", "m4", "m0"), "m4"),
        (over("sum", "m0", "m5"), "m5"),
        (over("sum", "m7", "m0"), "mean"),
        (over("share", "m2"), "m2"),
        (over("share", "m3"), "m3"),
        (Window(input=below, figures=(again,)), "m2"),
    ):
        with pytest.raises(PlanBug) as bug:
            check_i5(wrong)
        assert (bug.value.code, bug.value.params["measure"]) == ("bug.additive", said)


def test_a_figure_is_no_part_of_the_same_step_as_what_it_reads():
    planned, _ = answered(spec(total(), DEALS, two("sum", 0, 1)))
    [below] = [n for n in walk(planned.plan) if isinstance(n, Derive)]
    beside = DerivedFigure(name="m3", op="ratio", of="m2", other="m1")
    with pytest.raises(PlanBug) as bug:
        Derive(input=below.input, figures=(*below.figures, beside))
    assert bug.value.code == "bug.node"
    assert Derive(input=below, figures=(beside,)).figures == (beside,)


def test_only_what_a_row_computes_of_itself_is_made_on_every_bucket():
    """A share or a place on the calendar would be of the buckets read back too."""
    planned = events.compiled(monthly(two("previous", 0)), rewrite=False)
    [window] = [n for n in walk(planned.plan) if isinstance(n, Window)]
    ratio = DerivedFigure(name="x", op="ratio", of="m0", other="m1")
    assert Window(input=Derive(input=window.input, figures=(ratio,)), figures=window.figures)
    share = DerivedFigure(name="x", op="share", of="m0")
    with pytest.raises(PlanBug) as bug:
        Derive(input=window.input, figures=(share,))
    assert bug.value.code == "bug.node"
    [trim] = [n for n in walk(planned.plan) if isinstance(n, Trim)]
    shares = Derive(input=trim, figures=(share,))
    # Rows of no calendar are in no order of time, whatever is computed on each.
    planned, _ = answered(spec(total(), DEALS, two("sum", 0, 1)))
    [of_no_calendar] = [n for n in walk(planned.plan) if isinstance(n, Derive)]
    for rows in (shares, of_no_calendar):
        with pytest.raises(PlanBug) as bug:
            Window(input=rows, figures=window.figures)
        assert bug.value.code == "bug.node"


# ---- what a figure is made from ------------------------------------------------------


def test_what_a_figure_is_made_from_is_found_once_as_it_is_first_read():
    measures = spec(
        total(),
        two("sum", 4, 0),
        two("ratio", 1, 4),
        two("share", 2),
        DEALS,
        two("previous", 7),
        two("sum", 5, 99),
        two("sum", 6, 7),
    ).measures
    assert made_from(measures, 3) == [3, 2, 1, 4, 0]
    assert comes_to(measures, 3) == [4, 0]
    assert (comes_to(measures, 0), comes_to(measures, 0, None, 4)) == ([0], [0, 4])
    # Read on through some ops alone, a figure of any other stands as it is.
    assert made_from(measures, 3, through=("share",)) == [3, 2]
    assert comes_to(measures, 3, through=("share",)) == [2]
    assert comes_to(measures, 3, through=("share", "ratio")) == [1, 4]
    # A place there is none of is no figure, and one that comes to itself is read once.
    assert made_from(measures, 5) == [5, 7, 6]
    assert comes_to(measures, 7) == [] and made_from(measures, len(measures), -1) == []
