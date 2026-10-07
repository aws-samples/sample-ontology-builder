"""Release 1.2: the definitions of COMPILER-DESIGN.md §2.1 and §2.3 phase 1 still answered
with other numbers, run on rows over synthetic knowledge. A moving average over periods
the data does not cover, a snapshot's periods on another table's axis, a metric's own date
beside a breakdown by the partition key, the time axis of figures met across tables, the
periods before a table's first partition, and specs that ask what cannot be counted.
"""

import logging
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.answer import Answer, answer
from knoria_core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Funnel,
    Measure,
    Period,
    QuerySpec,
    RowsIn,
    Step,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, on_duck, run, snapshot, table
from test_query_semantics import compiled as plan_compiled

from knoria_core.query.plan import PlanRefusal

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

# A snapshot taken on some days only: a period with no day taken is not covered.
STATES = table(
    "s.states",
    [
        column("taken_on", "string", "time", partition_key=True),
        column("subject_id", "string", "identifier"),
        column("score", "bigint", "measure"),
    ],
    role="snapshot",
    temporal_partition_keys=["taken_on"],
    latest_partition={"taken_on": "2026-08-02"},
    key_columns=["taken_on", "subject_id"],
    key_verified=True,
)


def _averaged(table_id: str, column_: str, periods: int) -> list[Measure]:
    """An average and its moving average of `periods` periods."""
    return [
        Measure(table=table_id, aggregation="avg", column=column_, label="평균"),
        Measure(label="이동 평균", derive=Derived(op="moving_average", of=0, periods=periods)),
    ]


def test_a_moving_average_of_an_average_has_no_value_over_a_period_the_snapshot_was_not_taken():
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.states", "score", 2),
        dimensions=[Dimension(table="s.states", column="taken_on", label="월", time_grain="month")],
        period=JULY,
    )
    rows = {"s.states": [("2026-07-01", "a", 4), ("2026-07-01", "b", 2)]}
    # June has no day taken: a window of two months is not whole, whatever July holds.
    assert run(snapshot([STATES]), spec, rows) == [(date(2026, 7, 1), 3.0, None)]


def test_a_moving_average_of_an_average_has_a_value_once_every_period_of_it_is_covered():
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.states", "score", 2),
        dimensions=[Dimension(table="s.states", column="taken_on", label="월", time_grain="month")],
        period=JULY,
    )
    rows = {"s.states": [("2026-06-30", "a", 6), ("2026-07-01", "a", 4), ("2026-07-01", "b", 2)]}
    assert run(snapshot([STATES]), spec, rows) == [(date(2026, 7, 1), 3.0, 4.5)]


def test_a_moving_average_of_an_average_past_the_newest_day_has_no_value():
    visits = table(
        "s.visits",
        [column("seen_on", "date", "time"), column("minutes", "double", "measure")],
        newest_date="2026-07-02",
    )
    spec = QuerySpec(
        answerable=True,
        measures=_averaged("s.visits", "minutes", 2),
        dimensions=[
            Dimension(table="s.visits", column="seen_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 3)),
    )
    rows = {
        "s.visits": [(date(2026, 6, 30), 1.0), (date(2026, 7, 1), 2.0), (date(2026, 7, 2), 4.0)]
    }
    assert run(snapshot([visits]), spec, rows) == [
        (date(2026, 7, 1), 2.0, 1.5),
        (date(2026, 7, 2), 4.0, 3.0),
        # The 3rd is after the newest day: its window is not covered.
        (date(2026, 7, 3), None, None),
    ]


def test_the_first_period_of_a_question_is_covered_by_the_days_taken_within_the_question():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.states", aggregation="count", label="대상"),
            Measure(label="직전", derive=Derived(op="previous", of=0)),
        ],
        dimensions=[
            Dimension(
                table="s.states", column="taken_on", label="월", time_grain="month", fill=True
            )
        ],
        period=Period(start=date(2026, 7, 15), end=date(2026, 8, 31)),
    )
    rows = {"s.states": [("2026-07-01", "a", 1), ("2026-08-02", "a", 1), ("2026-08-02", "b", 1)]}
    # July's day was taken before the question starts: its July is not covered. June,
    # read back whole, has no day either.
    assert run(snapshot([STATES]), spec, rows) == [
        (date(2026, 7, 1), None, None),
        (date(2026, 8, 1), 2, None),
    ]


VISITS = table(
    "s.visits",
    [
        column("seen_on", "date", "time"),
        column("subject_id", "string", "identifier"),
        column("minutes", "double", "measure"),
    ],
)


def test_a_snapshot_on_another_table_s_time_axis_is_covered_by_the_days_it_was_taken():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.visits", aggregation="sum", column="minutes", label="분"),
            Measure(table="s.states", aggregation="count", label="대상"),
            Measure(label="직전", derive=Derived(op="previous", of=1)),
        ],
        dimensions=[
            Dimension(table="s.visits", column="seen_on", label="일", time_grain="day", fill=True)
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 2)),
    )
    rows = {
        "s.visits": [(date(2026, 7, 1), "a", 3.0), (date(2026, 7, 2), "a", 5.0)],
        "s.states": [("2026-07-01", "a", 1)],
    }
    # The 2nd has no day of the snapshot: its count is not known, not 0.
    assert run(snapshot([VISITS, STATES]), spec, rows) == [
        (date(2026, 7, 1), 3.0, 1, None),
        (date(2026, 7, 2), 5.0, None, 1),
    ]


MEMBERS = table(
    "s.members",
    [column("member_id", "string", "identifier"), column("joined_on", "date", "time")],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
)
ORDERS = table(
    "s.orders",
    [column("ordered_on", "date", "time"), column("member_id", "string", "identifier")],
    newest_date="2026-07-31",
)
CALLS = table(
    "s.calls",
    [column("called_on", "date", "time"), column("member_id", "string", "identifier")],
    newest_date="2026-07-31",
)


def test_figures_met_across_tables_are_covered_along_their_own_time_axis_not_a_parent_s_date():
    shop = snapshot(
        [MEMBERS, ORDERS, CALLS],
        [
            join("s.orders", "s.members", ("member_id", "member_id")),
            join("s.calls", "s.members", ("member_id", "member_id")),
        ],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.orders", aggregation="count", label="주문"),
            Measure(table="s.calls", aggregation="count", label="문의"),
        ],
        dimensions=[
            Dimension(table="s.members", column="joined_on", label="가입월", time_grain="month"),
            Dimension(table="s.orders", column="ordered_on", label="월", time_grain="month"),
        ],
        period=JULY,
    )
    rows = {"s.members": [("m1", None)], "s.orders": [(date(2026, 7, 1), "m1")], "s.calls": []}
    # July is covered by the calls' data: none of them is 0, whatever the join month is
    # (the parts meet on the month written as text).
    found = [(joined, str(month)[:10], *rest) for joined, month, *rest in run(shop, spec, rows)]
    assert found == [(None, "2026-07-01", 1, 0)]


# Shipments sit in the partition of the day they were paid; a metric counts them by the
# day they shipped.
SHIPMENTS = table(
    "s.shipments",
    [
        column("paid_on", "string", "time", partition_key=True),
        column("shipped_on", "date", "time"),
    ],
    temporal_partition_keys=["paid_on"],
    latest_partition={"paid_on": "2026-07-31"},
)
SHIPPED = MetricKnowledge(
    id="s.shipments.shipped",
    name="shipped",
    label="출고",
    table="s.shipments",
    aggregation="count",
    target_column=None,
    time_column="shipped_on",
)


def test_a_metric_of_its_own_date_is_bucketed_on_it_beside_a_breakdown_by_the_partition_key():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="s.shipments.shipped", label="출고")],
        dimensions=[
            Dimension(table="s.shipments", column="paid_on", label="월", time_grain="month")
        ],
    )
    rows = {"s.shipments": [("2026-06-30", date(2026, 7, 2)), ("2026-07-01", date(2026, 7, 3))]}
    # Both shipped in July, one paid in June: the metric's month is the shipping month.
    found = [
        (str(month)[:10], n)
        for month, n in run(snapshot([SHIPMENTS], metrics=[SHIPPED]), spec, rows)
    ]
    assert found == [("2026-07-01", 2)]


def _sales(earliest: str | None):
    """Sales in dated partitions, the first of them known or not."""
    return table(
        "s.sales",
        [
            column("sold_on", "string", "time", partition_key=True),
            column("region", "string", "code"),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["sold_on"],
        latest_partition={"sold_on": "2026-07-31"},
        earliest_partition={"sold_on": earliest} if earliest else {},
    )


SALES_ROWS = {"s.sales": [("2026-03-02", "east", 5.0), ("2026-07-02", "east", 3.0)]}


def test_a_year_before_a_table_s_first_partition_is_not_known_rather_than_0():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="s.sales", aggregation="sum", column="amt", label="매출"),
            Measure(
                table="s.sales",
                aggregation="sum",
                column="amt",
                label="작년 매출",
                period_shift="year_ago",
            ),
        ],
        dimensions=[Dimension(table="s.sales", column="region", label="지역")],
        period=JULY,
    )
    shop = snapshot([_sales("2026-03-02")])
    assert run(shop, spec, SALES_ROWS) == [("east", 3.0, None)]
    said = [n.code for n in plan_compiled(shop, spec).notes]
    assert "empty.before_earliest" in said
    # Without the first partition known, a year before is taken to be covered (the
    # accepted limit): 0.
    assert run(snapshot([_sales(None)]), spec, SALES_ROWS) == [("east", 3.0, 0.0)]


def test_a_calendar_s_periods_before_a_table_s_first_partition_are_not_known_rather_than_0():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.sales", aggregation="count", label="건수")],
        dimensions=[
            Dimension(table="s.sales", column="sold_on", label="월", time_grain="month", fill=True)
        ],
        period=Period(start=date(2026, 1, 1), end=date(2026, 4, 30)),
    )
    shop = snapshot([_sales("2026-03-02")])
    found = [(str(month)[:10], n) for month, n in run(shop, spec, SALES_ROWS)]
    assert found == [
        ("2026-01-01", None),
        ("2026-02-01", None),
        ("2026-03-01", 1),
        ("2026-04-01", 0),
    ]
    assert "empty.before_earliest" in [n.code for n in plan_compiled(shop, spec).notes]
    unknown = [(str(m)[:10], n) for m, n in run(snapshot([_sales(None)]), spec, SALES_ROWS)]
    assert unknown == [("2026-01-01", 0), ("2026-02-01", 0), ("2026-03-01", 1), ("2026-04-01", 0)]


EVENTS = table(
    "s.events",
    [
        column("happened_on", "date", "time"),
        column("member_id", "string", "identifier"),
        column("kind", "string", "code"),
    ],
)
MEMBER_ROWS = {
    "s.members": [("m1", date(2026, 6, 1)), ("m2", date(2026, 6, 1))],
    "s.orders": [(date(2026, 7, 3), "m1"), (date(2026, 7, 20), "m1"), (date(2026, 7, 4), "m2")],
    "s.calls": [],
    "s.events": [(date(2026, 7, 1), "m1", "promo"), (date(2026, 7, 2), "m2", "promo")],
}
MEMBERS_SHOP = snapshot(
    [MEMBERS, ORDERS, CALLS, EVENTS],
    [
        join("s.orders", "s.members", ("member_id", "member_id")),
        join("s.events", "s.members", ("member_id", "member_id")),
    ],
)


def _after_first(kind: str) -> dict:
    """Orders within 7 days of each member's first event of a kind."""
    window = Window(
        column=ColumnRef(table="s.orders", column="ordered_on"),
        anchor=ColumnRef(table="s.events", column="happened_on"),
        anchor_pick="earliest",
        anchor_filters=[Condition(table="s.events", column="kind", op="=", value=kind)],
        end_days=7,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.orders", aggregation="count", label="주문")],
        windows=[window],
    )
    return spec.model_dump(mode="json")


class Retrying(FakeModel):
    """A model that writes one spec, then (read again) another."""

    def __init__(self, first: dict, then: dict):
        super().__init__(first)
        self.then = then

    def converse(self, **request):
        if self.calls:
            self.spec = self.then
        return super().converse(**request)


def _asked(model) -> Answer:
    return answer(
        "이벤트 뒤 7일 안의 주문",
        MEMBERS_SHOP,
        client=model,
        model_id="m",
        run_sql=on_duck(MEMBERS_SHOP, MEMBER_ROWS),
        today=date(2026, 9, 28),
    )


def test_a_date_picked_among_no_row_sends_the_spec_back_with_the_conditions_that_chose_none():
    model = Retrying(_after_first("promotion"), _after_first("promo"))
    result = _asked(model)
    # The first spec's anchor is of no row: every order is outside a window of no date.
    said = model.calls[1]["messages"][-1]["content"][0]["text"]
    assert "events에서 kind = promotion인 행이 없어" in said
    assert (result.status, result.rows) == ("answered", [["2"]])
    assert any(n.code == "answer.retried_picked_none" for n in result.notes)


def test_a_date_picked_among_no_row_twice_is_not_answered_with_zeros():
    model = Retrying(_after_first("promotion"), _after_first("promotion"))
    result = _asked(model)
    assert result.status == "failed"
    assert "kind = promotion인 행이 없어" in result.message
    assert [f.kind for f in result.fallthrough] == ["compile"]


# Tickets of kinds and channels; each figure counts its own kind.
TICKETS = table(
    "s.tickets",
    [
        column("opened_on", "date", "time"),
        column("channel", "string", "code"),
        column("kind", "string", "code"),
        column("minutes", "double", "measure"),
    ],
)
TICKET_ROWS = {
    "s.tickets": [
        (date(2026, 7, 1), "web", "bug", 3.0),
        (date(2026, 7, 2), "app", "ask", 5.0),
        (date(2026, 7, 3), "mail", "other", 7.0),
    ]
}


def _kind(label: str, kind: str, aggregation: str = "count") -> Measure:
    return Measure(
        table="s.tickets",
        aggregation=aggregation,
        column="minutes" if aggregation != "count" else None,
        label=label,
        filters=[Condition(table="s.tickets", column="kind", op="=", value=kind)],
    )


@pytest.mark.parametrize(
    "spec",
    [
        QuerySpec(
            answerable=True, measures=[Measure(table="s.nope", aggregation="count", label="n")]
        ),
        QuerySpec(
            answerable=True,
            measures=[_kind("버그", "bug")],
            dimensions=[Dimension(table="s.nope", column="x", label="x")],
        ),
        QuerySpec(
            answerable=True,
            measures=[_kind("버그", "bug")],
            filters=[Condition(table="s.nope", column="x", op="=", value="1")],
        ),
        QuerySpec(
            answerable=True, measures=[_kind("버그", "bug")], rows_in=[RowsIn(table="s.nope")]
        ),
        pytest.param(
            QuerySpec(
                answerable=True,
                measures=[_kind("버그", "bug")],
                period=Period(
                    start=date(2026, 7, 1),
                    end=date(2026, 7, 2),
                    column=ColumnRef(table="s.nope", column="x"),
                ),
            ),
            marks=pytest.mark.xfail(
                strict=True,
                reason="words: a period on a table the knowledge does not hold is refused as "
                "another table's date (period.column_elsewhere), not by its name; phase 1 "
                "named it",
            ),
        ),
    ],
)
def test_a_table_the_knowledge_does_not_hold_is_refused_by_name(spec):
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(snapshot([TICKETS]), spec)
    assert refused.value.code == "table.unknown"
    assert refused.value.params["table"] == "s.nope"


def test_an_aggregate_of_a_value_without_its_column_is_refused_not_counted_as_1():
    for aggregation in ["count_distinct", "avg", "sum", "max"]:
        spec = QuerySpec(
            answerable=True,
            measures=[
                Measure(
                    table="s.tickets",
                    aggregation=aggregation,
                    label="값",
                    filters=[Condition(table="s.tickets", column="kind", op="=", value="bug")],
                )
            ],
        )
        with pytest.raises(PlanRefusal) as refused:
            plan_compiled(snapshot([TICKETS]), spec)
        assert refused.value.code == "measure.needs_column"


def _refused(spec: QuerySpec, code: str) -> None:
    with pytest.raises(PlanRefusal) as refused:
        plan_compiled(MEMBERS_SHOP, spec)
    assert refused.value.code == code


def test_specs_that_say_two_things_at_once_or_an_empty_range_are_refused():
    count = [Measure(table="s.orders", aggregation="count", label="주문")]
    _refused(
        QuerySpec(
            answerable=True,
            measures=count,
            period=Period(start=date(2026, 7, 31), end=date(2026, 7, 1)),
        ),
        "period.order",
    )
    backwards = Window(
        column=ColumnRef(table="s.orders", column="ordered_on"),
        anchor=ColumnRef(table="s.members", column="joined_on"),
        start_days=10,
        end_days=0,
    )
    _refused(QuerySpec(answerable=True, measures=count, windows=[backwards]), "window.empty")
    _refused(
        QuerySpec(
            answerable=True,
            measures=[count[0].model_copy(update={"window": backwards})],
        ),
        "window.empty",
    )
    # Asked back and answered at once: test_refusals (phase 1 refused it, the plan answers).
    funnel = Funnel(
        table="s.events",
        subject="member_id",
        time="happened_on",
        steps=[Step(label="a"), Step(label="b")],
    )
    _refused(QuerySpec(answerable=True, measures=count, funnel=funnel), "funnel.fields")
    _refused(
        QuerySpec(
            answerable=True,
            measures=count,
            dimensions=[
                Dimension(table="s.orders", column="member_id", label="회원", time_grain="month")
            ],
        ),
        "time.not_time",
    )


def test_a_pattern_or_a_bound_given_several_values_is_refused_not_read_as_the_first():
    for op in ["like", "not like", ">", "<="]:
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table="s.tickets", aggregation="count", label="n")],
            filters=[Condition(table="s.tickets", column="kind", op=op, value=["b%", "a%"])],
        )
        with pytest.raises(PlanRefusal) as refused:
            plan_compiled(snapshot([TICKETS]), spec)
        assert refused.value.code == "filter.one_value"


def test_a_question_window_a_figure_s_rows_do_not_reach_is_refused_and_its_own_window_counts():
    window = Window(
        column=ColumnRef(table="s.orders", column="ordered_on"),
        anchor=ColumnRef(table="s.members", column="joined_on"),
        end_days=40,
    )
    size = Measure(table="s.members", aggregation="count", label="회원")
    orders = Measure(table="s.orders", aggregation="count", label="40일 주문")
    by_month = [
        Dimension(table="s.members", column="joined_on", label="가입월", time_grain="month")
    ]
    _refused(
        QuerySpec(answerable=True, measures=[size, orders], dimensions=by_month, windows=[window]),
        "window.unreachable",
    )
    own = QuerySpec(
        answerable=True,
        measures=[size, orders.model_copy(update={"window": window})],
        dimensions=by_month,
    )
    # Both members joined in June; m1's order of 7/20 is 49 days after: outside. The
    # orders are counted by their own month (D12: a time bucket over figures of two
    # tables buckets each by its own date), the interpreter's: June's members, July's
    # orders. (Phase 1 counted the orders by their member's month.)
    found = [(str(m)[:10], *rest) for m, *rest in run(MEMBERS_SHOP, own, MEMBER_ROWS)]
    assert found == [("2026-06-01", 2, 0), ("2026-07-01", 0, 2)]


def test_a_group_no_figure_counts_is_a_row_of_0_however_many_figures_are_asked():
    """§2.3 rule 1 (ruled 2026-10-01; release 1.2 left such a group out): the groups are
    the question's rows', so every channel is a row whichever figures are asked."""
    by_channel = [Dimension(table="s.tickets", column="channel", label="채널")]
    alone = QuerySpec(answerable=True, measures=[_kind("버그", "bug")], dimensions=by_channel)
    both = alone.model_copy(update={"measures": [_kind("버그", "bug"), _kind("문의", "ask")]})
    shop = snapshot([TICKETS])
    assert sorted(run(shop, alone, TICKET_ROWS)) == [("app", 0), ("mail", 0), ("web", 1)]
    # The mail ticket is neither figure's: its channel is a row of 0 for both.
    assert sorted(run(shop, both, TICKET_ROWS)) == [
        ("app", 0, 1),
        ("mail", 0, 0),
        ("web", 1, 0),
    ]


# Visits in dated partitions, the newest the 31st; orders of members, one of no member.
VISITS_DATED = table(
    "s.visits",
    [
        column("seen_on", "string", "time", partition_key=True),
        column("member_id", "string", "identifier"),
    ],
    temporal_partition_keys=["seen_on"],
    latest_partition={"seen_on": "2026-07-31"},
)
PRESENCE_SHOP = snapshot(
    [MEMBERS, ORDERS, CALLS, VISITS_DATED],
    [
        join("s.orders", "s.members", ("member_id", "member_id")),
        join("s.calls", "s.members", ("member_id", "member_id")),
        join("s.visits", "s.members", ("member_id", "member_id")),
    ],
)
PRESENCE_ROWS = {
    "s.members": [("m1", None), ("m2", None)],
    "s.orders": [(date(2026, 7, 1), "m1"), (date(2026, 7, 2), None), (date(2026, 7, 3), "m2")],
    "s.calls": [(date(2026, 7, 1), "m1")],
    "s.visits": [("2026-07-31", "m1"), ("2026-07-30", "m2")],
}
ORDERED = Measure(table="s.orders", aggregation="count", label="주문")
VISITED = Dimension(table="s.orders", label="방문", rows_in=RowsIn(table="s.visits"))


def test_a_row_of_no_subject_is_in_no_group_of_rows_elsewhere_on_every_path():
    for measures, want in [
        ([ORDERED], [("없음", 1), ("있음", 1)]),
        (
            [ORDERED, Measure(label="비중", derive=Derived(op="share", of=0))],
            [("없음", 1, 0.5), ("있음", 1, 0.5)],
        ),
        (
            [ORDERED, Measure(table="s.calls", aggregation="count", label="문의")],
            [("없음", 1, 0), ("있음", 1, 1)],
        ),
    ]:
        spec = QuerySpec(answerable=True, measures=measures, dimensions=[VISITED])
        # The order of no member is neither with visits nor without: no NULL group, said.
        assert sorted(run(PRESENCE_SHOP, spec, PRESENCE_ROWS)) == want
        said = [n.code for n in plan_compiled(PRESENCE_SHOP, spec).notes]
        assert "rows_in.no_subject" in said


def test_rows_elsewhere_asked_with_no_period_are_read_on_that_table_s_newest_partition():
    newest = QuerySpec(answerable=True, measures=[ORDERED], rows_in=[RowsIn(table="s.visits")])
    # m2's visit is of the 30th: not the question's scope, the newest partition.
    assert run(PRESENCE_SHOP, newest, PRESENCE_ROWS) == [(1,)]
    assert "rows_in.latest" in [n.code for n in plan_compiled(PRESENCE_SHOP, newest).notes]
    ever = newest.model_copy(update={"rows_in": [RowsIn(table="s.visits", within="ever")]})
    assert run(PRESENCE_SHOP, ever, PRESENCE_ROWS) == [(2,)]


def test_a_snapshot_s_group_of_no_row_on_the_last_day_is_still_a_group_of_0():
    tiers = table(
        "s.tiers",
        [
            column("taken_on", "string", "time", partition_key=True),
            column("subject_id", "string", "identifier"),
            column("tier", "string", "code"),
        ],
        role="snapshot",
        temporal_partition_keys=["taken_on"],
        latest_partition={"taken_on": "2026-07-02"},
        key_columns=["taken_on", "subject_id"],
        key_verified=True,
    )
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="s.tiers", aggregation="count", label="대상")],
        dimensions=[Dimension(table="s.tiers", column="tier", label="등급")],
        period=JULY,
    )
    rows = {"s.tiers": [("2026-07-01", "a", "gold"), ("2026-07-02", "b", "silver")]}
    # Counted on the period's last day, grouped over every day's rows.
    assert sorted(run(snapshot([tiers]), spec, rows)) == [("gold", 0), ("silver", 1)]


def test_a_date_picked_among_no_row_is_checked_within_what_the_answer_scanned(caplog):
    """The check runs only when an answer says nothing; it reads a part of what the
    answer's own pick read, so it may not scan more than the answer did."""
    duck = on_duck(MEMBERS_SHOP, MEMBER_ROWS)
    calls = []

    def run_sql(table: str, sql: str, *checked: str, max_scanned_bytes: int | None = None):
        found = duck(table, sql, *checked)
        calls.append(max_scanned_bytes)
        return replace(found, scanned_bytes=4096 if max_scanned_bytes is None else 512)

    model = Retrying(_after_first("promotion"), _after_first("promo"))
    with caplog.at_level(logging.INFO, logger="knoria_core.query.answer"):
        answer(
            "이벤트 뒤 7일 안의 주문",
            MEMBERS_SHOP,
            client=model,
            model_id="m",
            run_sql=run_sql,
            today=date(2026, 9, 28),
        )
    # The answer, its check (capped at the answer's 4096 bytes), the answer read again.
    assert calls == [None, 4096, None]
    assert "point check s.events scanned 512 bytes (answer 4096)" in caplog.text


def test_the_direct_path_is_told_which_partitions_a_period_of_an_event_table_reads():
    """The direct path was reading an event table's dated partitions as a snapshot's (its
    newest partition alone, a day of a month). Its catalog says the partition key; the
    measured distance of each date from it misled the model and is not given."""
    from knoria_core.knowledge.model import PartitionLag
    from knoria_core.query.direct import SYSTEM, catalog

    lag = PartitionLag(min_days=-2, max_days=0, first="2026-07-16", last="2026-07-29", rows=9)
    sales = table(
        "s.sales",
        [
            column("load_day", "string", "time", partition_key=True),
            column("paid_at", "timestamp", "time"),
            column("amount", "double", "measure"),
        ],
        temporal_partition_keys=["load_day"],
        latest_partition={"load_day": "2026-07-29"},
        partition_lag={"paid_at": lag},
    )
    users = table(
        "s.users",
        [column("day", "string", "time", partition_key=True), column("id", "string", "identifier")],
        role="snapshot",
        temporal_partition_keys=["day"],
        latest_partition={"day": "2026-07-29"},
    )
    entries = {t["table"]: t for t in catalog(snapshot([sales, users]))["tables"]}
    assert entries["s.sales"]["partition"] == {"key": "load_day", "newest": "2026-07-29"}
    with_first = sales.model_copy(update={"earliest_partition": {"load_day": "2026-03-28"}})
    [entry] = catalog(snapshot([with_first]))["tables"]
    assert entry["partition"] == {"key": "load_day", "first": "2026-03-28", "newest": "2026-07-29"}
    # The key's sampled values are the profiled partition's day alone: not shown.
    keyed = sales.model_copy(
        update={
            "columns": [
                c.model_copy(update={"values": ["2026-07-29"]}) if c.partition_key else c
                for c in sales.columns
            ]
        }
    )
    [entry] = catalog(snapshot([keyed]))["tables"]
    assert "values" not in next(c for c in entry["columns"] if c["name"] == "load_day")
    # A snapshot says its partition range too, and its rules pin no day: an earlier day
    # of it is the question's to read (its newest is the default the prompt states).
    assert entries["s.users"]["partition"] == {"key": "day", "newest": "2026-07-29"}
    assert not any("2026-07-29" in r for r in entries["s.users"].get("rules", []))
    assert "`partition`" in SYSTEM and "never added up across partitions" in SYSTEM


def _lagged(min_days: int, max_days: int):
    from knoria_core.knowledge.model import PartitionLag

    lag = PartitionLag(
        min_days=min_days, max_days=max_days, first="2026-07-16", last="2026-07-31", rows=9
    )
    return SHIPMENTS.model_copy(update={"partition_lag": {"shipped_on": lag}})


def _shipped_between(start: date, end: date) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric="s.shipments.shipped", label="출고")],
        period=Period(start=start, end=end),
    )


def test_a_period_on_a_date_that_lags_its_partition_reads_the_partitions_it_can_be_in():
    """A shipment paid on 07-05 and shipped on 07-25 sits in the 07-05 partition: a period
    of shipping days from 07-06 read the partitions of its own days and lost it, so the
    two halves of a period added up to less than the whole (oracle M6)."""
    rows = {
        "s.shipments": [
            ("2026-06-01", date(2026, 6, 1)),
            ("2026-07-05", date(2026, 7, 25)),
            ("2026-07-10", date(2026, 7, 10)),
        ]
    }
    shop = snapshot([_lagged(0, 20)], metrics=[SHIPPED])
    whole = run(shop, _shipped_between(date(2026, 6, 1), date(2026, 8, 31)), rows)
    first = run(shop, _shipped_between(date(2026, 6, 1), date(2026, 7, 5)), rows)
    second = run(shop, _shipped_between(date(2026, 7, 6), date(2026, 8, 31)), rows)
    assert (whole, first, second) == ([(3,)], [(1,)], [(2,)])
    plan = plan_compiled(shop, _shipped_between(date(2026, 7, 6), date(2026, 8, 31)))
    # Said in how it was computed: the partitions read for the lag measured (scan.lag).
    assert "scan.lag" in [n.code for n in plan.basis]


def test_a_date_found_before_its_partition_widens_the_partitions_after_the_period():
    """A refund of a payment: the payment's date is up to days before the refund's
    partition (a negative lag), so the partitions read run past the period's end."""
    rows = {"s.shipments": [("2026-07-20", date(2026, 7, 3))]}
    shop = snapshot([_lagged(-30, 0)], metrics=[SHIPPED])
    assert run(shop, _shipped_between(date(2026, 7, 1), date(2026, 7, 5)), rows) == [(1,)]


def test_a_date_on_the_same_day_as_its_partition_reads_the_period_s_own_partitions_quietly():
    shop = snapshot([_lagged(0, 0)], metrics=[SHIPPED])
    compiled = plan_compiled(shop, _shipped_between(date(2026, 7, 6), date(2026, 7, 31)))
    assert "'2026-07-06' AND '2026-07-31'" in compiled.sql
    codes = {n.code for n in compiled.notes}
    assert "period.partition_lag" not in codes and "period.partition_other" not in codes


def test_a_period_on_a_date_never_measured_from_its_partition_reads_every_partition():
    """Its rows can be in any partition: pinned to the period's own days a row loaded late
    was lost, and a low number with a note is still quoted. Read all, bounded by the
    question's scan limit, and said."""
    rows = {"s.shipments": [("2026-07-05", date(2026, 7, 25))]}
    shop = snapshot([SHIPMENTS], metrics=[SHIPPED])
    spec = _shipped_between(date(2026, 7, 6), date(2026, 7, 31))
    assert run(shop, spec, rows) == [(1,)]
    compiled = plan_compiled(shop, spec)
    assert "paid_on" not in compiled.sql.split("WHERE", 1)[1]
    assert "period.lag_unmeasured" in {n.code for n in compiled.notes}


def test_a_lag_beyond_the_partitions_a_table_holds_widens_to_them_and_no_further():
    table = _lagged(-800_000, 800_000).model_copy(
        update={"earliest_partition": {"paid_on": "2026-03-28"}}
    )
    from knoria_core.knowledge.sql import partition_days

    days = partition_days(table, "paid_on", ["shipped_on"], date(2026, 7, 1), date(2026, 7, 31))
    assert (days.start, days.end) == (date(2026, 3, 28), date(2026, 7, 31))
