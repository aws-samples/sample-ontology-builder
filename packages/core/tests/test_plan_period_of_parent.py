"""A period on the date of the row each counted row belongs to (definition table period.parent):
the lines of the orders paid in June, whatever day a line was shipped. The order's date is then
the line's time: it is what the period keeps the rows by, what the answer says it was counted by,
what the period before is moved on. A line of no order, or of one never paid, is in no period.

A figure with a date of its own (its metric's) is never counted by another; figures of tables
that each have a date are each counted by their own (across.time), and one of no date by that of
the order it belongs to. A date the counted rows do not refer to stays refused. Compiled and run
on DuckDB as Trino runs it. Synthetic data."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import MetricKnowledge, SameRows
from core.query.answer import answer
from core.query.path import Path as Route
from core.query.path import PathAnswer
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.same_rows import reads
from core.query.relative_days import resolved
from core.query.settle import by_sense
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query import FakeModel
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 12, 3)
JUNE = {"start": "2026-06-01", "end": "2026-06-30"}
JULY = {"start": "2026-07-01", "end": "2026-07-31"}
PAID = {"table": "d.heads", "column": "paid_on"}


def day(text: str) -> date:
    return date.fromisoformat(f"2026-{text}")


def heads(**extra):
    known = {"role": "event", "key_columns": ["id"], "key_verified": True, "label": "주문"}
    return table(
        "d.heads",
        [
            column("id", "bigint", "identifier"),
            column("placed_on", "date", "time", label="주문일"),
            column("paid_on", "date", "time", label="결제일"),
            column("city", "varchar", "attribute", label="도시"),
        ],
        **known | extra,
    )


def lines(**extra):
    known = {"role": "event", "key_columns": ["line_no"], "key_verified": True, "label": "주문 줄"}
    return table(
        "d.lines",
        [
            column("line_no", "bigint", "identifier"),
            column("head_id", "bigint", "identifier"),
            column("amount", "bigint", "measure", label="금액"),
            column("shipped_on", "date", "time", label="출고일"),
            column("item", "varchar", "attribute", label="품목"),
        ],
        **known | extra,
    )


FEES = table(
    "d.fees",
    [
        column("fee_no", "bigint", "identifier"),
        column("head_id", "bigint", "identifier"),
        column("fee", "bigint", "measure"),
    ],
    role="event",
    key_columns=["fee_no"],
    key_verified=True,
    label="수수료",
)
OF_HEAD = [
    join("d.lines", "d.heads", ("head_id", "id")),
    join("d.fees", "d.heads", ("head_id", "id")),
]


def shop(head=None, line=None, **extra):
    return snapshot([head or heads(), line or lines(), FEES], OF_HEAD, **extra)


KNOWN = shop()
ROWS = {
    "d.heads": [
        (1, day("05-30"), day("06-02"), "north"),
        (2, day("06-10"), day("07-01"), "south"),
        (3, day("06-20"), None, "north"),
        (4, day("06-28"), day("06-30"), "south"),
    ],
    # Paid in June: the lines of orders 1 and 4. Shipped in June: 11, 13, 14, 16 and 17.
    "d.lines": [
        (11, 1, 10, day("06-03"), "a"),
        (12, 1, 20, day("07-05"), "b"),
        (13, 2, 40, day("06-30"), "a"),
        (14, 3, 80, day("06-21"), "a"),
        (15, 4, 160, day("07-02"), "b"),
        (16, None, 320, day("06-15"), "a"),
        (17, 9, 640, day("06-16"), "b"),
    ],
    "d.fees": [(1, 1, 1), (2, 2, 2), (3, 4, 4), (4, None, 8)],
}


def total(table_id="d.lines", name="amount", aggregation="sum", label="합계", **extra) -> dict:
    return {
        "table": table_id,
        "column": name,
        "aggregation": aggregation,
        "label": label,
        **extra,
    }


def by(table_id: str, name: str, label: str = "기준", **extra) -> dict:
    return {"table": table_id, "column": name, "label": label, **extra}


def counted(name: str = "건수", table_id: str = "d.lines", **extra) -> dict:
    return {"table": table_id, "aggregation": "count", "label": name, **extra}


def spec(*measures: dict, on: dict | None = PAID, period: dict | None = JUNE, **extra) -> QuerySpec:
    asked = None if period is None else period | ({} if on is None else {"column": on})
    return QuerySpec.model_validate(
        {"answerable": True, "measures": list(measures), "period": asked, **extra}
    )


def planned(asked: QuerySpec, known=KNOWN, **read):
    return compile_plan(known, asked, today_is=T, **read)


def answered(asked: QuerySpec, known=KNOWN, rows=ROWS, **read) -> list[tuple]:
    plan = planned(asked, known, **read)
    got, _ = answer_rows(plan, [list(r) for r in _ran(loaded(known, rows), plan.sql)])
    return [tuple(_plain(v) for v in r) for r in got]


def refused(asked: QuerySpec, known=KNOWN) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as caught:
        planned(asked, known)
    return caught.value


def noted(asked: QuerySpec, known=KNOWN) -> dict[str, list[dict]]:
    """What the answer says, by its codes: at its head and beside its figures."""
    said: dict[str, list[dict]] = {}
    plan = planned(asked, known)
    for n in [*plan.head, *plan.notes]:
        said.setdefault(n.code, []).append(dict(n.params))
    return said


# ======================================================================================
# One table's rows, by the date of the row each belongs to
# ======================================================================================


def test_the_rows_of_a_period_are_those_whose_parent_is_dated_in_it():
    assert answered(spec(total())) == [(190,)]
    assert answered(spec(total(), period=JULY)) == [(40,)]
    # By the lines' own day it is another number, and what no column named still means.
    assert answered(spec(total(), on=None)) == [(1090,)]


def test_the_answer_says_whose_date_the_period_is_on():
    said = noted(spec(total()))
    assert said["period.on"] == [{"column": "주문.결제일"}]
    assert noted(spec(total(), on=None)).get("period.on") is None


@pytest.mark.parametrize(
    "dimensions, rows",
    [
        ([by("d.lines", "item")], [("a", 10), ("b", 180)]),
        ([by("d.heads", "city")], [("north", 30), ("south", 160)]),
        (
            [by("d.heads", "city"), by("d.lines", "item")],
            [("north", "a", 10), ("north", "b", 20), ("south", "b", 160)],
        ),
    ],
)
def test_the_rows_are_grouped_by_their_own_columns_and_by_the_parent_s(dimensions, rows):
    assert sorted(answered(spec(total(), dimensions=dimensions))) == rows


@pytest.mark.parametrize(
    "measure",
    [
        total(),
        total(aggregation="avg"),
        total(aggregation="max"),
        counted(),
        total(name="item", aggregation="count_distinct"),
        total(filters=[{"table": "d.lines", "column": "item", "op": "=", "value": "b"}]),
        total(filters=[{"table": "d.heads", "column": "city", "op": "=", "value": "south"}]),
    ],
)
@pytest.mark.parametrize("dimensions", [[], [by("d.lines", "item")], [by("d.heads", "city")]])
def test_it_is_the_question_asked_with_the_date_as_a_condition(measure, dimensions):
    """Of a table of no partition, whose every row is read with no period asked."""
    between = {**PAID, "op": "between", "value": ["2026-06-01", "2026-06-30"]}
    by_condition = spec(measure, period=None, dimensions=dimensions, filters=[between])
    assert sorted(answered(spec(measure, dimensions=dimensions))) == sorted(answered(by_condition))


def test_the_question_s_other_conditions_are_read_beside_it():
    north = {"table": "d.heads", "column": "city", "op": "=", "value": "north"}
    a = {"table": "d.lines", "column": "item", "op": "=", "value": "a"}
    assert answered(spec(total(), filters=[north])) == [(30,)]
    assert answered(spec(total(), filters=[a])) == [(10,)]
    assert answered(spec(total(), filters=[a, north | {"value": "south"}])) == [(0,)]


def test_a_parent_two_joins_away_is_reached_too():
    town = table(
        "d.towns",
        [column("town", "varchar", "identifier"), column("opened_on", "date", "time")],
        role="dimension",
        key_columns=["town"],
        key_verified=True,
        label="도시",
    )
    known = snapshot(
        [heads(), lines(), town],
        [OF_HEAD[0], join("d.heads", "d.towns", ("city", "town"))],
    )
    rows = ROWS | {"d.towns": [("north", day("06-11")), ("south", day("05-11"))]}
    opened = {"table": "d.towns", "column": "opened_on"}
    # Orders 1 and 3 are the north's: 10 + 20 + 80.
    assert answered(spec(total(), on=opened), known, rows) == [(110,)]


def test_a_date_written_as_text_is_read_as_the_days_it_writes():
    texts = heads().model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "varchar", "values": ["20260602", "20260701"]})
                if c.name == "paid_on"
                else c
                for c in heads().columns
            ]
        }
    )
    rows = ROWS | {
        "d.heads": [
            (i, placed, paid and paid.strftime("%Y%m%d"), city)
            for i, placed, paid, city in ROWS["d.heads"]
        ]
    }
    assert answered(spec(total()), shop(head=texts), rows) == [(190,)]


# ======================================================================================
# Which partitions of the counted rows are read
# ======================================================================================

DATED = {
    "temporal_partition_keys": ["base_dt"],
    "latest_partition": {"base_dt": "2026-07-31"},
    "earliest_partition": {"base_dt": "2026-01-01"},
    "partition_lag": {},
}


def partitioned_lines(**extra):
    known = lines(**DATED | extra)
    key = column("base_dt", "varchar", "time", partition_key=True, label="적재일")
    return known.model_copy(update={"columns": [*known.columns, key]})


def loaded_lines(**days: str) -> dict:
    """Each line loaded in the partition of a day (07-05 unless said by its number)."""
    return {
        "d.lines": [(*row, f"2026-{days.get(f'l{row[0]}', '07-05')}") for row in ROWS["d.lines"]]
    }


def test_a_table_cut_by_day_is_read_whole_not_on_its_newest_day():
    """The order's date bounds no partition of its lines: with no period only the newest day is
    read, and with this one every one is, which the answer says."""
    known = shop(line=partitioned_lines())
    rows = ROWS | loaded_lines(l11="06-03", l15="07-31")
    assert answered(spec(total()), known, rows) == [(190,)]
    [said] = noted(spec(total()), known)["scan.all_partitions"]
    assert said == {"table": "주문 줄", "column": "주문.결제일", "key": "base_dt"}


def test_a_date_of_the_parent_named_as_the_partition_is_not_the_partition():
    """The orders' own base_dt (a date of theirs), and the lines' partition of that name."""
    own = heads()
    head = own.model_copy(
        update={
            "columns": [
                c.model_copy(update={"name": "base_dt"}) if c.name == "paid_on" else c
                for c in own.columns
            ]
        }
    )
    known = shop(head=head, line=partitioned_lines())
    rows = ROWS | loaded_lines(l11="06-03", l15="07-31")
    asked = spec(total(), on={"table": "d.heads", "column": "base_dt"})
    assert answered(asked, known, rows) == [(190,)]


def cut_heads(role: str = "event"):
    """The orders cut by the day each was loaded."""
    own = heads(role=role)
    key = column("base_dt", "varchar", "time", partition_key=True, label="적재일")
    return own.model_copy(update={"columns": [*own.columns, key], **DATED})


BASE_DT = {"table": "d.heads", "column": "base_dt"}


@pytest.mark.parametrize("role", ["event", "other"])
def test_orders_cut_by_day_and_not_met_by_it_are_no_date_to_count_by(role):
    """A join not aligned by day reads its parent's newest day (D4): of what happened, that is
    the last day's orders alone, and a line of an older one would be counted by no date."""
    known = shop(head=cut_heads(role))
    said = refused(spec(total()), known)
    assert (said.code, said.params["table_label"]) == ("period.column_one_day", "주문")
    assert said.params["newest"] == "2026-07-31" and said.params["column_label"] == "결제일"
    assert refused(spec(total(), on=BASE_DT), known).code == "period.column_one_day"
    # A day of it written as a condition is that day as the period (period.key_condition).
    on_key = {**BASE_DT, "op": "=", "value": "2026-06-20"}
    said = refused(spec(total(), period=None, filters=[on_key]), known)
    assert said.code == "period.column_one_day"


@pytest.mark.parametrize("known, readings", [(shop(head=cut_heads()), 1), (KNOWN, 2)])
def test_a_date_of_one_day_s_rows_is_left_to_a_later_path_with_no_second_reading(known, readings):
    """Written as a condition it is met on that one day too, and the answer says nothing of it:
    the writer is not sent back for that. Any other date it may write otherwise is read again."""
    off = PAID if readings == 1 else {"table": "d.fees", "column": "fee"}
    asked = spec(total(), on=off, period=JUNE | {"quote": "2026년 6월"})
    model = FakeModel(asked.model_dump(mode="json"))
    given = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["190"]])
    got = answer(
        "2026년 6월에 결제된 주문의 금액 합계는?",
        known,
        client=model,
        model_id="m",
        run_sql=lambda *_: pytest.fail("a spec refused runs nothing"),
        today=T,
        later=[Route("direct", lambda *_: given)],
    )
    assert len(model.calls) == readings
    assert (got.status, got.engine) == ("answered", "direct")
    [fell] = got.fallthrough
    assert fell.code == ("period.column_one_day" if readings == 1 else "period.column_elsewhere")


def test_orders_cut_by_day_whose_newest_day_is_not_known_are_read_whole():
    """No newest partition measured: every one is read by the join, and each line meets its
    order whatever day that was loaded."""
    known = shop(head=cut_heads().model_copy(update={"latest_partition": {}}))
    loads = {1: "06-03", 2: "07-01", 3: "06-21", 4: "07-31"}
    rows = ROWS | {"d.heads": [(*row, f"2026-{loads[row[0]]}") for row in ROWS["d.heads"]]}
    assert answered(spec(total()), known, rows) == [(190,)]
    assert answered(spec(total(), on=BASE_DT), known, rows) == [(110,)]  # orders 1 and 3


def test_orders_cut_by_day_and_met_by_it_are_dated_by_their_own_day_s_row():
    """Each line and its order loaded the same day, the join measured to pair the days."""
    by_day = join("d.lines", "d.heads", ("base_dt", "base_dt"), ("head_id", "id")).model_copy(
        update={"aligned_on": ("base_dt", "base_dt")}
    )
    known = snapshot([cut_heads(), partitioned_lines()], [by_day])
    loads = {1: "2026-06-03", 2: "2026-07-01", 3: "2026-06-21", 4: "2026-07-31"}
    rows = {
        "d.heads": [(*row, loads[row[0]]) for row in ROWS["d.heads"]],
        # Line 12 was loaded on another day than its order: it meets no order of its day.
        "d.lines": [
            (*row, "2026-07-05" if row[0] == 12 else loads.get(row[1], "2026-06-15"))
            for row in ROWS["d.lines"]
        ],
    }
    assert answered(spec(total()), known, rows) == [(170,)]  # 11 and 15
    assert answered(spec(total(), on=BASE_DT), known, rows) == [(90,)]  # 11 and 14


@pytest.mark.parametrize("role", ["dimension", "dictionary"])
def test_a_registry_kept_whole_each_day_is_read_as_it_is_now(role):
    """The newest partition of a master holds every one of its rows: its dates are read there.
    Its partition's own date is one day there, no date to count by."""
    known = shop(head=cut_heads(role))
    days = ("2026-07-30", "2026-07-31")
    rows = ROWS | {"d.heads": [(*row, load) for load in days for row in ROWS["d.heads"]]}
    assert answered(spec(total()), known, rows) == [(190,)]
    assert refused(spec(total(), on=BASE_DT), known).code == "period.column_one_day"


def test_a_date_past_a_registry_is_not_its_partition_of_that_name():
    """The town's own date is named as the partition the orders between are cut by."""
    town = table(
        "d.towns",
        [column("town", "varchar", "identifier"), column("base_dt", "date", "time")],
        role="dimension",
        key_columns=["town"],
        key_verified=True,
        label="도시",
    )
    known = snapshot(
        [cut_heads("dimension"), lines(), town],
        [OF_HEAD[0], join("d.heads", "d.towns", ("city", "town"))],
    )
    rows = {
        "d.heads": [(*row, "2026-07-31") for row in ROWS["d.heads"]],
        "d.lines": ROWS["d.lines"],
        "d.towns": [("north", day("06-11")), ("south", day("05-11"))],
    }
    asked = spec(total(), on={"table": "d.towns", "column": "base_dt"})
    assert answered(asked, known, rows) == [(110,)]  # orders 1 and 3 are the north's


# ======================================================================================
# Whose time a figure has: its metric's own, never two
# ======================================================================================


def metric(id_: str, table_id: str, aggregation: str, target=None, time=None) -> MetricKnowledge:
    return MetricKnowledge(
        id=id_,
        name=id_,
        label=id_,
        table=table_id,
        aggregation=aggregation,
        target_column=target,
        time_column=time,
        status="valid",
    )


METRICS = [
    metric("sold", "d.lines", "sum", "amount"),
    metric("sent", "d.lines", "sum", "amount", "shipped_on"),
    metric("rows", "d.lines", "count"),
]


def test_a_metric_of_no_date_of_its_own_is_counted_by_the_parent_s():
    known = shop(metrics=METRICS)
    assert answered(spec({"metric": "sold", "label": "판매"}), known) == [(190,)]


@pytest.mark.parametrize(
    "measures",
    [
        [{"metric": "sent", "label": "출고"}],
        [counted(), {"metric": "sent", "label": "출고"}],
    ],
)
def test_a_metric_counted_by_a_date_of_its_own_is_never_counted_by_another(measures):
    said = refused(spec(*measures), shop(metrics=METRICS))
    assert said.code == "period.column_unused"
    assert (said.params["column"], said.params["own"]) == ("paid_on", "출고일")


def by_when_saved():
    """The lines with the day each was saved, which its metric is dated by: a row's own
    bookkeeping is no date of what happened (time_sense)."""
    own = lines()
    saved = column("saved_at", "date", "time", label="저장일", time_sense="record_keeping")
    line = own.model_copy(update={"columns": [*own.columns, saved]})
    known = shop(line=line, metrics=[metric("logged", "d.lines", "sum", "amount", "saved_at")])
    return known, ROWS | {"d.lines": [(*row, day("07-20")) for row in ROWS["d.lines"]]}


LOGGED = {"metric": "logged", "label": "금액"}


@pytest.mark.parametrize(
    "dimensions, rows",
    [
        ([], [(190,)]),
        ([by("d.lines", "saved_at", "월", time_grain="month")], [(day("07-01"), 190)]),
    ],
)
def test_a_metric_dated_by_when_its_rows_were_saved_is_counted_by_the_parent_s(dimensions, rows):
    known, saved = by_when_saved()
    assert answered(spec(LOGGED, dimensions=dimensions), known, saved) == rows


def test_a_period_on_the_day_rows_were_saved_leaves_the_months_asked_of_another_date():
    """Saved in July, by the month shipped: the months of the metric's bookkeeping were shown."""
    known, saved = by_when_saved()
    month = by("d.lines", "shipped_on", "출고월", time_grain="month")
    on = {"table": "d.lines", "column": "saved_at"}
    asked = spec(LOGGED, on=on, period=JULY, dimensions=[month])
    assert sorted(answered(asked, known, saved)) == [(day("06-01"), 1090), (day("07-01"), 180)]


def test_both_sides_of_a_ratio_are_of_the_rows_dated_so():
    known = shop(metrics=METRICS)
    ratio = {"metric": "sold", "label": "평균", "divide_by": "rows"}
    [(value,)] = answered(spec(ratio), known)
    assert value == pytest.approx(190 / 3, abs=1e-5)


def test_a_ratio_whose_other_side_has_a_date_of_its_own_is_refused():
    known = shop(metrics=[*METRICS, metric("sent_rows", "d.lines", "count", None, "shipped_on")])
    ratio = {"metric": "sold", "label": "평균", "divide_by": "sent_rows"}
    assert refused(spec(ratio), known).code == "period.column_unused"


# ======================================================================================
# The rows themselves, and the date of theirs a breakdown is on
# ======================================================================================


def test_the_rows_listed_are_those_whose_parent_is_dated_in_the_period():
    asked = spec(
        dimensions=[by("d.lines", "line_no", "줄"), by("d.heads", "city", "도시")],
        records_from={"table": "d.lines"},
    )
    assert sorted(answered(asked)) == [(11, "north"), (12, "north"), (15, "south")]


def test_a_breakdown_by_the_parent_s_date_is_of_the_rows_there_are():
    month = by("d.heads", "paid_on", "월", time_grain="month")
    wide = {"start": "2026-06-01", "end": "2026-08-31"}
    assert sorted(answered(spec(total(), period=wide, dimensions=[month]))) == [
        (day("06-01"), 190),
        (day("07-01"), 40),
    ]
    # A calendar, and what is read along one, is of the counted rows' own date: not planned.
    filled = refused(spec(total(), period=wide, dimensions=[month | {"fill": True}]))
    assert filled.code == "plan.unplanned"
    running = {"label": "누계", "derive": {"op": "running_total", "of": 0}}
    assert refused(spec(total(), running, period=wide, dimensions=[month])).code in {
        "plan.unplanned",
        "derive.needs_time",
    }


def test_a_breakdown_by_the_rows_own_date_keeps_the_period_on_the_parent_s():
    month = by("d.lines", "shipped_on", "월", time_grain="month")
    assert sorted(answered(spec(total(), dimensions=[month]))) == [
        (day("06-01"), 10),
        (day("07-01"), 180),
    ]


# ======================================================================================
# Two ways to a parent, a parent of days, a date that is no parent's
# ======================================================================================


def test_a_date_reached_two_ways_is_asked_for_and_read_by_the_one_said():
    swap = join("d.lines", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    own = lines()
    two = own.model_copy(update={"columns": [*own.columns, column("swap_id", "bigint", "code")]})
    known = snapshot([heads(), two], [OF_HEAD[0], swap])
    # Each line's exchange is of the next order: 11 and 12 of 2, 13 of 3, 14 of 4, 15 of 1.
    moved = {11: 2, 12: 2, 13: 3, 14: 4, 15: 1}
    rows = {
        "d.heads": ROWS["d.heads"],
        "d.lines": [(*row, moved.get(row[0])) for row in ROWS["d.lines"]],
    }
    asked = refused(spec(total()), known)
    assert (asked.code, asked.params["field"]) == ("path.ambiguous", "period.column")
    by_order = spec(total(), on=PAID | {"via": ["d.lines->d.heads"]})
    by_swap = spec(total(), on=PAID | {"via": ["swap"]})
    assert answered(by_order, known, rows) == [(190,)]
    assert answered(by_swap, known, rows) == [(240,)]  # orders 4 and 1: 80 + 160
    wrong = refused(spec(total(), on=PAID | {"via": ["nothing"]}), known)
    assert (wrong.code, wrong.params["field"]) == ("path.invalid", "period.column")
    # A date of the counted rows is reached by no relationship.
    own_date = {"table": "d.lines", "column": "shipped_on", "via": ["swap"]}
    assert refused(spec(total(), on=own_date), known).code == "plan.unplanned"


def told_one(known, *joins):
    """`known`, its analysis having read every row to reach one order by each of the joins."""
    fact = SameRows(
        table=joins[0].child_table,
        other_table=joins[0].parent_table,
        paths=[[j.id] for j in joins],
        read=[reads([j]) for j in joins],
        rows=7,
        met=7,
    )
    return known.model_copy(update={"same_rows": [fact]})


def test_ways_that_reach_one_row_are_one_relationship_and_nothing_to_ask():
    """Definition table path.same_rows: whichever of them is followed, the order is the same
    one, and so its date; the answer says which was."""
    swap = join("d.lines", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    own = lines()
    two = own.model_copy(update={"columns": [*own.columns, column("swap_id", "bigint", "code")]})
    known = snapshot([heads(), two], [OF_HEAD[0], swap])
    rows = ROWS | {"d.lines": [(*row, row[1]) for row in ROWS["d.lines"]]}
    rows.pop("d.fees")
    assert refused(spec(total()), known).code == "path.ambiguous"
    told = told_one(known, OF_HEAD[0], swap)
    assert answered(spec(total()), told, rows) == [(190,)]
    assert noted(spec(total()), told)["join.same_rows"][0]["table"] == "주문"
    assert "join.same_rows" not in noted(spec(total(), on=PAID | {"via": ["swap"]}), told)


def test_the_relationship_named_is_the_period_s_alone():
    """A condition on the parent by one way, the period by the other: each its own parent row."""
    swap = join("d.lines", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    own = lines()
    two = own.model_copy(update={"columns": [*own.columns, column("swap_id", "bigint", "code")]})
    known = snapshot([heads(), two], [OF_HEAD[0], swap])
    moved = {11: 2, 12: 2, 13: 3, 14: 4, 15: 1}
    rows = {
        "d.heads": ROWS["d.heads"],
        "d.lines": [(*row, moved.get(row[0])) for row in ROWS["d.lines"]],
    }
    north = {
        "table": "d.heads",
        "column": "city",
        "op": "=",
        "value": "north",
        "via": ["d.lines->d.heads"],
    }
    asked = spec(total(), on=PAID | {"via": ["swap"]}, filters=[north])
    assert answered(asked, known, rows) == [(80,)]  # line 14: order 3's, exchanged for order 4's


def test_a_longer_way_named_for_the_period_stands_beside_the_direct_one():
    """The lines of the trips led by an order paid in June, by the city of the line's own order:
    a parent read by two ways on purpose is no slip of the plan's (I6)."""
    trips = table(
        "d.trips",
        [column("trip", "bigint", "identifier"), column("lead_id", "bigint", "identifier")],
        role="dimension",
        key_columns=["trip"],
        key_verified=True,
        label="배차",
    )
    own = lines()
    line = own.model_copy(update={"columns": [*own.columns, column("trip", "bigint", "code")]})
    known = snapshot(
        [heads(), line, trips],
        [
            OF_HEAD[0],
            join("d.lines", "d.trips", ("trip", "trip")),
            join("d.trips", "d.heads", ("lead_id", "id")),
        ],
    )
    taken = {11: 1, 12: 1, 13: 2, 14: 1, 15: 2}
    rows = {
        "d.heads": ROWS["d.heads"],
        "d.lines": [(*row, taken.get(row[0])) for row in ROWS["d.lines"]],
        "d.trips": [(1, 4), (2, 2)],  # led by an order paid in June, and by one paid in July
    }
    led = PAID | {"via": ["d.lines->d.trips", "d.trips->d.heads"]}
    by_city = [by("d.heads", "city")]
    assert answered(spec(total(), on=led, dimensions=by_city), known, rows) == [("north", 110)]
    assert sorted(answered(spec(total(), dimensions=by_city), known, rows)) == [
        ("north", 30),
        ("south", 160),
    ]


def test_days_written_as_a_condition_are_of_the_relationship_it_names():
    """Whole days of a time written as text, a condition with no period beside it, are the period
    on that column (key_days.as_period): by the way to the order the condition says."""
    own = heads()
    head = own.model_copy(
        update={
            "columns": [
                c.model_copy(update={"type": "varchar", "values": ["2026-06-02T10:00:00Z"]})
                if c.name == "paid_on"
                else c
                for c in own.columns
            ]
        }
    )
    swap = join("d.lines", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    each = lines()
    two = each.model_copy(update={"columns": [*each.columns, column("swap_id", "bigint", "code")]})
    known = snapshot([head, two], [OF_HEAD[0], swap])
    moved = {11: 2, 12: 2, 13: 3, 14: 4, 15: 1}
    rows = {
        "d.heads": [
            (*row[:2], None if row[2] is None else f"{row[2]}T10:00:00Z", row[3])
            for row in ROWS["d.heads"]
        ],
        "d.lines": [(*row, moved.get(row[0])) for row in ROWS["d.lines"]],
    }
    june = {**PAID, "op": "between", "value": ["2026-06-01 00:00:00", "2026-06-30 23:59:59"]}
    by_order = spec(total(), period=None, filters=[june | {"via": ["d.lines->d.heads"]}])
    by_swap = spec(total(), period=None, filters=[june | {"via": ["swap"]}])
    assert answered(by_order, known, rows) == [(190,)]
    assert answered(by_swap, known, rows) == [(240,)]
    assert refused(spec(total(), period=None, filters=[june]), known).code == "path.ambiguous"


def test_a_partition_s_day_written_as_a_condition_is_of_the_relationship_it_names():
    """The orders loaded on a day, each line with its order's or its exchange's of that day."""

    def paired(name: str, id_: str):
        pairs = (("base_dt", "base_dt"), (name, "id"))
        found = join("d.lines", "d.heads", *pairs)
        return found.model_copy(update={"id": id_, "aligned_on": ("base_dt", "base_dt")})

    each = partitioned_lines()
    two = each.model_copy(update={"columns": [*each.columns, column("swap_id", "bigint", "code")]})
    known = snapshot([cut_heads(), two], [paired("head_id", "own"), paired("swap_id", "swap")])
    loads = {1: "06-03", 2: "07-01", 3: "06-21", 4: "07-31"}
    # Loaded on 07-01: line 11 (exchanged for order 2), and line 13 (order 2's own).
    days = {11: ("07-01", 2), 13: ("07-01", 3)}
    rows = {
        "d.heads": [(*row, f"2026-{loads[row[0]]}") for row in ROWS["d.heads"]],
        "d.lines": [
            (*row, f"2026-{days.get(row[0], ('07-05', None))[0]}", days.get(row[0], ("", None))[1])
            for row in ROWS["d.lines"]
        ],
    }
    on_key = {**BASE_DT, "op": "=", "value": "2026-07-01"}
    own = spec(total(), period=None, filters=[on_key | {"via": ["own"]}])
    swapped = spec(total(), period=None, filters=[on_key | {"via": ["swap"]}])
    assert answered(own, known, rows) == [(40,)]
    assert answered(swapped, known, rows) == [(10,)]


def days_of(role_extra: dict | None = None):
    """The members as each day found them (a daily snapshot), and the visits of theirs."""
    members = table(
        "d.members",
        [
            column("base_dt", "varchar", "time", partition_key=True, label="기준일"),
            column("member", "bigint", "identifier"),
            column("joined_on", "date", "time", label="가입일"),
        ],
        role="snapshot",
        key_columns=["base_dt", "member"],
        key_verified=True,
        label="회원",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-31"},
        earliest_partition={"base_dt": "2026-06-01"},
        **role_extra or {},
    )
    visits = table(
        "d.visits",
        [
            column("visit_no", "bigint", "identifier"),
            column("member", "bigint", "identifier"),
            column("came_on", "varchar", "time", label="방문일", values=["2026-07-01"]),
            column("spent", "bigint", "measure"),
        ],
        key_columns=["visit_no"],
        key_verified=True,
        label="방문",
    )
    return members, visits


def test_a_parent_kept_day_by_day_is_read_on_the_row_s_own_day_or_refused():
    members, visits = days_of()
    joined = {"table": "d.members", "column": "joined_on"}
    asked = spec(total("d.visits", "spent"), on=joined)
    by_newest = snapshot([members, visits], [join("d.visits", "d.members", ("member", "member"))])
    assert refused(asked, by_newest).code == "join.day_unmatched"
    by_day = join("d.visits", "d.members", ("came_on", "base_dt"), ("member", "member"))
    aligned = snapshot(
        [members, visits], [by_day.model_copy(update={"aligned_on": ("came_on", "base_dt")})]
    )
    rows = {
        "d.members": [
            ("2026-07-01", 1, day("06-05")),
            ("2026-07-02", 1, day("06-05")),
            ("2026-07-02", 2, day("05-05")),
        ],
        "d.visits": [
            (1, 1, "2026-07-01", 1),
            (2, 1, "2026-07-02", 2),
            (3, 2, "2026-07-02", 4),
            (4, 3, "2026-07-02", 8),
        ],
    }
    assert answered(asked, aligned, rows) == [(3,)]


def test_a_daily_table_is_not_counted_by_the_date_of_another():
    """What a day's state comes to over a period of another table's dates is not said."""
    members, visits = days_of()
    towns = table(
        "d.towns",
        [column("town", "bigint", "identifier"), column("opened_on", "date", "time")],
        role="dimension",
        key_columns=["town"],
        key_verified=True,
        label="도시",
    )
    known = snapshot([members, visits, towns], [join("d.members", "d.towns", ("member", "town"))])
    opened = {"table": "d.towns", "column": "opened_on"}
    asked = spec(counted("회원 수", "d.members"), on=opened)
    said = refused(asked, known)
    assert (said.code, said.params["column"]) == ("period.column_elsewhere", "d.towns.opened_on")


def test_the_steps_of_a_funnel_are_timed_by_their_own_date_alone():
    """Each step is an event at its own time: another row's date says nothing of the order they
    were reached in, nor of which of them the period holds."""
    steps = [
        {
            "label": item,
            "filters": [{"table": "d.lines", "column": "item", "op": "=", "value": item}],
        }
        for item in ("a", "b")
    ]
    funnel = {"table": "d.lines", "subject": "head_id", "time": "shipped_on", "steps": steps}
    said = refused(spec(funnel=funnel))
    assert (said.code, said.params["column"]) == ("period.column_elsewhere", "d.heads.paid_on")


def test_a_date_the_counted_rows_do_not_refer_to_is_refused_by_its_label():
    orders = spec(counted("주문 수", "d.heads"), on={"table": "d.lines", "column": "shipped_on"})
    said = refused(orders)
    assert said.code == "period.column_elsewhere"
    assert (said.params["column"], said.params["column_label"]) == ("d.lines.shipped_on", "출고일")
    assert "d.lines" not in said.text


@pytest.mark.parametrize(
    "on, code",
    [
        (PAID | {"column": "nothing"}, "column.unknown"),
        (PAID | {"column": "city"}, "period.column_not_time"),
        (PAID | {"table": "d.nothing"}, "table.unknown"),
    ],
)
def test_a_date_that_is_none_is_refused_as_one_of_the_counted_rows_is(on, code):
    assert refused(spec(total(), on=on)).code == code


def test_rows_the_parent_never_meets_are_said_to_be_so():
    """A relationship no row meets is a measured fact of the data, never no rows of a period."""
    unmet = join("d.lines", "d.heads", ("head_id", "id")).model_copy(update={"coverage": 0.0})
    known = snapshot([heads(), lines()], [unmet])
    assert refused(spec(total()), known).code == "data.join_unmet"


# ======================================================================================
# The period before, this one beside it, and a period counted from today
# ======================================================================================


def test_the_period_before_is_on_the_same_date():
    asked = spec(total(), total(label="전달", period_shift="previous"), period=JULY)
    assert answered(asked) == [(40, 190)]
    alone = spec(total(period_shift="previous"), period=JULY)
    assert answered(alone) == [(190,)]


def test_a_comparison_of_two_periods_is_on_the_same_date():
    asked = spec(
        total(),
        total(label="전달", period_shift="previous"),
        {"label": "증감", "derive": {"op": "difference", "of": 0, "other": 1}},
        period=JULY,
        dimensions=[by("d.lines", "item")],
    )
    assert sorted(answered(asked)) == [("a", 40, 10, 30), ("b", 0, 180, -180)]


def dated(known, question=None, **period) -> tuple[QuerySpec, dict[str, dict]]:
    """A period counted from today on the orders' date, as the answer finds its days."""
    asked = spec(total(), period=None, period_relative=period | {"column": PAID})
    found, notes = resolved(known, asked, T, question)
    return found, {n.code: dict(n.params) for n in notes}


def test_a_period_counted_from_today_is_on_the_date_named():
    found, _ = dated(KNOWN, relative="last_n_months", n=6, length="6개월", question="최근 6개월")
    assert (found.period.start, found.period.column.column) == (day("06-03"), "paid_on")
    assert answered(found) == [(200,)]  # orders 2 and 4: order 1 was paid the day before


def test_the_days_there_are_of_a_period_are_those_of_the_date_it_is_on():
    """The orders hold up to July of 2025, the lines up to November of 2026: the last month there
    is, the year of a month said without one and what is said of the end are the orders'."""
    known = shop(
        head=heads(earliest_date="2025-01-01", newest_date="2025-07-15"),
        line=lines(earliest_date="2025-01-01", newest_date="2026-11-30"),
    )
    found, _ = dated(known, relative="last_month")
    assert (found.period.start, found.period.end) == (date(2025, 6, 1), date(2025, 6, 30))
    found, said = dated(known, relative="named", month=6)
    assert (found.period.start, said["period.data_year"]["year"]) == (date(2025, 6, 1), "2025")
    _, said = dated(known, relative="named", month=7)
    assert said["period.covered_until"]["newest"] == "2025-07-15"
    # Counted by the lines' own day, the lines' data says all three.
    june = {"relative": "named", "month": 6}
    own = spec(total(), period=None, period_relative=june)
    found, notes = resolved(known, own, T)
    assert found.period.start == day("06-01")
    assert "period.data_year" not in {n.code for n in notes}
    # The orders counted beside the lines, each by its own date: the data of both says them.
    both = [counted("주문 수", "d.heads"), total()]
    found, _ = resolved(known, spec(*both, period=None, period_relative=june | {"column": PAID}), T)
    assert found.period.start == day("06-01")
    # Rows listed, and a question over an inner one's rows, are of the orders' days as well.
    each = {"measures": [total()], "dimensions": [by("d.lines", "head_id", "주문")]}
    over = {"table": "over", "column": "m0", "aggregation": "avg", "label": "평균"}
    listed = {"dimensions": [by("d.lines", "line_no", "줄")], "records_from": {"table": "d.lines"}}
    for asked in ({"over": each, "measures": [over]}, listed):
        written = {"answerable": True, "period_relative": june | {"column": PAID}, **asked}
        found, _ = resolved(known, QuerySpec.model_validate(written), T)
        assert found.period.start == date(2025, 6, 1)


# ======================================================================================
# An inner query, rows elsewhere, several tables
# ======================================================================================


def test_an_inner_query_s_subjects_are_those_of_the_period():
    asked = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "measures": [total(label="주문액")],
                "dimensions": [by("d.lines", "head_id", "주문")],
                "period": JUNE | {"column": PAID},
            },
            "measures": [
                {"table": "over", "column": "m0", "aggregation": "avg", "label": "평균"},
                {"table": "over", "aggregation": "count", "label": "주문 수"},
            ],
        }
    )
    assert answered(asked) == [(95.0, 2)]  # 30 and 160


def test_rows_elsewhere_are_counted_by_their_own_date_as_before():
    """Lines of the orders paid in June whose order has a fee: the fees have no date."""
    asked = spec(total(), rows_in=[{"table": "d.fees", "subject": "d.heads", "within": "ever"}])
    assert answered(asked) == [(190,)]
    without = spec(
        total(),
        rows_in=[{"table": "d.fees", "subject": "d.heads", "within": "ever", "present": False}],
    )
    assert answered(without) == [(0,)]


def test_tables_with_a_date_each_are_each_counted_by_their_own():
    """Definition table across.time, as it was: the orders paid, and the lines shipped, in June."""
    orders = counted("주문 수", "d.heads")
    assert answered(spec(orders, total())) == [(2, 1090)]


def test_a_table_of_no_date_is_counted_by_that_of_the_order_it_belongs_to():
    orders = counted("주문 수", "d.heads")
    fees = total("d.fees", "fee", label="수수료")
    assert answered(spec(orders, fees)) == [(2, 5)]
    assert answered(spec(orders, fees), rows=ROWS | {"d.fees": []}) == [(2, 0)]
    # One date, by one name, whichever figure it is said of.
    assert noted(spec(orders, fees))["period.on"] == [{"column": "주문.결제일"}]
    # With no date named, nothing says which of the orders' two it is read by.
    assert refused(spec(orders, fees, on=None)).code in {"time.ambiguous", "period.no_time"}


MONTH = by("d.heads", "paid_on", "월", time_grain="month")
FEE = total("d.fees", "fee", label="수수료")
SUMMER = {"start": "2026-06-01", "end": "2026-08-31"}


@pytest.mark.parametrize("period", [None, SUMMER])
def test_a_table_of_no_date_is_laid_on_the_months_of_the_row_it_belongs_to(period):
    """Definition table across.of_parent: the orders of each month, and their fees, which have no
    date: each by the month its order was paid in, as where the fees are asked by themselves. A fee
    of no order is of no month."""
    orders = counted("주문 수", "d.heads")
    each = {"period": period, "dimensions": [MONTH]}
    june, july, none = (day("06-01"), 2, 5), (day("07-01"), 1, 2), (None, 1, 8)
    asked = [june, july, *([none] if period is None else [])]
    turned = [(m, fee, n) for m, n, fee in asked]
    for figures, rows in (((orders, FEE), asked), ((FEE, orders), turned)):
        both = spec(*figures, **each)
        assert answered(both) == rows
        assert differ(KNOWN, both, ROWS).kind == "match"
        for at, figure in enumerate(figures, start=1):
            assert sorted(answered(spec(figure, **each)), key=str) == sorted(
                [(r[0], r[at]) for r in rows], key=str
            )
    # A month of orders none of which has a fee: nothing, not a month left out.
    few = ROWS | {"d.fees": [(1, 1, 1)]}
    assert answered(spec(orders, FEE, **each), rows=few)[:2] == [(june[0], 2, 1), (july[0], 1, 0)]


def test_a_date_of_the_order_that_the_period_is_not_of_groups_its_fees_too():
    """The orders paid in the summer, and their fees, by the month they were placed in."""
    placed = by("d.heads", "placed_on", "월", time_grain="month")
    asked = spec(counted("주문 수", "d.heads"), FEE, period=SUMMER, dimensions=[placed])
    assert answered(asked) == [(day("05-01"), 1, 1), (day("06-01"), 2, 6)]
    assert differ(KNOWN, asked, ROWS).kind == "match"


def test_rows_that_have_a_date_keep_it_beside_those_that_have_none():
    asked = spec(counted("주문 수", "d.heads"), total(), FEE, period=None, dimensions=[MONTH])
    assert answered(asked)[:2] == [(day("06-01"), 2, 1090, 5), (day("07-01"), 1, 180, 2)]
    assert differ(KNOWN, asked, ROWS).kind == "match"


def _by_month(known, *figures):
    return refused(spec(*figures, period=None, dimensions=[MONTH]), known)


def test_a_table_is_laid_on_the_months_of_none_it_does_not_belong_to_in_one_way():
    orders = counted("주문 수", "d.heads")
    # The months of the lines: a fee is of an order, and of no line of it.
    of_lines = by("d.lines", "shipped_on", "월", time_grain="month")
    said = refused(spec(total(), FEE, period=None, dimensions=[of_lines]))
    assert (said.code, said.params["table"]) == ("period.no_time", "수수료")
    # Two orders a fee names: which one's month is meant is not said, unless they are one.
    own = FEES.model_copy(update={"columns": [*FEES.columns, column("swap_id", "bigint", "code")]})
    swap = join("d.fees", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    known = snapshot([heads(), own], [OF_HEAD[1], swap])
    assert _by_month(known, orders, FEE).code == "period.no_time"
    rows = {"d.heads": ROWS["d.heads"], "d.fees": [(*row, row[1]) for row in ROWS["d.fees"]]}
    asked = spec(orders, FEE, period=None, dimensions=[MONTH])
    one = answered(asked, told_one(known, OF_HEAD[1], swap), rows)
    assert one == [(day("06-01"), 2, 5), (day("07-01"), 1, 2), (None, 1, 8)]
    # Several dates and none said: which is meant is asked, as where it is alone.
    several = [column("billed_on", "date", "time"), column("waived_on", "date", "time")]
    dated = FEES.model_copy(update={"columns": [*FEES.columns, *several]})
    known = snapshot([heads(), dated], [OF_HEAD[1]])
    assert _by_month(known, orders, FEE).code == "time.ambiguous"


def test_a_table_is_laid_on_no_months_by_way_of_one_kept_by_the_day():
    """A table kept by the day is met on its newest day alone: the fees of the other days' orders
    would be of no month."""
    kept = {
        "temporal_partition_keys": ["cut_on"],
        "latest_partition": {"cut_on": "2026-07-31"},
    }
    daily = heads(**kept)
    daily = daily.model_copy(update={"columns": [*daily.columns, column("cut_on", "date", "time")]})
    orders = counted("주문 수", "d.heads")
    assert _by_month(snapshot([daily, FEES], [OF_HEAD[1]]), orders, FEE).code == "period.no_time"
    # Nor by way of a bill that is kept so, between a fee and its order.
    bills = table(
        "d.bills",
        [
            column("bill_no", "bigint", "identifier"),
            column("order_id", "bigint", "identifier"),
            column("cut_on", "date", "time"),
        ],
        role="dimension",
        key_columns=["bill_no"],
        key_verified=True,
        label="청구서",
        **kept,
    )
    ways = [
        join("d.fees", "d.bills", ("head_id", "bill_no")),
        join("d.bills", "d.heads", ("order_id", "id")),
    ]
    assert _by_month(snapshot([heads(), FEES, bills], ways), orders, FEE).code == "period.no_time"


def test_a_calendar_of_the_orders_is_not_walked_for_rows_that_have_no_date():
    orders = counted("주문 수", "d.heads")
    filled = MONTH | {"fill": True}
    running = {"derive": {"op": "running_total", "of": 1}, "label": "누적"}
    for asked in (
        spec(orders, FEE, period=SUMMER, dimensions=[filled]),
        spec(orders, FEE, running, period=SUMMER, dimensions=[MONTH]),
    ):
        assert refused(asked).code == "plan.unplanned"


def test_a_table_of_no_date_with_two_ways_to_the_order_is_counted_by_neither():
    """Beside the orders, which count the period themselves: which order a fee's date is of is
    not said, and it is told to have none. Not so where both ways reach the same order."""
    own = FEES.model_copy(update={"columns": [*FEES.columns, column("swap_id", "bigint", "code")]})
    swap = join("d.fees", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    known = snapshot([heads(), own], [OF_HEAD[1], swap])
    asked = spec(counted("주문 수", "d.heads"), total("d.fees", "fee", label="수수료"))
    said = refused(asked, known)
    assert (said.code, said.params["table"]) == ("period.no_time", "수수료")
    rows = {"d.heads": ROWS["d.heads"], "d.fees": [(*row, row[1]) for row in ROWS["d.fees"]]}
    assert answered(asked, told_one(known, OF_HEAD[1], swap), rows) == [(2, 5)]


def test_a_table_of_several_dates_none_said_is_counted_by_that_of_the_order_it_belongs_to():
    """The period names one date, the orders'. A line has a day it was packed and one it was
    shipped, and which would be the line's own is not said: its order's is the only date that is."""
    two = lines()
    two = two.model_copy(update={"columns": [*two.columns, column("packed_on", "date", "time")]})
    known = shop(line=two)
    # Packed as shipped, but for the line of no order there is, packed in May.
    packed = {17: day("05-31")}
    rows = ROWS | {"d.lines": [(*r, packed.get(r[0], r[3])) for r in ROWS["d.lines"]]}
    asked = spec(counted("주문 수", "d.heads"), total())
    assert answered(asked, known, rows) == [(2, 190)]
    assert differ(known, asked, rows).kind == "match"
    assert noted(asked, known)["period.on"] == [{"column": "주문.결제일"}]
    # Alone, or beside a table of no date, it is asked for; the date said is its own.
    assert refused(spec(total(), on=None), known).code == "time.ambiguous"
    own = spec(
        counted("주문 수", "d.heads"), total(), on={"table": "d.lines", "column": "packed_on"}
    )
    assert refused(own, known).code == "time.ambiguous"  # the orders' two now
    # A figure of it with a way to two orders is told that it has several.
    swap = join("d.lines", "d.heads", ("line_no", "id")).model_copy(update={"id": "swap"})
    ways = snapshot([heads(), two], [OF_HEAD[0], swap])
    assert refused(asked, ways).code == "time.ambiguous"


def test_tables_that_both_belong_to_the_dated_one_are_both_counted_by_it():
    lines_and_fees = spec(total(), total("d.fees", "fee", label="수수료"))
    assert answered(lines_and_fees) == [(190, 5)]
    said = noted(lines_and_fees)["period.on"]
    assert said == [{"column": "주문.결제일"}]


# The way from a line to its order, named with the period's date beside a figure of the orders.
NAMED = PAID | {"via": ["d.lines->d.heads"]}
ORDERS = counted("주문 수", "d.heads")


@pytest.mark.parametrize("figures", [(ORDERS, total()), (total(), ORDERS)])
def test_rows_of_a_date_of_their_own_are_dated_by_their_order_where_the_way_is_named(figures):
    """The amount of the orders paid in June, not of the lines shipped in it: 190, and not 1090."""
    asked = spec(*figures, on=NAMED)
    [row] = answered(asked)
    assert sorted(row) == [2, 190]
    assert differ(KNOWN, asked, ROWS).kind == "match"
    # One date, said once and of every figure.
    said = noted(asked)
    assert said["period.on"] == [{"column": "주문.결제일"}] and "measure.period_on" not in said


def test_each_figure_says_the_date_it_is_counted_on_where_they_are_counted_on_two():
    each = [{"measure": "주문 수", "column": "결제일"}, {"measure": "합계", "column": "출고일"}]
    said = noted(spec(ORDERS, total()))
    assert said["measure.period_on"] == each and "period.on" not in said
    # Whichever is written first (2026-12-30: with the lines first, nothing was said of it).
    assert noted(spec(total(), ORDERS))["measure.period_on"] == each[::-1]
    # Of an inner question's figures too.
    most = {"table": "over", "column": "m1", "aggregation": "max", "label": "최대"}
    inner = {"measures": [ORDERS, total()], "dimensions": [by("d.heads", "city", "도시")]}
    assert noted(spec(most, over=inner))["measure.period_on"] == each
    # Dates of one name are told apart by their tables.
    alike = lines()
    alike = alike.model_copy(
        update={
            "columns": [
                c.model_copy(update={"label": "결제일"}) if c.name == "shipped_on" else c
                for c in alike.columns
            ]
        }
    )
    named = noted(spec(ORDERS, total()), shop(line=alike))["measure.period_on"]
    assert [n["column"] for n in named] == ["주문.결제일", "주문 줄.결제일"]


def test_the_two_sides_of_a_ratio_say_each_its_date():
    metrics = [metric("placed", "d.heads", "count", time="placed_on")]
    known = shop(metrics=metrics)
    per = {**total(label="주문당 금액"), "divide_by": "placed"}
    said = noted(spec(per, on=None), known)["measure.period_on"]
    assert [(n["measure"].text, n["column"]) for n in said] == [
        ("주문당 금액의 분자", "출고일"),
        ("주문당 금액의 분모", "주문일"),
    ]


def test_nothing_is_said_of_dates_that_are_the_only_ones_there_are():
    """The visits and the lines have one date each, and none was named: which is no question."""
    visits = table("d.visits", [column("v", "bigint", "identifier"), column("on", "date", "time")])
    known = snapshot([lines(), visits], [])
    said = noted(spec(total(), counted("방문", "d.visits"), on=None), known)
    assert not {"measure.period_on", "period.on"} & said.keys()


def test_the_way_named_is_said_of_the_rows_it_starts_from_and_of_no_others():
    fees = total("d.fees", "fee", label="수수료")
    # The fees have no date but their order's; the lines are by the order's where it is said.
    assert answered(spec(ORDERS, total(), fees, on=NAMED)) == [(2, 190, 5)]
    of_fees = PAID | {"via": ["d.fees->d.heads"]}
    assert answered(spec(ORDERS, total(), fees, on=of_fees)) == [(2, 1090, 5)]
    for on in (NAMED, of_fees):
        assert differ(KNOWN, spec(ORDERS, total(), fees, on=on), ROWS).kind == "match"
    # Each says its date, one of the order's by whose it is.
    said = noted(spec(ORDERS, total(), fees, on=of_fees))["measure.period_on"]
    assert [(n["measure"], n["column"]) for n in said] == [
        ("주문 수", "결제일"),
        ("수수료", "주문.결제일"),
        ("합계", "출고일"),
    ]
    # Of the orders alone, no other rows are there for it to be said of.
    assert refused(spec(ORDERS, on=NAMED)).params["field"] == "period.column.via"
    assert refused(spec(ORDERS, fees, on=NAMED)).params["field"] == "period.column.via"


def test_of_two_ways_to_the_order_the_one_named_is_followed():
    """By neither where none is (test_a_table_of_no_date_with_two_ways…)."""
    own = FEES.model_copy(update={"columns": [*FEES.columns, column("swap_id", "bigint", "code")]})
    swap = join("d.fees", "d.heads", ("swap_id", "id")).model_copy(update={"id": "swap"})
    known = snapshot([heads(), own], [OF_HEAD[1], swap])
    # Swapped, the fees of orders 2 and 1 are those of the orders paid in July and in June.
    rows = {"d.heads": ROWS["d.heads"], "d.fees": [(1, 1, 1, 2), (2, 2, 2, 1), (3, 4, 4, None)]}
    fees = total("d.fees", "fee", label="수수료")
    for way, amount in (("d.fees->d.heads", 5), ("swap", 2)):
        asked = spec(ORDERS, fees, on=PAID | {"via": [way]})
        assert answered(asked, known, rows) == [(2, amount)]
        assert differ(known, asked, rows).kind == "match"
        # Laid along the months of that date, they are of the same order's.
        month = by("d.heads", "paid_on", "월", time_grain="month")
        along = spec(ORDERS, fees, on=PAID | {"via": [way]}, dimensions=[month])
        assert answered(along, known, rows) == [(day("06-01"), 2, amount)]
        assert differ(known, along, rows).kind == "match"
        # No other breakdown is taken for that date: the city is of either order.
        city = by("d.heads", "city", "도시")
        said = refused(spec(ORDERS, fees, on=PAID | {"via": [way]}, dimensions=[city]), known)
        assert said.code == "path.ambiguous"


def test_a_trend_of_the_date_named_is_of_the_order_s_too():
    month = by("d.heads", "paid_on", "월", time_grain="month")
    wide = {"start": "2026-05-01", "end": "2026-08-31"}
    asked = spec(ORDERS, total(), on=NAMED, period=wide, dimensions=[month])
    assert sorted(answered(asked)) == [(day("06-01"), 2, 190), (day("07-01"), 1, 40)]
    assert differ(KNOWN, asked, ROWS).kind == "match"
    assert "measure.bucket_on" not in noted(asked)
    # Unnamed, the lines are laid on the months they were shipped in.
    apart = spec(ORDERS, total(), period=wide, dimensions=[month])
    assert sorted(answered(apart)) == [(day("06-01"), 2, 1090), (day("07-01"), 1, 180)]
    # A trend of another date than the one both are read by has no one bucket for them.
    for other in (("d.lines", "shipped_on"), ("d.heads", "placed_on")):
        along = by(*other, "월", time_grain="month")
        said = refused(spec(ORDERS, total(), on=NAMED, period=wide, dimensions=[along]))
        assert (said.code, said.params["field"]) == ("plan.unplanned", "period.column.via")


def test_a_metric_s_own_date_is_no_other_s_whatever_way_is_named():
    known = shop(metrics=[metric("shipped", "d.lines", "sum", "amount", "shipped_on")])
    sent = {"metric": "shipped", "label": "출고 금액"}
    assert refused(spec(ORDERS, sent, on=NAMED), known).code == "period.column_unused"
    assert answered(spec(ORDERS, sent), known) == [(2, 1090)]


def test_a_way_that_leads_elsewhere_or_is_none_dates_nothing():
    for via in (["d.heads->d.lines"], ["d.fees->d.heads", "d.lines->d.heads"]):
        assert refused(spec(ORDERS, total(), on=PAID | {"via": via})).code in {
            "plan.unplanned",
            "path.invalid",
        }


# ======================================================================================
# What the data covers
# ======================================================================================


def held(first: str, last: str) -> dict:
    return {"earliest_date": f"2026-{first}", "newest_date": f"2026-{last}"}


NOBODY = [{"table": "d.lines", "column": "item", "op": "=", "value": "z"}]


def test_a_period_neither_table_lacks_a_day_of_is_zero_where_no_row_is():
    known = shop(head=heads(**held("01-01", "07-31")), line=lines(**held("01-01", "07-31")))
    assert answered(spec(total(), filters=NOBODY), known) == [(0,)]


def test_a_period_named_on_the_rows_own_date_is_of_their_own_data():
    known = shop(head=heads(**held("01-01", "11-30")), line=lines(**held("01-01", "07-31")))
    own = {"table": "d.lines", "column": "shipped_on"}
    asked = spec(total(), on=own, period={"start": "2026-09-01", "end": "2026-09-30"})
    assert answered(asked, known) == [(None,)]
    assert noted(asked, known)["empty.after_newest"] == [
        {"table": "주문 줄", "newest": "2026-07-31"}
    ]


@pytest.mark.parametrize(
    "head, line",
    [
        (("01-01", "06-01"), ("01-01", "11-30")),  # the orders' newest day is the period's first
        (("06-30", "11-30"), ("01-01", "11-30")),  # their first day is its last
        (("01-01", "11-30"), ("01-01", "06-01")),
        (("01-01", "11-30"), ("06-30", "11-30")),
    ],
)
def test_one_day_of_the_period_each_table_holds_is_enough_for_a_zero(head, line):
    known = shop(head=heads(**held(*head)), line=lines(**held(*line)))
    assert answered(spec(total(), filters=NOBODY), known) == [(0,)]


@pytest.mark.parametrize("aggregation", ["sum", "avg"])
def test_a_period_after_the_parent_s_newest_day_is_no_zero_and_said_of_it(aggregation):
    known = shop(head=heads(**held("01-01", "07-31")), line=lines(**held("01-01", "11-30")))
    late = {"start": "2026-09-01", "end": "2026-09-30"}
    asked = spec(total(aggregation=aggregation), period=late)
    assert answered(asked, known) == [(None,)]
    said = noted(asked, known)
    assert said["period.no_data"][0]["newest"] == "2026-07-31"
    assert said["empty.after_newest"] == [{"table": "주문", "newest": "2026-07-31"}]


def test_a_period_before_the_parent_s_first_day_is_no_zero_and_said_of_it():
    known = shop(head=heads(**held("06-01", "07-31")), line=lines(**held("01-01", "11-30")))
    asked = spec(total(), period={"start": "2026-02-01", "end": "2026-02-28"})
    assert answered(asked, known) == [(None,)]
    said = noted(asked, known)
    assert said["period.no_data_before"][0]["earliest"] == "2026-06-01"
    assert said["empty.before_earliest"] == [{"table": "주문", "earliest": "2026-06-01"}]


@pytest.mark.parametrize(
    "orders_from, lines_from, said",
    [
        ("2026-01-01", "2026-06-01", ["2026-06-01"]),
        ("2026-06-01", "2026-01-01", ["2026-06-01"]),
        ("2026-06-01", None, []),
    ],
)
def test_tables_each_by_a_date_of_their_own_hold_the_days_every_one_holds(
    orders_from, lines_from, said
):
    """As it was: from the later of their first days, and unsaid where one's is not known."""
    orders = counted("주문 수", "d.heads")
    known = shop(
        head=heads(newest_date="2026-11-30", earliest_date=orders_from),
        line=lines(newest_date="2026-11-30", earliest_date=lines_from),
    )
    asked = spec(orders, total(), period={"start": "2026-02-01", "end": "2026-02-28"})
    before = noted(asked, known).get("period.no_data_before", [])
    assert [n["earliest"] for n in before] == said


def test_a_period_part_of_which_the_parent_holds_says_up_to_when():
    known = shop(head=heads(**held("01-01", "06-30")), line=lines(**held("01-01", "11-30")))
    wide = {"start": "2026-06-01", "end": "2026-08-31"}
    said = noted(spec(total(), period=wide), known)
    assert said["period.covered_until"] == [{"start": "2026-06-01", "newest": "2026-06-30"}]
    assert "empty.after_newest" not in said


@pytest.mark.parametrize(
    "own, code, named",
    [
        (("01-01", "05-20"), "empty.after_newest", {"newest": "2026-05-20"}),
        (("08-01", "11-30"), "empty.before_earliest", {"earliest": "2026-08-01"}),
    ],
)
def test_counted_rows_the_data_holds_none_of_then_are_no_zero_either(own, code, named):
    """The orders paid in June are all there; the lines are of other months: whether June's had
    any is not known. Said of the lines, whose data it is."""
    known = shop(head=heads(**held("01-01", "11-30")), line=lines(**held(*own)))
    asked = spec(total(), filters=NOBODY)
    assert answered(asked, known) == [(None,)]
    said = noted(asked, known)
    assert said[code] == [{"table": "주문 줄", **named}]
    assert not {"period.no_data", "period.no_data_before", "period.covered_until"} & set(said)


@pytest.mark.parametrize("on", [PAID, {"table": "d.lines", "column": "shipped_on"}, None])
def test_a_bucket_of_the_rows_own_date_is_covered_by_their_own_data(on):
    """The orders are known to November and the lines to 15 July: whether August's shipments of
    an item are none or not loaded yet is not known, whatever the orders say. So it is of a
    period on the lines' own day too, named or not."""
    known = shop(head=heads(**held("01-01", "11-30")), line=lines(**held("01-01", "07-15")))
    late = [(*row[:3], day("08-05"), row[4]) if row[0] == 12 else row for row in ROWS["d.lines"]]
    asked = spec(
        total(filters=NOBODY),
        on=on,
        period=JUNE if on is PAID else {"start": "2026-06-01", "end": "2026-08-31"},
        dimensions=[by("d.lines", "shipped_on", "월", time_grain="month")],
    )
    assert sorted(answered(asked, known, ROWS | {"d.lines": late}), key=lambda r: r[0]) == [
        (day("06-01"), 0),
        (day("07-01"), 0),
        (day("08-01"), None),
    ]


def test_counted_rows_that_end_within_the_period_keep_their_zero_unsaid():
    """Their own newest day bounds no day of the orders': the total says nothing of it."""
    known = shop(head=heads(**held("01-01", "11-30")), line=lines(**held("01-01", "06-15")))
    asked = spec(total(), filters=NOBODY)
    assert answered(asked, known) == [(0,)]
    assert not {n for n in noted(asked, known) if n.startswith("empty.")}


# ======================================================================================
# The sense of time a question states
# ======================================================================================


def test_a_count_of_things_over_a_period_of_their_parent_s_date_is_read_so():
    """Pets of the owners who joined in June: a table of things has no time of its own, and what
    happened over the period is what its owner's date says."""
    pets = table(
        "d.pets",
        [column("pet", "bigint", "identifier"), column("owner", "bigint", "identifier")],
        role="dimension",
        key_columns=["pet"],
        key_verified=True,
        label="반려동물",
    )
    owners = table(
        "d.owners",
        [
            column("owner", "bigint", "identifier"),
            column("joined_on", "date", "time", label="가입일"),
        ],
        role="dimension",
        key_columns=["owner"],
        key_verified=True,
        label="보호자",
    )
    vets = table(
        "d.vets", [column("vet", "bigint", "identifier"), column("hired_on", "date", "time")]
    )
    known = snapshot([pets, owners, vets], [join("d.pets", "d.owners", ("owner", "owner"))])
    asked = spec(
        counted("마리 수", "d.pets"),
        on={"table": "d.owners", "column": "joined_on"},
        time_sense="period",
    )
    settled = by_sense(known, asked)
    assert settled.refused == ""
    assert [(n.code, n.params) for n in settled.notes] == [
        ("sense.own_date", {"measure": "마리 수", "column": "보호자.가입일"})
    ]
    rows = {
        "d.owners": [(1, day("06-05")), (2, day("07-05"))],
        "d.pets": [(1, 1), (2, 1), (3, 2), (4, None)],
    }
    assert answered(settled.spec, known, rows, sense_read=settled.read) == [(2,)]
    # A date no owner's row reaches stays unread, and what is no date.
    for on in ({"table": "d.vets", "column": "hired_on"}, {"table": "d.pets", "column": "pet"}):
        other = spec(counted("보호자 수", "d.owners"), on=on, time_sense="period")
        assert by_sense(known, other).code == "sense.no_time"
    # A figure said to be a metric's is its metric's to date, whatever table it names beside.
    of_metric = {"metric": "gone", "table": "d.pets", "label": "마리 수"}
    joined = {"table": "d.owners", "column": "joined_on"}
    assert not list(by_sense(known, spec(of_metric, on=joined, time_sense="period")).notes)
