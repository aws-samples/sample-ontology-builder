"""check: the invariants that cross nodes (COMPILER-DESIGN.md §2.4), each shown to catch
the plan that breaks it; and every refusal code, made once."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from sqlglot import exp

from knoria_core.knowledge.model import Filter as MetricFilter
from knoria_core.query import refusals as refusal_table
from knoria_core.query.plan import compile_plan
from knoria_core.query.plan.bound import Additivity
from knoria_core.query.plan.check import (
    check_i1,
    check_i2,
    check_i3,
    check_i5,
    check_i6,
    check_i8,
    check_i9,
    check_i10,
    check_i11,
    check_i12,
    check_i13,
    check_i14,
    project_of,
)
from knoria_core.query.plan.derived import plan_derived
from knoria_core.query.plan.errors import PlanBug, PlanRefusal, ResolveError, Unsupported
from knoria_core.query.plan.lower import lower
from knoria_core.query.plan.nodes import (
    Aggregate,
    Combine,
    Filter,
    InPeriod,
    Limit,
    Meet,
    Part,
    SemiJoin,
    Sort,
    TimedAgg,
    walk,
)
from knoria_core.query.plan.resolve import resolve
from knoria_core.query.plan.single import plan_single
from knoria_core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    DatePoint,
    Derived,
    Dimension,
    During,
    Funnel,
    Gap,
    InnerQuery,
    Measure,
    MeasureCompare,
    Period,
    PlanSpec,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Step,
    Top,
    TopPerGroup,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_join_days import BY_COUNTRY as DAYS_ASKED
from test_join_days import MISMATCHED as DAYS_NOT_ALIKE
from test_plan_entered import KNOWN as STICKY
from test_plan_entered import USERS, _with_metrics, churned, metric_spec
from test_plan_entered import spec as sticky_spec
from test_plan_resolve import SHOP, T, _two_ways
from test_query_semantics import column, snapshot, table

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
STICKY_METRICS = _with_metrics()
# The sticky value's table followed by no verified key (test_plan_entered.py).
UNFOLLOWED = STICKY.model_copy(
    update={"tables": [USERS.model_copy(update={"key_verified": False})]}
)
ORDERED_ON = ColumnRef(table="dw.orders", column="ordered_on")


def planned(**fields):
    bound = resolve(SHOP, QuerySpec(answerable=True, **fields), today=T)
    return bound, plan_single(bound)


def amount(**extra):
    return Measure(table="dw.orders", aggregation="sum", column="amt", label="금액", **extra)


def bug(code, check, *args):
    with pytest.raises(PlanBug) as found:
        check(*args)
    assert found.value.code == code, found.value
    return found.value


def test_refusals_and_plan_bugs_are_different_kinds():
    assert issubclass(ResolveError, PlanRefusal) and issubclass(Unsupported, PlanRefusal)
    assert not issubclass(PlanBug, PlanRefusal) and not issubclass(PlanRefusal, PlanBug)


def test_i1_a_plan_that_leaves_a_set_field_out_is_a_bug():
    bound, plan = planned(
        measures=[amount()],
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
        ],
        top=Top(n=2),
    )
    check_i1(plan, bound)
    assert isinstance(plan, Sort) and isinstance(plan.input, Limit)
    forgot = replace(plan, input=replace(plan.input, source=frozenset()))
    assert "top.n" in bug("bug.unconsumed", check_i1, forgot, bound).text


def _replace_node(plan, old, new):
    if plan is old:
        return new
    inner = getattr(plan, "input", None)
    return replace(plan, input=_replace_node(inner, old, new)) if inner is not None else plan


def test_i2_a_period_off_the_measures_time_or_a_measure_without_its_period_is_a_bug():
    bound, plan = planned(
        measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON})
    )
    check_i2(plan, bound)
    period = next(
        n for n in walk(plan) if isinstance(n, Filter) and isinstance(n.predicate, InPeriod)
    )
    shipped = replace(period.predicate.column, name="shipped_on")
    moved = _replace_node(
        plan, period, replace(period, predicate=replace(period.predicate, column=shipped))
    )
    bug("bug.period_column", check_i2, moved, bound)
    dropped = _replace_node(plan, period, period.input)
    bug("bug.period_column", check_i2, dropped, bound)


def test_i6_a_table_reached_two_ways_in_one_plan_is_a_bug():
    knowledge = _two_ways(0.99, 0.6)
    bound = resolve(
        knowledge,
        QuerySpec(
            answerable=True,
            measures=[amount()],
            dimensions=[Dimension(table="dw.guilds", column="guild_id", label="길드")],
        ),
        today=T,
    )
    plan = plan_single(bound)
    check_i6(plan)
    other = (
        resolve(
            knowledge,
            QuerySpec(
                answerable=True,
                measures=[amount()],
                dimensions=[Dimension(table="dw.users2", column="guild_id", label="길드")],
            ),
            today=T,
        )
        .dimensions[0]
        .column.via
    )
    [through_copy] = other
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    key = grouped.grain[0]
    guilds = replace(key.column, via=(through_copy, replace(key.column.via[1], child="dw.users2")))
    two = replace(grouped, grain=(key, replace(key, name="d1", column=guilds)))
    bug("bug.path", check_i6, _replace_node(plan, grouped, two))


def test_i8_a_snapshot_count_over_several_days_without_one_day_each_is_a_bug():
    _, plan = planned(
        measures=[Measure(table="dw.daily", aggregation="count", label="유저")], period=JULY
    )
    check_i8(plan)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [counted] = grouped.measures
    assert isinstance(counted, TimedAgg) and counted.pick is not None
    every_day = replace(grouped, measures=(replace(counted, pick=None),))
    bug("bug.snapshot_days", check_i8, _replace_node(plan, grouped, every_day))


def test_i9_a_text_date_of_unknown_form_is_no_period_s_and_no_bucket_s():
    monthly = table(
        "dw.monthly",
        [
            column("base_ym", "string", "time", partition_key=True),
            column("amt", "double", "measure"),
        ],
        temporal_partition_keys=["base_ym"],
        latest_partition={"base_ym": "202607"},
    )
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.monthly", aggregation="sum", column="amt", label="금액")],
        period=JULY,
    )
    with pytest.raises(Unsupported) as refused:
        compile_plan(snapshot([monthly]), asked, today_is=T)
    assert refused.value.code == "date.form_unknown"
    _, plan = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    check_i9(plan)


def test_i11_sql_and_its_checked_query_read_what_the_plan_reads():
    _, plan = planned(
        measures=[amount()],
        dimensions=[Dimension(table="dw.users", column="guild_id", label="길드")],
    )
    lowered = lower(plan)
    check_i11(SHOP, lowered, None, None)
    short = replace(lowered, reads=frozenset({"dw.orders"}))
    bug("bug.reads", check_i11, SHOP, short, None, None)
    unlike = lower(replace(plan, n=5))
    bug("bug.scope", check_i11, SHOP, lowered, lowered, unlike)


def test_i12_a_node_that_changes_what_is_counted_without_a_note_is_a_bug():
    _, plan = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    bug("bug.note", check_i12, plan, set())


def test_i13_a_partitioned_scan_neither_pinned_ranged_nor_said_to_be_read_whole_is_a_bug():
    _, plan = planned(measures=[amount()])
    check_i13(plan)
    pin = next(n for n in walk(plan) if isinstance(n, Filter) and n.scope == "partition")
    bug("bug.partition", check_i13, _replace_node(plan, pin, pin.input))


def test_i14_an_output_lowered_to_another_type_than_declared_is_a_bug():
    _, plan = planned(measures=[amount()])
    lowered = lower(plan)
    check_i14(project_of(plan), lowered)
    select = lowered.select.copy()
    select.expressions[0].set("this", exp.column("amt"))
    bug("bug.output_type", check_i14, project_of(plan), replace(lowered, select=select))


def _anywhere(plan, old, new):
    """`plan` with the node `old` replaced by `new`, wherever it is (a Combine's parts
    too)."""
    if plan is old:
        return new
    changed = {}
    inner = getattr(plan, "input", None)
    if isinstance(inner, Part):
        changed["input"] = _anywhere(inner, old, new)
    if isinstance(plan, Combine | Meet):
        changed["parts"] = tuple(_anywhere(p, old, new) for p in plan.parts)
    return replace(plan, **changed) if changed else plan


BY_MONTH = Dimension(table="dw.orders", column="ordered_on", label="월", time_grain="month")


def derived_plan(*derived, dimensions=(BY_MONTH,), measures=None, **fields):
    bound = resolve(
        SHOP,
        QuerySpec(
            answerable=True,
            measures=[*(measures or [amount()]), *derived],
            dimensions=list(dimensions),
            **fields,
        ),
        today=T,
    )
    return bound, plan_derived(bound)


def test_i3_the_parts_a_lookback_combines_are_alike_but_for_their_periods():
    _, plan = derived_plan(
        Measure(label="직전", derive=Derived(op="previous", of=0)),
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    check_i3(plan)
    [combine] = [n for n in walk(plan) if isinstance(n, Combine)]
    question, earlier = combine.parts
    rule = next(n for n in walk(earlier) if isinstance(n, Filter) and n.scope == "rule")
    loose = _anywhere(plan, rule, rule.input)
    assert "rules and conditions" in bug("bug.combine", check_i3, loose).text
    period = next(
        n
        for n in walk(earlier)
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod) and n.scope == "row"
    )
    overlapping = replace(period, predicate=replace(period.predicate, end=JULY.end))
    assert "overlap" in bug("bug.combine", check_i3, _anywhere(plan, period, overlapping)).text
    grouped = question.input
    other = replace(grouped, grain=grouped.grain[:0])
    assert "grain" in bug("bug.combine", check_i3, _anywhere(plan, grouped, other)).text


def test_i3_the_parts_a_drill_across_meets_are_alike_but_for_their_tables():
    logs = Measure(table="dw.logs", aggregation="count", label="로그")
    by_guild = Dimension(table="dw.guilds", column="guild_id", label="길드")
    _, plan = derived_plan(
        dimensions=[by_guild],
        measures=[amount(), logs],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    check_i3(plan)
    [meet] = [n for n in walk(plan) if isinstance(n, Meet)]
    period = next(
        n
        for n in walk(meet.parts[1])
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod)
    )
    shorter = replace(period, predicate=replace(period.predicate, end=date(2026, 7, 15)))
    assert "periods" in bug("bug.meet", check_i3, _anywhere(plan, period, shorter)).text
    condition = Condition(table="dw.users", column="guild_id", op="=", value="g1")
    _, plan = derived_plan(dimensions=[by_guild], measures=[amount(), logs], filters=[condition])
    asked = next(n for n in walk(plan) if isinstance(n, Filter) and "filters[0]" in n.source)
    assert "conditions" in bug("bug.meet", check_i3, _anywhere(plan, asked, asked.input)).text
    # A moved figure's part counts the question's period moved as it names (shift.period).
    moved = amount().model_copy(update={"period_shift": "previous", "label": "전월"})
    _, plan = derived_plan(
        dimensions=[by_guild],
        measures=[amount(), moved],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    check_i3(plan)
    [meet] = [n for n in walk(plan) if isinstance(n, Meet)]
    renamed = replace(meet, shifts=(None, "year_ago"))
    assert "moved" in bug("bug.meet", check_i3, _anywhere(plan, meet, renamed)).text


def test_i5_a_figure_that_does_not_add_up_is_not_shared_run_or_summed():
    share = Measure(label="비중", derive=Derived(op="share", of=0))
    _, plan = derived_plan(
        share, dimensions=[Dimension(table="dw.orders", column="status", label="s")]
    )
    check_i5(plan)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [summed] = grouped.measures
    averaged = replace(
        summed, measure=replace(summed.measure, additivity=Additivity("non_additive"))
    )
    lost = _anywhere(plan, grouped, replace(grouped, measures=(averaged,)))
    bug("bug.additive", check_i5, lost)
    # A count that does not add up along its day (a snapshot's) run along that day.
    running = Measure(label="누적", derive=Derived(op="running_total", of=0))
    counted = Measure(table="dw.orders", aggregation="count", label="건수")
    _, plan = derived_plan(
        running, measures=[counted], period=JULY.model_copy(update={"column": ORDERED_ON})
    )
    check_i5(plan)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [rows] = grouped.measures
    semi = replace(rows.measure, additivity=Additivity("semi_additive", "ordered_on"))
    along = _anywhere(plan, grouped, replace(grouped, measures=(replace(rows, measure=semi),)))
    bug("bug.additive", check_i5, along)


def _funnel_refusals() -> set[str]:
    """Every refusal of a funnel, made once."""

    def funnel(*steps, **fields):
        return QuerySpec(
            answerable=True,
            funnel=Funnel(
                table="dw.orders", subject="user_id", time="ordered_on", steps=list(steps)
            ),
            **fields,
        )

    plain = Step(label="a")
    return {
        _refusal(funnel(plain, plain, measures=[amount()])),
        _refusal(funnel(plain, Step(label="b", table="dw.logs"))),
        _refusal(
            funnel(
                plain,
                Step(
                    label="b",
                    filters=[Condition(table="dw.users", column="guild_id", op="=", value="g")],
                ),
            )
        ),
        _refusal(
            funnel(
                plain,
                plain,
                filters=[Condition(table="dw.users", column="guild_id", op="=", value="g")],
            )
        ),
    }


def _code_set_refusals() -> set[str]:
    """Every refusal of a condition on a code set (정의 표 cond.code_set), made once."""
    from test_plan_code_set import KNOWN, SET, USERS, _users

    def asked(op="not in", code_set=SET.id, knowledge=KNOWN):
        spec = _users(op)
        condition = spec.filters[0].model_copy(update={"op": op, "code_set": code_set})
        return _refusal(spec.model_copy(update={"filters": [condition]}), knowledge)

    undated = USERS.model_copy(
        update={
            "temporal_partition_keys": [],
            "latest_partition": {},
            "columns": [
                c.model_copy(update={"role": "code", "partition_key": False})
                if c.name == "base_dt"
                else c
                for c in USERS.columns
            ],
        }
    )
    no_day = KNOWN.model_copy(
        update={
            "tables": [
                undated if t.id == USERS.id else t.model_copy(update={"latest_partition": {}})
                for t in KNOWN.tables
            ]
        }
    )
    elsewhere = KNOWN.model_copy(update={"code_sets": [SET.model_copy(update={"columns": []})]})
    return {
        asked(code_set="meta.code_bas#nothing"),
        asked(op="="),
        asked(knowledge=elsewhere),
        _refusal(_users("in").model_copy(update={"period": None}), no_day),
    }


def _shape_refusals() -> set[str]:
    """Every refusal of the other figure shapes (first/last, bins), made once."""

    def spec(*measures, **fields):
        return QuerySpec(answerable=True, measures=list(measures), **fields)

    first = Measure(table="dw.orders", aggregation="first", column="status", label="처음")
    signup = DatePoint(table="dw.users", column="signup_on")

    def since(end: DatePoint, **fields) -> Measure:
        return Measure(
            **{
                "table": "dw.orders",
                "aggregation": "avg",
                "label": "사이",
                "between": Between(start=signup, end=end),
                **fields,
            }
        )

    ordered = DatePoint(table="dw.orders", column="ordered_on")
    kept = Condition(table="dw.logs", column="user_id", op="=", value="u")
    window = Window(
        column=ORDERED_ON, anchor=ColumnRef(table="dw.logs", column="event_dt"), end_days=7
    )
    return {
        _refusal(spec(since(ordered, column="amt"))),
        _refusal(spec(since(ordered, metric="dw.orders.ordered", table=None, aggregation=None))),
        _refusal(spec(since(ordered.model_copy(update={"filters": [kept]})))),
        _refusal(spec(since(DatePoint(table="dw.guilds", column="guild_id", pick="latest")))),
        _refusal(
            spec(
                Measure(
                    table="dw.users",
                    aggregation="avg",
                    label="사이",
                    between=Between(
                        start=signup,
                        end=signup.model_copy(update={"pick": "latest", "per": "dw.users"}),
                    ),
                )
            )
        ),
        _refusal(
            spec(
                amount(),
                windows=[
                    window.model_copy(
                        update={
                            "column": ColumnRef(table="dw.logs", column="event_dt"),
                            "anchor_pick": "latest",
                        }
                    )
                ],
            )
        ),
        # A window of no days, and one of each row against itself (windows.py, 5.1.1).
        _refusal(spec(amount(), windows=[window.model_copy(update={"end_days": 0})])),
        _refusal(spec(amount(), windows=[window.model_copy(update={"anchor": ORDERED_ON})])),
        _refusal(spec(amount(), amount().model_copy(update={"period_shift": "previous"}))),
        _refusal(
            spec(
                amount(),
                amount().model_copy(update={"period_shift": "year_ago"}),
                period=JULY.model_copy(update={"column": ORDERED_ON}),
                dimensions=[
                    Dimension(
                        table="dw.orders", column="ordered_on", label="월", time_grain="month"
                    )
                ],
            )
        ),
        _refusal(spec(first)),
        _refusal(
            spec(
                amount(),
                dimensions=[Dimension(table="dw.orders", column="status", label="x", bins=[1.0])],
            )
        ),
    }


def _over_refusals() -> set[str]:
    """Every refusal of a question over an inner one, made once."""
    inner = InnerQuery(
        measures=[amount()],
        dimensions=[Dimension(table="dw.orders", column="user_id", label="대상")],
    )
    outer = Measure(table="over", column="m0", aggregation="avg", label="평균")

    def spec(**fields):
        return QuerySpec(answerable=True, **{"over": inner, "measures": [outer], **fields})

    return {
        _refusal(spec(over=inner.model_copy(update={"measures": []}))),
        _refusal(spec(measures=[outer.model_copy(update={"aggregation": None})])),
        _refusal(
            spec(
                over=inner.model_copy(update={"period": JULY}),
                period=JULY.model_copy(update={"end": date(2026, 7, 15)}),
            )
        ),
        # A column the inner rows lack, refused before planning with the right form.
        _refusal(spec(measures=[outer.model_copy(update={"column": "m7"})])),
        _refusal(spec(dimensions=[Dimension(table="dw.orders", column="user_id", label="대상")])),
    }


def _elsewhere_refusals() -> set[str]:
    """Every refusal of rows elsewhere (rows_in), made once."""
    orders = "dw.orders"
    logs = RowsIn(table="dw.logs")
    later = RowsIn(
        table="dw.logs", date="event_dt", of=ColumnRef(table=orders, column="ordered_on")
    )

    def spec(*rows_in, **fields):
        return QuerySpec(answerable=True, measures=[amount()], rows_in=list(rows_in), **fields)

    return {
        _refusal(
            QuerySpec(
                answerable=True,
                measures=[amount()],
                dimensions=[
                    Dimension(table=orders, column="", label="x", time_grain="month", rows_in=logs)
                ],
            )
        ),
        _refusal(
            spec(
                logs.model_copy(
                    update={
                        "filters": [Condition(table=orders, column="status", op="=", value="OK")]
                    }
                )
            )
        ),
        _refusal(spec(RowsIn(table="dw.guilds"))),
        _refusal(spec(RowsIn(table="dw.logs", subject="dw.guilds"))),
        _refusal(spec(RowsIn(table="dw.logs", date="event_dt"))),
        _refusal(spec(later.model_copy(update={"start_days": 7, "end_days": 0}))),
        _refusal(spec(logs, logs.model_copy(update={"present": False}))),
        _refusal(spec(later, period=JULY.model_copy(update={"column": ORDERED_ON}))),
    }


def test_i10_rows_elsewhere_read_without_their_table_s_rules_are_a_bug():
    bound = resolve(
        SHOP,
        QuerySpec(answerable=True, measures=[amount()], rows_in=[RowsIn(table="dw.logs")]),
        today=T,
    )
    plan = plan_single(bound)
    check_i10(plan, bound)
    [semi] = [n for n in walk(plan) if isinstance(n, SemiJoin)]
    rule = next(n for n in walk(semi.other) if isinstance(n, Filter) and n.scope == "rule")
    loose = replace(semi, other=_anywhere(semi.other, rule, rule.input))
    holder = next(n for n in walk(plan) if isinstance(n, Filter) and n.predicate is semi)
    bug(
        "bug.semi_rules",
        check_i10,
        _anywhere(plan, holder, replace(holder, predicate=loose)),
        bound,
    )


def _derived_refusals() -> set[str]:
    """Every refusal of a figure made from aggregated ones, made once."""
    orders = "dw.orders"
    status = Dimension(table=orders, column="status", label="상태")
    month = BY_MONTH
    share = lambda **d: Measure(label="x", derive=Derived(op="share", of=0, **d))  # noqa: E731
    condition = Condition(table=orders, column="amt", op=">", value="1")

    def spec(*measures, dimensions=(status,), **fields):
        return QuerySpec(
            answerable=True,
            measures=[amount(), *measures],
            dimensions=list(dimensions),
            **fields,
        )

    daily = Measure(table="dw.daily", aggregation="count", label="유저")
    by_day = Dimension(table="dw.daily", column="base_dt", label="일", time_grain="day")
    return {
        _refusal(spec(Measure(label="x", derive=Derived(op="share", of=0), filters=[condition]))),
        _refusal(spec(share().model_copy(update={"derive": Derived(op="share", of=5)}))),
        _refusal(spec(Measure(label="x", derive=Derived(op="difference", of=0)))),
        _refusal(
            spec(Measure(label="x", derive=Derived(op="moving_average", of=0)), dimensions=[month])
        ),
        _refusal(spec(share(within=3), dimensions=[status, month])),
        _refusal(spec(share(within=0))),
        _refusal(spec(Measure(label="x", derive=Derived(op="previous", of=0)))),
        _refusal(spec(top_per_group=TopPerGroup(dimension=3, n=1))),
        _refusal(spec(compare=[MeasureCompare(measure=4, op=">", value=1)])),
        _refusal(spec(compare=[MeasureCompare(measure=0, op=">")])),
        _refusal(spec(dimensions=[status.model_copy(update={"fill": True})])),
        _refusal(
            QuerySpec(
                answerable=True,
                measures=[
                    Measure(table=orders, aggregation="avg", column="amt", label="평균"),
                    share(),
                ],
                dimensions=[status],
            )
        ),
        _refusal(
            QuerySpec(answerable=True, measures=[daily, share()], dimensions=[by_day], period=JULY)
        ),
    }


def _measured_lag(knowledge):
    """The orders' date measured on the same day as its partition: a period on it reads
    its own partitions (never measured: every partition, sized only when known)."""
    from knoria_core.knowledge.model import PartitionLag

    lag = PartitionLag(min_days=0, max_days=0, first="2026-07-16", last="2026-07-29", rows=9)
    return knowledge.model_copy(
        update={
            "tables": [
                t.model_copy(update={"partition_lag": {"ordered_on": lag}})
                if t.id == "dw.orders"
                else t
                for t in knowledge.tables
            ]
        }
    )


# Each refusal code's first spec below, with its knowledge and options: test_refusals
# reads a shared code's plan side from here, the same spec phase 1 is held to.
MADE_BY: dict[str, tuple] = {}


def _refusal(spec, knowledge=SHOP, **options):
    try:
        compile_plan(knowledge, spec, today_is=T, **options)
    except PlanRefusal as error:
        MADE_BY.setdefault(error.code, (knowledge, spec, options))
        return error.code
    raise AssertionError("compiled")


def _bugs() -> set[str]:
    """The plan bugs the tests above each make (bug.node: test_plan_nodes; bug.order:
    test_post_aggregation_order; bug.contradiction: test_snapshot_day)."""
    return {
        "bug.unconsumed",
        "bug.period_column",
        "bug.path",
        "bug.snapshot_days",
        "bug.reads",
        "bug.scope",
        "bug.note",
        "bug.partition",
        "bug.output_type",
        "bug.node",
        "bug.combine",
        "bug.additive",
        "bug.meet",
        "bug.semi_rules",
        "bug.order",
        "bug.contradiction",
    }


def plan_refusals() -> set[str]:
    """Every refusal code of the plan, each made by a spec (MADE_BY: the first of each)."""
    orders = "dw.orders"
    spec = lambda **f: QuerySpec(answerable=True, **f)  # noqa: E731
    condition = lambda op, value, col="amt": Condition(table=orders, column=col, op=op, value=value)  # noqa: E731
    return {
        _refusal(QuerySpec(answerable=False, reason="모름")),
        # A relative period whose days were not found yet (relative_days.resolved).
        _refusal(
            spec(
                measures=[amount()],
                period_relative=RelativePeriod(relative="last_week"),
            )
        ),
        # One column asked to be two values (contradiction.in_spec).
        _refusal(
            spec(
                measures=[amount()],
                filters=[
                    Condition(table="dw.orders", column="status", op="=", value="OK"),
                    Condition(table="dw.orders", column="status", op="=", value="CANCEL"),
                ],
            )
        ),
        # A partition key's days as a list: no period says it (key_days).
        _refusal(
            spec(
                measures=[Measure(table="dw.daily", aggregation="count", label="x")],
                filters=[
                    Condition(
                        table="dw.daily",
                        column="base_dt",
                        op="in",
                        value=["20260701", "20260703"],
                    )
                ],
            )
        ),
        _refusal(spec()),
        _refusal(spec(measures=[Measure(table="dw.nothing", aggregation="count", label="x")])),
        _refusal(
            spec(measures=[Measure(table=orders, aggregation="sum", column="nope", label="x")])
        ),
        _refusal(spec(measures=[Measure(metric="nope", label="x")])),
        _refusal(spec(measures=[Measure(label="x")])),
        _refusal(spec(measures=[Measure(table=orders, aggregation="sum", label="x")])),
        _refusal(
            spec(measures=[Measure(table=orders, aggregation="avg", column="status", label="x")])
        ),
        _refusal(
            spec(
                measures=[Measure(table=orders, aggregation="max", column="status", label="x")],
                dimensions=[Dimension(table=orders, column="user_id", label="u")],
                compare=[MeasureCompare(measure=0, op=">", value=1.0)],
            )
        ),
        _refusal(spec(measures=[amount(), amount().model_copy(update={"label": "또"})])),
        _refusal(spec(measures=[amount()], period=JULY)),
        _refusal(
            spec(
                measures=[amount()],
                dimensions=[Dimension(table=orders, column="amt", label="x", time_grain="month")],
            )
        ),
        _refusal(
            spec(measures=[Measure(table="dw.users", aggregation="count", label="x")], period=JULY),
            snapshot(
                [table("dw.users", [column("user_id", "string", "identifier")], role="dimension")]
            ),
        ),
        _refusal(
            spec(
                measures=[amount()],
                period=Period(start=date(2026, 8, 1), end=date(2026, 7, 1), column=ORDERED_ON),
            )
        ),
        _refusal(
            spec(measures=[Measure(metric="dw.orders.ordered", label="x")]),
            SHOP.model_copy(
                update={"metrics": [SHOP.metrics[0].model_copy(update={"status": "invalid"})]}
            ),
        ),
        # A metric counting only the rows its table's rule leaves out (test_rule_only).
        _refusal(
            spec(measures=[Measure(metric="dw.orders.ordered", label="x")]),
            SHOP.model_copy(
                update={
                    "metrics": [
                        SHOP.metrics[0].model_copy(
                            update={
                                "filters": [MetricFilter(column="status", op="=", value="CANCEL")]
                            }
                        )
                    ]
                }
            ),
        ),
        # A ratio whose denominator the knowledge does not hold (test_denominator_missing).
        _refusal(
            spec(measures=[Measure(metric="dw.orders.ordered", label="x")]),
            SHOP.model_copy(
                update={"metrics": [SHOP.metrics[0].model_copy(update={"divide_by": "dw.gone"})]}
            ),
        ),
        _refusal(
            spec(
                measures=[amount()],
                period=JULY.model_copy(update={"column": ColumnRef(table=orders, column="amt")}),
            )
        ),
        _refusal(
            spec(
                measures=[amount()],
                period=JULY.model_copy(
                    update={"column": ColumnRef(table="dw.users", column="signup_on")}
                ),
            )
        ),
        _refusal(
            spec(
                measures=[Measure(metric="dw.orders.ordered", label="x")],
                period=JULY.model_copy(
                    update={"column": ColumnRef(table=orders, column="shipped_on")}
                ),
            )
        ),
        _refusal(
            spec(
                measures=[amount()],
                period=JULY.model_copy(update={"column": ORDERED_ON, "quote": "2026년 7월"}),
            ),
            question="지난달",
        ),
        _refusal(
            spec(
                measures=[amount()],
                period=JULY.model_copy(update={"column": ORDERED_ON, "quote": "7월"}),
            ),
            question="7월",
        ),
        _refusal(
            PlanSpec(
                answerable=True,
                measures=[amount()],
                period=RelativePeriod(relative="last_n_days", column=ORDERED_ON),
            )
        ),
        _refusal(
            PlanSpec(
                answerable=True,
                measures=[amount()],
                period=RelativePeriod(relative="named", month=4, day=31, column=ORDERED_ON),
            )
        ),
        _refusal(
            spec(
                measures=[Measure(table="dw.logs", aggregation="count", label="x")],
                dimensions=[Dimension(table="dw.guilds", column="guild_id", label="x")],
            ).model_copy(),
            snapshot([SHOP.table("dw.logs"), SHOP.table("dw.guilds")]),
        ),
        _refusal(
            spec(
                measures=[amount()],
                dimensions=[Dimension(table="dw.guilds", column="guild_id", label="x")],
            ),
            _two_ways(0.9, 0.9),
        ),
        _refusal(spec(measures=[amount()], filters=[condition("in", [])])),
        _refusal(spec(measures=[amount()], filters=[condition(">", ["1", "2"])])),
        _refusal(spec(measures=[amount()], filters=[condition("like", "", "status")])),
        _refusal(spec(measures=[amount()], filters=[condition("between", ["1"])])),
        _refusal(spec(measures=[amount()], filters=[condition(">", "many")])),
        # A code another column names, compared with a value nothing checked
        # (test_code_values): the orders' user, whose users name each one.
        _refusal(
            spec(measures=[amount()], filters=[condition("=", "u1", "user_id")]),
            SHOP.model_copy(
                update={
                    "tables": [
                        t.model_copy(
                            update={
                                "columns": [*t.columns, column("user_nm", "string", "attribute")],
                                "names": {"user_id": "user_nm"},
                            }
                        )
                        if t.id == "dw.users"
                        else t
                        for t in SHOP.tables
                    ]
                }
            ),
        ),
        _refusal(
            spec(dimensions=[Dimension(table=orders, column="status", label="x")], top=Top(n=1))
        ),
        _refusal(spec(measures=[amount(gap=Gap(by="ordered_on", per="user_id"))])),
        _refusal(
            spec(
                measures=[amount()],
                during=During(
                    column=ORDERED_ON, table="dw.users", start="signup_on", end="signup_on"
                ),
            )
        ),
        _refusal(
            spec(
                measures=[
                    Measure(
                        metric="dw.orders.ordered",
                        label="x",
                        gap=Gap(by="ordered_on", per="user_id"),
                    )
                ]
            )
        ),
        _refusal(
            spec(
                measures=[
                    Measure(
                        table=orders,
                        aggregation="avg",
                        label="x",
                        gap=Gap(by="ordered_on", per="user_id"),
                        between=Between(
                            start=DatePoint(table=orders, column="ordered_on"),
                            end=DatePoint(table=orders, column="shipped_on"),
                        ),
                    )
                ]
            )
        ),
        *_derived_refusals(),
        *_elsewhere_refusals(),
        *_over_refusals(),
        *_funnel_refusals(),
        *_shape_refusals(),
        *_code_set_refusals(),
        _refusal(
            spec(
                measures=[amount(), Measure(table="dw.logs", aggregation="count", label="x")],
                dimensions=[Dimension(table=orders, column="status", label="상태")],
            )
        ),
        _refusal(
            spec(measures=[amount(), Measure(table="dw.logs", aggregation="count", label="x")]),
            SHOP.model_copy(
                update={
                    "tables": [
                        t.model_copy(update={"source_id": "other"}) if t.id == "dw.logs" else t
                        for t in SHOP.tables
                    ]
                }
            ),
        ),
        _refusal(
            spec(
                measures=[Measure(table="dw.monthly", aggregation="count", label="x")], period=JULY
            ),
            snapshot(
                [
                    table(
                        "dw.monthly",
                        [column("base_ym", "string", "time", partition_key=True)],
                        temporal_partition_keys=["base_ym"],
                        latest_partition={"base_ym": "202607"},
                    )
                ]
            ),
        ),
        # A join aligned by date whose days are not written alike (test_join_days.py).
        _refusal(DAYS_ASKED, DAYS_NOT_ALIKE),
        # A value held on day after day, its reading unsaid, said of another value, or of
        # values some of which are not sticky; entries where no entity is followed
        # (test_plan_entered.py).
        _refusal(sticky_spec(churned()), STICKY),
        _refusal(sticky_spec(churned("holders", value="RETURN")), STICKY),
        _refusal(sticky_spec(churned("entries", value=["CHURN", "ACTIVE"], op="in")), STICKY),
        _refusal(sticky_spec(churned("entries")), UNFOLLOWED),
        _refusal(metric_spec("dw.users.churned"), STICKY_METRICS),
        _refusal(metric_spec("dw.users.users", "holders"), STICKY_METRICS),
    }


def test_every_refusal_code_is_made_by_a_spec_and_every_plan_bug_by_a_test():
    made = plan_refusals()
    # The plan's block (query/refusals.PLAN); phase 1's and the shared: test_refusals.
    refusals = {c for c in refusal_table.PLAN if not c.startswith("bug.")}
    assert made == refusals, (refusals - made, made - refusals)
    assert _bugs() == {c for c in refusal_table.PLAN if c.startswith("bug.")} - {"bug.date_form"}
    # bug.date_form: lower's own guard, behind I9 (a text date of no form never reaches it).
    bound, _ = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    from knoria_core.query.plan.lower import as_day

    with pytest.raises(PlanBug) as guarded:
        as_day(replace(bound.measures[0].time, type="string", form=None), exp.column("x"))
    assert guarded.value.code == "bug.date_form"
