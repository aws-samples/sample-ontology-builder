"""resolve: a spec's names, dates and joins bound to the knowledge, or a coded refusal
(COMPILER-DESIGN.md §2.1)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.model import JoinKnowledge, MetricKnowledge
from knoria_core.query.plan.bound import OwnRule, ParentRule, TimedMeasure, TimelessMeasure
from knoria_core.query.plan.errors import ResolveError, Unsupported
from knoria_core.query.plan.resolve import resolve, set_fields
from knoria_core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Gap,
    Measure,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

T = date(2026, 9, 27)
JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))

ORDERS = table(
    "dw.orders",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("ordered_on", "date", "time"),
        column("shipped_on", "date", "time"),
        column("user_id", "string", "identifier"),
        column("status", "string", "code", excludes_rows_when="CANCEL"),
        column("amt", "double", "measure"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "20260729"},
)
USERS = table(
    "dw.users",
    [
        column("user_id", "string", "identifier"),
        column("guild_id", "string", "identifier"),
        column("signup_on", "date", "time"),
    ],
    role="dimension",
    key_columns=["user_id"],
    key_verified=True,
)
GUILDS = table(
    "dw.guilds",
    [
        column("guild_id", "string", "identifier"),
        column("banned_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["guild_id"],
    key_verified=True,
)
LOGS = table(
    "dw.logs",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("event_dt", "string", "time"),
        column("user_id", "string", "identifier"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
)
DAILY = table(
    "dw.daily",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("user_id", "string", "identifier"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    key_columns=["base_dt", "user_id"],
    key_verified=True,
)
ORDERED = MetricKnowledge(
    id="dw.orders.ordered",
    name="ordered",
    label="주문액",
    table="dw.orders",
    aggregation="sum",
    target_column="amt",
    time_column="ordered_on",
)
SHOP = snapshot(
    [ORDERS, USERS, GUILDS, LOGS, DAILY],
    [
        join("dw.orders", "dw.users", ("user_id", "user_id")),
        join("dw.users", "dw.guilds", ("guild_id", "guild_id")),
        join("dw.logs", "dw.users", ("user_id", "user_id")),
        join("dw.daily", "dw.users", ("user_id", "user_id")),
    ],
    [ORDERED],
)


def bound(spec, knowledge=SHOP, **options):
    return resolve(knowledge, spec, today=T, **options)


def amount(**extra):
    return Measure(table="dw.orders", aggregation="sum", column="amt", label="금액", **extra)


def refused(code, spec, knowledge=SHOP, kind=ResolveError, **options):
    with pytest.raises(kind) as error:
        bound(spec, knowledge, **options)
    assert error.value.code == code, error.value
    return error.value


def test_a_metric_is_counted_by_its_own_date_whatever_else_the_spec_names():
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.orders.ordered", label="주문액")],
        dimensions=[
            Dimension(table="dw.orders", column="shipped_on", label="월", time_grain="month")
        ],
        period=JULY,
    )
    [m] = bound(spec).measures
    assert isinstance(m, TimedMeasure) and m.time.name == "ordered_on"
    assert m.own_date is not None and m.own_date.name == "ordered_on"


def test_an_ad_hoc_figure_takes_the_named_date_then_its_trend_s_then_asks_which():
    named = QuerySpec(
        answerable=True,
        measures=[amount()],
        period=JULY.model_copy(
            update={"column": ColumnRef(table="dw.orders", column="shipped_on")}
        ),
    )
    assert bound(named).measures[0].time.name == "shipped_on"
    trend = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")
        ],
        period=JULY,
    )
    assert bound(trend).measures[0].time.name == "ordered_on"
    asked = refused("time.ambiguous", QuerySpec(answerable=True, measures=[amount()], period=JULY))
    assert "ordered_on" in asked.text and "shipped_on" in asked.text
    # Bucketed by both dates, a figure of no date of its own is asked which, both named.
    both = trend.model_copy(
        update={
            "dimensions": [
                *trend.dimensions,
                Dimension(
                    table="dw.orders", column="shipped_on", label="출고월", time_grain="month"
                ),
            ]
        }
    )
    asked = refused("time.ambiguous", both)
    assert "ordered_on" in asked.text and "shipped_on" in asked.text


def test_without_a_period_a_figure_of_two_dates_takes_none():
    [m] = bound(QuerySpec(answerable=True, measures=[amount()])).measures
    assert isinstance(m, TimelessMeasure)


def test_a_dated_partition_is_the_period_s_date_only_when_the_table_has_no_other():
    logs = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.logs", aggregation="count", label="로그")],
        period=JULY,
    )
    assert bound(logs).measures[0].time.name == "event_dt"
    daily = logs.model_copy(
        update={"measures": [Measure(table="dw.daily", aggregation="count", label="유저")]}
    )
    assert bound(daily).measures[0].time.name == "base_dt"
    no_date = snapshot([USERS.model_copy(update={"columns": USERS.columns[:2]})])
    users = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.users", aggregation="count", label="유저")],
        period=JULY,
    )
    refused("period.no_time", users, no_date)


def test_a_column_is_bound_with_its_form_and_whether_it_may_hold_no_value():
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.logs", aggregation="count_distinct", column="user_id", label="유저")
        ],
        dimensions=[
            Dimension(table="dw.logs", column="base_dt", label="일", time_grain="day"),
            Dimension(table="dw.logs", column="event_dt", label="이벤트일", time_grain="day"),
            Dimension(table="dw.users", column="user_id", label="유저"),
        ],
    )
    key, event, user = (d.column for d in bound(spec).dimensions)
    assert (key.form, key.nullable, key.partition_key) == ("iso_date", False, True)
    assert (event.form, event.nullable) == ("iso_or_compact", True)
    assert (user.form, user.nullable) == (None, False)  # a verified key
    assert [j.parent.id for j in user.via] == ["dw.users"]
    orders = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[Dimension(table="dw.orders", column="base_dt", label="일", time_grain="day")],
    )
    assert bound(orders).dimensions[0].column.form == "compact_date"


def _two_ways(first: float | None, second: float | None):
    """Orders reach the guilds through users, and through a guild column of their own
    kept in a copy of the users table: two chains of two joins each."""
    copy = USERS.model_copy(update={"id": "dw.users2", "name": "users2"})
    orders = ORDERS.model_copy(
        update={"columns": [*ORDERS.columns, column("buyer_id", "string", "identifier")]}
    )

    def measured(child, parent, pairs, coverage):
        return JoinKnowledge(
            id=f"{child}->{parent}",
            child_table=child,
            parent_table=parent,
            pairs=pairs,
            cardinality="N:1",
            inner_safe=True,
            coverage=coverage,
        )

    return snapshot(
        [orders, USERS, copy, GUILDS],
        [
            measured("dw.orders", "dw.users", [("user_id", "user_id")], first),
            measured("dw.orders", "dw.users2", [("buyer_id", "user_id")], second),
            measured("dw.users", "dw.guilds", [("guild_id", "guild_id")], 1.0),
            measured("dw.users2", "dw.guilds", [("guild_id", "guild_id")], 1.0),
        ],
    )


def test_a_join_path_is_the_one_measured_strongest_and_two_alike_are_asked_about():
    spec = QuerySpec(
        answerable=True,
        measures=[amount()],
        dimensions=[Dimension(table="dw.guilds", column="guild_id", label="길드")],
    )
    [d] = bound(spec, _two_ways(0.99, 0.6)).dimensions
    assert [j.parent.id for j in d.column.via] == ["dw.users", "dw.guilds"]
    assert d.column.via[0].evidence.coverage == 0.99
    assert d.column.via[0].evidence.beaten  # the chain it was chosen over, for explain
    alike = refused("path.ambiguous", spec, _two_ways(0.9, 0.9))
    assert "dw.users(" in alike.text and "dw.users2(" in alike.text


def test_rules_are_inherited_through_every_parent_even_beside_the_table_s_own():
    spec = QuerySpec(answerable=True, measures=[amount()])
    rules = dict(bound(spec).rules)["dw.orders"]
    own = [r for r in rules if isinstance(r, OwnRule)]
    [through_users] = [r for r in rules if isinstance(r, ParentRule)]
    assert [(r.column.name, r.value) for r in own] == [("status", "CANCEL")]
    # Users mark nothing themselves: their guild's rule, one join further, reaches orders.
    [through_guilds] = through_users.rules
    assert isinstance(through_guilds, ParentRule)
    assert [(r.column.name, r.value) for r in through_guilds.rules] == [("banned_yn", "Y")]


def test_a_relative_period_is_found_on_the_calendar_and_its_coverage_measured():
    spec = PlanSpec(
        answerable=True,
        measures=[Measure(metric="dw.orders.ordered", label="주문액")],
        period=RelativePeriod(relative="last_month"),
    )
    # August, whatever day the data reaches: it holds up to 07-29.
    period = bound(spec).period
    assert (period.start, period.end, period.asked) == (
        date(2026, 8, 1),
        date(2026, 8, 31),
        "last_month",
    )
    assert (period.clock, period.covered_until) == (T, date(2026, 7, 29))


def test_a_period_named_on_a_date_is_a_date_of_the_counted_rows_that_a_figure_counts_by():
    on = lambda table_id, name: JULY.model_copy(  # noqa: E731
        update={"column": ColumnRef(table=table_id, column=name)}
    )
    metric = [Measure(metric="dw.orders.ordered", label="주문액")]
    unused = refused(
        "period.column_unused",
        QuerySpec(answerable=True, measures=metric, period=on("dw.orders", "shipped_on")),
    )
    assert "ordered_on" in unused.text
    refused(
        "period.column_elsewhere",
        QuerySpec(answerable=True, measures=[amount()], period=on("dw.users", "signup_on")),
    )
    refused(
        "period.column_not_time",
        QuerySpec(answerable=True, measures=[amount()], period=on("dw.orders", "amt")),
    )


@pytest.mark.parametrize(
    "condition, code",
    [
        (Condition(table="dw.orders", column="status", op="in", value=[]), "filter.empty_list"),
        (Condition(table="dw.orders", column="amt", op=">", value=["1", "2"]), "filter.one_value"),
        (Condition(table="dw.orders", column="amt", op="between", value=["1"]), "filter.between"),
        (Condition(table="dw.orders", column="amt", op=">", value="many"), "filter.value_type"),
        (Condition(table="dw.orders", column="status", op="like", value=""), "filter.no_value"),
        (Condition(table="dw.orders", column="nothing", op="=", value="x"), "column.unknown"),
        (Condition(table="dw.nothing", column="x", op="=", value="x"), "table.unknown"),
    ],
)
def test_a_condition_the_knowledge_cannot_read_as_written_is_refused(condition, code):
    refused(code, QuerySpec(answerable=True, measures=[amount()], filters=[condition]))


def test_a_shape_the_plan_does_not_compute_yet_is_refused_naming_its_field():
    gap = QuerySpec(
        answerable=True,
        measures=[
            amount(),
            Measure(
                table="dw.orders",
                aggregation="avg",
                label="간격",
                gap=Gap(by="ordered_on", per="user_id"),
            ),
        ],
    )
    assert refused("plan.unplanned", gap, kind=Unsupported).params == {"field": "measures[1].gap"}
    during = QuerySpec(
        answerable=True,
        measures=[amount()],
        windows=[
            Window(
                column=ColumnRef(table="dw.orders", column="ordered_on"),
                anchor=ColumnRef(table="dw.users", column="signup_on"),
                end_days=7,
            )
        ],
    )
    assert refused("plan.unplanned", during, kind=Unsupported).params == {"field": "windows"}


def test_figures_of_two_tables_are_bound_as_a_part_each_met_on_the_breakdown():
    by_guild = Dimension(table="dw.guilds", column="guild_id", label="길드")
    across = bound(
        QuerySpec(
            answerable=True,
            measures=[amount(), Measure(table="dw.logs", aggregation="count", label="로그")],
            dimensions=[by_guild],
            filters=[Condition(table="dw.users", column="guild_id", op="!=", value="g0")],
        )
    )
    assert [p.tables[0].id for p in across.parts] == ["dw.orders", "dw.logs"]
    # Each part reads the breakdown and the condition through its own joins, and keeps
    # the measures' places in the whole spec.
    orders, logs = across.parts
    assert [m.index for m in orders.measures] == [0] and [m.index for m in logs.measures] == [1]
    assert [j.child for j in logs.dimensions[0].column.via] == ["dw.logs", "dw.users"]
    assert logs.filters[0][0] == "filters[0]"
    assert [m.index for m in across.measures] == [0, 1]


def test_the_fields_a_spec_sets_are_its_leaves_other_than_the_answer_s_words():
    spec = QuerySpec(
        answerable=True,
        reason="가정",
        measures=[
            amount(filters=[Condition(table="dw.orders", column="status", op="=", value="OK")])
        ],
        period=JULY,
    )
    assert set_fields(spec) == {
        "measures[0].table",
        "measures[0].aggregation",
        "measures[0].column",
        "measures[0].label",
        "measures[0].filters[0].table",
        "measures[0].filters[0].column",
        "measures[0].filters[0].op",
        "measures[0].filters[0].value",
        "period.start",
        "period.end",
    }
