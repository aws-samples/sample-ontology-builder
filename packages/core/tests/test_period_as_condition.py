"""A period on a date that no figure it is of is counted by, as the condition it is
(query/period_as_condition.py): what was shipped of the orders paid in June, of a metric counted by
the day each line was shipped. The rows are those a figure of the lines' own over that period
counts, on DuckDB as Trino runs it; where they could be others, its writer is told as before.
Synthetic data, scripted writers."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_rows_naming as naming
from test_plan_period_of_parent import (
    JUNE,
    PAID,
    ROWS,
    answered,
    by,
    counted,
    heads,
    lines,
    metric,
    refused,
    shop,
    spec,
    total,
)
from test_query import told
from test_query_semantics import column, join, on_duck, snapshot
from test_restricting_words import _Readings

from core.query.answer import answer
from core.query.period_as_condition import UNUSED, as_condition
from core.query.spec import (
    ConditionTree,
    Dimension,
    Measure,
    OneRow,
    Period,
    QuerySpec,
    RowsIn,
)

METRICS = [
    metric("sent", "d.lines", "sum", "amount", "shipped_on"),
    metric("sent_rows", "d.lines", "count", None, "shipped_on"),
    metric("placed", "d.heads", "count", None, "placed_on"),
]
KNOWN = shop(metrics=METRICS)
SENT = {"metric": "sent", "label": "출고 금액"}
PLACED = {"metric": "placed", "label": "주문 수"}
SOUTH = {"table": "d.heads", "column": "city", "op": "=", "value": "south"}
OF_B = {"table": "d.lines", "column": "item", "op": "=", "value": "b"}
RATE = {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "평균"}
CITY = by("d.heads", "city")


def moved(asked: QuerySpec, known=KNOWN) -> QuerySpec:
    """The reading as the code says it: one the plan refused for the date of its period alone."""
    assert refused(asked, known).code == UNUSED
    days = as_condition(known, asked)
    assert days is not None
    said = days.of(asked)
    assert said.period is None and said.filters[:-1] == asked.filters
    return said


@pytest.mark.parametrize(
    "named, own, fields, rows",
    [
        # By a date of the order each line is of, and by another date of the orders themselves.
        ([SENT], [total()], {}, [(190,)]),
        ([PLACED], [counted(table_id="d.heads")], {}, [(2,)]),
        ([SENT], [total()], {"dimensions": [CITY]}, [("north", 30), ("south", 160)]),
        ([SENT], [total()], {"filters": [SOUTH]}, [(160,)]),
        ([SENT | {"filters": [OF_B]}], [total(filters=[OF_B])], {}, [(180,)]),
        # Beside a figure of its own that is counted by the date named, and one made of the two.
        ([SENT, counted(), RATE], [total(), counted(), RATE], {}, [(190, 3, 190 / 3)]),
        ([SENT | {"divide_by": "sent_rows"}], [total(aggregation="avg")], {}, [(190 / 3,)]),
        # Of one day.
        (
            [SENT],
            [total()],
            {"period": {"start": "2026-06-30", "end": "2026-06-30"}},
            [(160,)],
        ),
        # By the first of two dates there is: of an order never paid, the day it was placed.
        ([SENT], [total()], {"on": PAID | {"column": "first_of(paid_on,placed_on)"}}, [(270,)]),
        # Rows elsewhere of any day.
        (
            [SENT],
            [total()],
            {"rows_in": [{"table": "d.fees", "subject": "d.heads", "within": "ever"}]},
            [(190,)],
        ),
    ],
)  # fmt: skip
def test_the_rows_are_those_a_figure_of_its_own_counts_over_the_period(named, own, fields, rows):
    over_it = answered(spec(*own, **fields))
    assert [pytest.approx(r, abs=1e-5) for r in sorted(over_it)] == rows
    as_said = answered(moved(spec(*named, **fields)), KNOWN)
    assert [pytest.approx(r, abs=1e-5) for r in sorted(as_said)] == rows


def test_the_date_named_by_one_of_two_relationships_is_read_by_that_one():
    """A line is of an order, and may stand in for a line of another."""
    two = lines()
    two = two.model_copy(update={"columns": [*two.columns, column("swap_id", "bigint", "code")]})
    swap = join("d.lines", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    of_its_own = join("d.lines", "d.heads", ("head_id", "id"))
    known = snapshot([heads(), two], [of_its_own, swap], metrics=METRICS)
    # Each stands in for a line of order 4, paid in June, but for the first.
    rows = {"d.heads": ROWS["d.heads"]}
    rows["d.lines"] = [(*r, 2 if r[0] == 11 else 4) for r in ROWS["d.lines"]]
    for way, sent in ((of_its_own.id, 190), ("swap", 1260)):
        on = PAID | {"via": [way]}
        assert answered(spec(total(), on=on), known, rows) == [(sent,)]
        assert answered(moved(spec(SENT, on=on), known), known, rows) == [(sent,)]


def test_a_table_cut_by_the_day_is_read_where_the_days_named_can_be():
    """A question of no period is of the newest day of such a table: the condition says others."""
    kept = {"temporal_partition_keys": ["cut_on"], "latest_partition": {"cut_on": "2026-07-31"}}
    cut = lines(**kept)
    cut = cut.model_copy(update={"columns": [*cut.columns, column("cut_on", "date", "time")]})
    known = shop(line=cut, metrics=METRICS)
    rows = ROWS | {"d.lines": [(*r, r[3]) for r in ROWS["d.lines"]]}
    assert answered(moved(spec(SENT), known), known, rows) == [(190,)]
    # Of what is no event, a condition on a date is asked of the newest day's rows alone: of a
    # table cut so. One kept whole is read whole.
    known = shop(line=cut.model_copy(update={"role": "dimension"}), metrics=METRICS)
    assert as_condition(known, spec(SENT)) is None
    known = shop(line=lines(role="dimension"), metrics=METRICS)
    assert answered(moved(spec(SENT), known), known) == [(190,)]


def test_a_table_said_by_a_name_it_had_is_read_as_it_is_called_now():
    known = KNOWN.model_copy(update={"table_aliases": {"old.heads": "d.heads"}})
    days = as_condition(known, spec(SENT, on=PAID | {"table": "old.heads"}))
    assert days is not None and days.kept.table == "d.heads"
    assert days.said.params["column"] == "결제일"
    every_city = {"dimensions": [CITY | {"fill": True}]}
    assert as_condition(known, spec(SENT, on=PAID | {"table": "old.heads"}, **every_city)) is None


def test_the_answer_says_which_date_its_figures_are_counted_by():
    days = as_condition(KNOWN, spec(SENT, counted(), RATE))
    assert days is not None and days.kept.model_dump(exclude_defaults=True) == PAID | {
        "op": "between",
        "value": ["2026-06-01", "2026-06-30"],
    }
    assert days.said.code == "sense.dated_by"
    assert (days.said.params["measure"], days.said.params["column"]) == (
        "출고 금액, 건수",
        "결제일",
    )
    assert days.said.text.count("2026-06-01~2026-06-30") == 1
    one = as_condition(KNOWN, spec(SENT, period={"start": "2026-06-30", "end": "2026-06-30"}))
    assert one is not None and one.said.params["days"] == "2026-06-30"
    chosen = as_condition(KNOWN, spec(SENT, on=PAID | {"column": "first_of(paid_on,placed_on)"}))
    assert chosen is not None and "first_of" not in chosen.said.params["column"]
    assert "결제일" in chosen.said.params["column"] and "주문일" in chosen.said.params["column"]


def test_which_rows_others_name_is_asked_of_every_day_as_over_the_period():
    """The weight of the lines of May's slips but of those written again, whenever that was."""
    by_check = metric("weighed", naming.LINES, "sum", "weight", "checked")
    known = naming.LISTED.model_copy(update={"metrics": [by_check]})
    on = {"table": naming.SLIPS, "column": "day"}
    may = Period.model_validate(naming.MAY.model_dump() | {"column": on})
    own = naming.asked(measures=[naming.WEIGHT], rows_in=[naming.LAST], period=may)
    [(weight,)], _ = naming.counted(own, naming.LISTED, naming.WITH_LINES)
    asked = own.model_copy(update={"measures": [Measure(metric="weighed", label="weight")]})
    assert answered(moved(asked, known), known, naming.WITH_LINES) == [(int(weight),)]
    # Beside every yard there is, one of no such slip among them.
    each = {"dimensions": [Dimension(table=naming.YARDS, column="yard", label="Yard", fill=True)]}
    rows = naming.WITH_LINES | {naming.YARDS: [("a", "n"), ("b", "n"), ("c", "n")]}
    by_yard = sorted(answered(own.model_copy(update=each), known, rows), key=str)
    assert [r[0] for r in by_yard] == ["a", "b", "c"]
    said = moved(asked.model_copy(update=each), known)
    assert sorted(answered(said, known, rows), key=str) == by_yard
    # Whose slips came to so much, and which yards have any, is asked of the question's days.
    much = {"aggregation": "sum", "column": "load", "op": ">", "value": 1}
    for other in ({"having": much}, {"subject": naming.YARDS}, {"subject": None}):
        rows = naming.LAST.model_copy(update=other)
        assert as_condition(known, asked.model_copy(update={"rows_in": [rows]})) is None


MONTH = by("d.heads", "paid_on", "월", time_grain="month")
WITH_FEES = {"table": "d.fees", "subject": "d.heads"}


@pytest.mark.parametrize(
    "measures, fields",
    [
        ([SENT], {"dimensions": [MONTH]}),
        ([SENT], {"dimensions": [by("d.heads", "city", fill=True)]}),
        ([SENT], {"dimensions": [{"table": "d.lines", "label": "수수료", "rows_in": WITH_FEES}]}),
        ([SENT], {"rows_in": [WITH_FEES]}),
        # Of a table none of whose rows names another.
        ([SENT], {"rows_in": [{"table": "d.heads", "subject": "d.heads"}]}),
        ([SENT | {"rows_in": [WITH_FEES]}], {}),
        ([SENT, SENT | {"period_shift": "previous", "label": "직전"}], {}),
        # Two tables' rows, each of its own days.
        ([SENT, PLACED], {}),
        ([SENT], {"on": None}),
        ([SENT], {"period": None}),
    ],
)
def test_a_period_anything_else_is_read_in_is_its_writer_s_to_say(measures, fields):
    assert as_condition(KNOWN, spec(*measures, **fields)) is None


@pytest.mark.parametrize(
    "part, name",
    [
        *(("spec", name) for name in ("over", "parts", "records_from", "funnel", "during")),
        *(("spec", name) for name in ("windows", "near")),
        *(("measure", name) for name in ("reading", "gap", "between", "window")),
        ("dimension", "membership"),
    ],
)
def test_what_a_question_reads_in_its_period_is_told_by_the_field_that_says_it(part, name):
    asked = spec(SENT, dimensions=[CITY])
    held = {"spec": asked, "measure": asked.measures[0], "dimension": asked.dimensions[0]}[part]
    assert as_condition(KNOWN, asked) is not None and not getattr(held, name)
    setattr(held, name, "said")
    assert as_condition(KNOWN, asked) is None


def test_what_a_row_s_thing_is_asked_is_its_writer_s_to_date():
    """The one row kept of each order, and what an order has elsewhere."""
    last = OneRow(table="d.lines", each=["head_id"], by="shipped_on")
    fees = RowsIn(table="d.fees", subject="d.heads", within="ever")
    for tree in (ConditionTree(one_row=last), ConditionTree(thing_rows=fees)):
        asked = spec(SENT)
        asked.filters.append(tree)
        assert as_condition(KNOWN, asked) is None


@pytest.mark.parametrize(
    "first, last, said",
    [
        ("01-01", "07-31", True),
        # Of the days after its newest, or where it holds none of them, a period says so.
        ("01-01", "06-20", False),
        ("01-01", "05-20", False),
        ("07-10", "07-31", False),
    ],
)
def test_a_period_of_days_the_data_does_not_hold_stays_one(first, last, said):
    held = {"earliest_date": f"2026-{first}", "newest_date": f"2026-{last}"}
    known = shop(head=heads(**held), metrics=METRICS)
    assert (as_condition(known, spec(SENT)) is not None) == said


def test_a_state_of_each_day_is_read_on_one_of_them():
    kept = {"temporal_partition_keys": ["cut_on"], "latest_partition": {"cut_on": "2026-07-31"}}
    daily = heads(role="snapshot", **kept)
    daily = daily.model_copy(update={"columns": [*daily.columns, column("cut_on", "date", "time")]})
    assert as_condition(shop(head=daily, metrics=METRICS), spec(PLACED)) is None


# ---- in an answer: said by the code, or its writer told as before


def ask(question: str, *specs: QuerySpec, known=KNOWN):
    writer = _Readings(*(s.model_dump(mode="json") for s in specs))
    run = on_duck(known, ROWS)
    found = answer(
        question, known, client=writer, model_id="m", run_sql=run, today=date(2026, 7, 31)
    )
    return found, writer


QUESTION = "2026년 6월에 결제한 주문의 출고 금액은 얼마야?"
IN_JUNE = {"period": JUNE | {"quote": "2026년 6월"}}


def test_a_reading_refused_for_its_date_alone_is_answered_as_first_written():
    found, writer = ask(QUESTION, spec(SENT, **IN_JUNE))
    assert (found.status, found.rows, len(writer.calls)) == ("answered", [["190"]], 1)
    assert found.spec is not None and found.spec.period is None
    assert [c.model_dump(exclude_defaults=True)["value"] for c in found.spec.filters] == [
        ["2026-06-01", "2026-06-30"]
    ]
    [said] = [n for n in found.notes if n.code == "sense.dated_by"]
    assert said.params["column"] == "결제일"
    # The question after it goes on from what was counted.
    again, writer = ask(QUESTION, found.spec)
    assert (again.rows, len(writer.calls)) == ([["190"]], 1)


def test_a_reading_whose_period_is_read_elsewhere_too_is_sent_back_as_before():
    by_its_own = spec(SENT, on=None, **IN_JUNE)
    found, writer = ask(QUESTION, spec(SENT, dimensions=[MONTH], **IN_JUNE), by_its_own)
    assert (found.rows, len(writer.calls)) == ([["1090"]], 2)
    assert f"[{UNUSED}]" in told(writer.calls[1])


def test_a_reading_the_plan_refuses_as_a_condition_too_is_told_of_its_date(monkeypatch):
    """What its writer is shown is the spec it wrote, never the condition the code tried."""
    monkeypatch.setattr("core.query.answer._more_compiled", lambda *_, **__: None)
    by_its_own = spec(SENT, on=None, **IN_JUNE)
    found, writer = ask(QUESTION, spec(SENT, **IN_JUNE), by_its_own)
    assert (found.rows, len(writer.calls)) == ([["1090"]], 2)
    assert f"[{UNUSED}]" in told(writer.calls[1])
    shown = str(writer.calls[1]["messages"])
    assert "2026-06-30" in shown and "'op': 'between'" not in shown
    assert not any(n.code == "sense.dated_by" for n in found.notes)
