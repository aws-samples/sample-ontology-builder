"""check: the invariants that cross nodes (query-compiler.md), each shown to catch
the plan that breaks it; and every refusal code, made once."""

import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlglot import exp

from core.knowledge.model import Filter as MetricFilter
from core.knowledge.model import RowIdentity
from core.query import refusals as refusal_table
from core.query.firewall import Refused, guard_sql, source_columns
from core.query.join_contract import JoinVerification
from core.query.plan import compile_plan
from core.query.plan.bound import Additivity
from core.query.plan.check import (
    changes_meaning,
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
    check_i16,
    check_i17,
    check_plan,
    project_of,
)
from core.query.plan.derived import plan_derived
from core.query.plan.errors import PlanBug, PlanRefusal, ResolveError, Unsupported
from core.query.plan.lower import lower
from core.query.plan.nodes import (
    Aggregate,
    Combine,
    Coverage,
    Derive,
    Empty,
    Filter,
    GrainKey,
    InPeriod,
    Keep,
    Limit,
    Meet,
    Part,
    Scan,
    SemiJoin,
    Sort,
    TimedAgg,
    TimeSpine,
    walk,
)
from core.query.plan.resolve import resolve
from core.query.plan.single import plan_single
from core.query.spec import (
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
from core.sqltree import DIALECT

sys.path.insert(0, str(Path(__file__).parent))
from test_date_parts import parts_refused
from test_dead_join_paths import unmet_refused
from test_family_partitions import combined_refused
from test_join_days import BY_COUNTRY as DAYS_ASKED
from test_join_days import MISMATCHED as DAYS_NOT_ALIKE
from test_json_fields import list_rows_refused
from test_plan_chain import chains_refused
from test_plan_conditions import conditions_refused
from test_plan_decimals import decimals_refused
from test_plan_elapsed import elapsed_refused
from test_plan_entered import KNOWN as STICKY
from test_plan_entered import USERS, _with_metrics, churned, entries_beside, metric_spec
from test_plan_entered import spec as sticky_spec
from test_plan_expression import expression_refused
from test_plan_formula import formula_refused
from test_plan_join_snapshot_day import DAY_BY_DAY as JOINED_STATE_ASKED
from test_plan_join_snapshot_day import UNALIGNED as JOINED_NOT_BY_DAY
from test_plan_median import median_refused
from test_plan_near import near_refused
from test_plan_one_row import one_rows_refused
from test_plan_over_inner import inner_refused
from test_plan_overall import overall_refused
from test_plan_population import KNOWN as POPULATION
from test_plan_population import QUESTION as POPULATION_ASKED
from test_plan_population import REFUSED as POPULATION_REFUSED
from test_plan_ranks import ranks_refused
from test_plan_resolve import SHOP, T, _two_ways
from test_plan_roster import roster_refused
from test_plan_top_share import KNOWN as TOP_SHARE
from test_plan_top_share import QUESTION as TOP_SHARE_ASKED
from test_plan_top_share import REFUSED as TOP_SHARE_REFUSED
from test_query_semantics import column, snapshot, table
from test_times_in_conditions import times_refused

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


def bug(code, check, *args, said=None):
    """The PlanBug `check` raises of `args`: its code, and its values when `said`."""
    with pytest.raises(PlanBug) as found:
        check(*args)
    assert found.value.code == code, found.value
    if said is not None:
        assert found.value.params == said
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
        top=Top(n=2, lowest=True),
    )
    check_i1(plan, bound)
    assert isinstance(plan, Sort) and isinstance(plan.input, Limit)
    forgot = replace(plan, input=replace(plan.input, source=frozenset()))
    bug("bug.unconsumed", check_i1, forgot, bound, said={"fields": "top.lowest, top.n"})


def test_i1_a_breakdown_read_is_no_reading_of_every_one_it_asks_for():
    """Its days grouped, the days of no row are left out still (Dimension.fill)."""
    day = Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
    bound, plan = planned(measures=[amount()], dimensions=[day])
    check_i1(plan, bound)
    asked = replace(bound, set_fields=bound.set_fields | {"dimensions[0].fill"})
    bug("bug.unconsumed", check_i1, plan, asked, said={"fields": "dimensions[0].fill"})


def test_i1_what_the_reason_claims_is_no_field_a_plan_consumes():
    """A spec's `said` (what its reason claims, quoted: query/said.py) is held to the SQL
    and the rows after the plan, like the reason itself (ANSWER_FIELDS): no node reads it."""
    from core.query.said import Said

    claimed = [Said(kind="not_filtered", value="KR", quote="KR로 거르지 않았습니다")]
    bound, plan = planned(measures=[amount()], reason="KR로 거르지 않았습니다.", said=claimed)
    check_i1(plan, bound)


def test_i1_why_a_spec_refused_is_no_field_a_plan_consumes():
    """`refused_for` (why a spec refused: answer._what_it_asks reads it before any plan)
    left set on a spec that answers is no field a node reads (ANSWER_FIELDS)."""
    bound, plan = planned(measures=[amount()], refused_for="shape")
    check_i1(plan, bound)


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
    bug("bug.period_column", check_i2, moved, bound, said={"column": "shipped_on"})
    dropped = _replace_node(plan, period, period.input)
    bug("bug.period_column", check_i2, dropped, bound, said={"column": "ordered_on"})


def test_i6_a_table_reached_two_ways_in_one_plan_is_a_bug():
    knowledge = _two_ways(0.99, 0.6)
    bound = resolve(
        knowledge.model_copy(
            update={
                "joins": [
                    j
                    for j in knowledge.joins
                    if not (j.child_table == "dw.orders" and j.parent_table == "dw.users2")
                ]
            }
        ),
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
    bug(
        "bug.path",
        check_i6,
        _replace_node(plan, grouped, two),
        said={
            "table": "dw.guilds",
            "chains": "dw.orders->dw.users → dw.users->dw.guilds"
            " | dw.orders->dw.users2 → dw.users->dw.guilds",
        },
    )


def test_i6_the_date_the_period_is_on_is_read_by_the_way_the_rest_is():
    """The parent's date a period is named on (period.parent) is a reading of that parent too."""
    signed_up = ColumnRef(table="dw.users", column="signup_on")
    _, plan = planned(
        measures=[amount()],
        dimensions=[Dimension(table="dw.users", column="guild_id", label="길드")],
        period=JULY.model_copy(update={"column": signed_up}),
    )
    check_i6(plan)
    held = next(
        n
        for n in walk(plan)
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod) and n.scope == "row"
    )
    on = held.predicate.column
    other = replace(on, via=(replace(on.via[0], id="another way"),))
    moved = replace(held, predicate=replace(held.predicate, column=other))
    bug(
        "bug.path",
        check_i6,
        _replace_node(plan, held, moved),
        said={"table": "dw.users", "chains": "another way | dw.orders->dw.users"},
    )


def test_i8_a_snapshot_count_over_several_days_without_one_day_each_is_a_bug():
    _, plan = planned(
        measures=[Measure(table="dw.daily", aggregation="count", label="유저")], period=JULY
    )
    check_i8(plan)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [counted] = grouped.measures
    assert isinstance(counted, TimedAgg) and counted.pick is not None
    every_day = replace(grouped, measures=(replace(counted, pick=None),))
    bug(
        "bug.snapshot_days",
        check_i8,
        _replace_node(plan, grouped, every_day),
        said={"measure": "유저"},
    )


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
    read = ["dw.guilds", "dw.orders", "dw.users"]
    said = {"plan": ["dw.orders"], "sql": read}
    bug("bug.reads", check_i11, SHOP, short, None, None, said=said)
    # A column the firewall does not let the plan read: its refusal, said.
    unknown = lowered.tree.copy()
    unknown.expressions[0].set("this", exp.column("secret", table="t0"))
    with pytest.raises(Refused) as firewall:
        guard_sql(unknown.sql(dialect=DIALECT), source_columns(SHOP))
    said = {"plan": read, "sql": str(firewall.value)}
    bug("bug.reads", check_i11, SHOP, replace(lowered, tree=unknown), None, None, said=said)
    unlike = lower(replace(plan, n=5))
    bug(
        "bug.scope",
        check_i11,
        SHOP,
        lowered,
        lowered,
        unlike,
        said={"detail": "checked_sql is not the plan without its hidden rules"},
    )


def test_i12_a_node_that_changes_what_is_counted_without_a_note_is_a_bug():
    _, plan = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    bug("bug.note", check_i12, plan, set(), said={"node": "Filter"})


def test_i13_a_partitioned_scan_neither_pinned_ranged_nor_said_to_be_read_whole_is_a_bug():
    _, plan = planned(measures=[amount()])
    check_i13(plan)
    pin = next(n for n in walk(plan) if isinstance(n, Filter) and n.scope == "partition")
    bug(
        "bug.partition", check_i13, _replace_node(plan, pin, pin.input), said={"table": "dw.orders"}
    )


def test_i14_an_output_lowered_to_another_type_than_declared_is_a_bug():
    _, plan = planned(measures=[amount()])
    lowered = lower(plan)
    check_i14(project_of(plan), lowered)
    select = lowered.select.copy()
    select.expressions[0].set("this", exp.column("amt"))
    bug(
        "bug.output_type",
        check_i14,
        project_of(plan),
        replace(lowered, select=select),
        said={"output": "m0", "declared": "DOUBLE", "lowered": "amt"},
    )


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
    bug("bug.combine", check_i3, loose, said={"detail": "rules and conditions"})
    period = next(
        n
        for n in walk(earlier)
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod) and n.scope == "row"
    )
    overlapping = replace(period, predicate=replace(period.predicate, end=JULY.end))
    overlap = {"detail": "periods, which overlap"}
    bug("bug.combine", check_i3, _anywhere(plan, period, overlapping), said=overlap)
    grouped = question.input
    other = replace(grouped, grain=grouped.grain[:0])
    bug("bug.combine", check_i3, _anywhere(plan, grouped, other), said={"detail": "grain"})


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
    bug("bug.meet", check_i3, _anywhere(plan, period, shorter), said={"detail": "periods"})
    condition = Condition(table="dw.users", column="guild_id", op="=", value="g1")
    _, plan = derived_plan(dimensions=[by_guild], measures=[amount(), logs], filters=[condition])
    asked = next(n for n in walk(plan) if isinstance(n, Filter) and "filters[0]" in n.source)
    unasked = _anywhere(plan, asked, asked.input)
    bug("bug.meet", check_i3, unasked, said={"detail": "question's conditions"})
    # A default filter's shares (Meet.shares, one condition read on each part's table)
    # are one condition to I3; two conditions that are no shares of one are still two.
    [meet] = [n for n in walk(plan) if isinstance(n, Meet)]
    own = next(n for n in walk(meet.parts[1]) if isinstance(n, Filter) and n.source == asked.source)
    split = _anywhere(plan, own, replace(own, source=("filters[1]",)))
    bug("bug.meet", check_i3, split, said={"detail": "question's conditions"})
    [apart] = [n for n in walk(split) if isinstance(n, Meet)]
    check_i3(_anywhere(split, apart, replace(apart, shares=(("filters[0]", "filters[1]"),))))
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
    bug("bug.meet", check_i3, _anywhere(plan, meet, renamed), said={"detail": "periods, moved"})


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


def test_i5_a_figure_left_unknown_by_a_missing_value_is_not_added_over_groups():
    """A total over the groups would leave out the group whose figure is unknown
    (measure.when_missing); beside one figure of the same group, the sum is empty with it."""
    by_status = Dimension(table="dw.orders", column="status", label="s")
    share = Measure(label="비중", derive=Derived(op="share", of=0))
    running = Measure(label="누적", derive=Derived(op="running_total", of=0))
    both = Measure(label="합", derive=Derived(op="sum", of=0, other=1))
    counted = Measure(table="dw.orders", aggregation="count", label="건수")
    by_day = {"period": JULY.model_copy(update={"column": ORDERED_ON})}
    for asked, others, fields, refused in (
        (share, [], {"dimensions": [by_status]}, True),
        (running, [], by_day, True),
        (both, [counted], {"dimensions": [by_status]}, False),
    ):
        _, plan = derived_plan(asked, measures=[amount(), *others], **fields)
        check_i5(plan)
        grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
        first, *rest = grouped.measures
        unknown = replace(first, measure=replace(first.measure, whole=True))
        changed = _anywhere(plan, grouped, replace(grouped, measures=(unknown, *rest)))
        if refused:
            bug("bug.additive", check_i5, changed)
        else:
            check_i5(changed)


def _lookback(**fields):
    """A month's figure beside the month before (a Combine), and its parts."""
    bound, plan = derived_plan(
        Measure(label="직전", derive=Derived(op="previous", of=0)),
        period=JULY.model_copy(update={"column": ORDERED_ON}),
        **fields,
    )
    check_plan(plan, bound)
    [combine] = [n for n in walk(plan) if isinstance(n, Combine)]
    return bound, plan, combine.parts[1]


def _rows_filter(part, scope="row"):
    return next(
        n
        for n in walk(part)
        if isinstance(n, Filter) and isinstance(n.predicate, InPeriod) and n.scope == scope
    )


def test_i3_a_lookback_s_part_of_other_measures_or_tables_is_a_bug():
    _, plan, earlier = _lookback()
    grouped = earlier.input
    [figure] = grouped.measures
    # Its figure read on another time: the measure alike, its time dimension not.
    shipped = replace(figure, time_dim=replace(figure.time_dim, name="shipped_on"))
    timed = _anywhere(plan, grouped, replace(grouped, measures=(shipped,)))
    bug("bug.combine", check_i3, timed, said={"detail": "measures"})
    scan = next(n for n in walk(earlier) if isinstance(n, Scan))
    _, logs = planned(measures=[Measure(table="dw.logs", aggregation="count", label="로그")])
    elsewhere = replace(scan, table=next(n for n in walk(logs) if isinstance(n, Scan)).table)
    bug("bug.combine", check_i3, _anywhere(plan, scan, elsewhere), said={"detail": "tables"})


def test_i3_a_lookback_s_part_of_no_period_or_one_ending_on_the_question_s_first_day_is_a_bug():
    _, plan, earlier = _lookback()
    period = _rows_filter(earlier)
    unbounded = _anywhere(plan, period, period.input)
    bug("bug.combine", check_i3, unbounded, said={"detail": "periods"})
    # June to 1 July: the question's first day counted in both.
    touching = replace(period, predicate=replace(period.predicate, end=JULY.start))
    overlap = {"detail": "periods, which overlap"}
    bug("bug.combine", check_i3, _anywhere(plan, period, touching), said=overlap)
    june = (period.predicate.start, period.predicate.end)
    assert june == (date(2026, 6, 1), date(2026, 6, 30))


def test_i3_a_lookback_s_part_kept_by_another_value_or_other_rows_elsewhere_is_a_bug():
    ok = Condition(table="dw.orders", column="status", op="=", value="OK")
    _, plan, earlier = _lookback(filters=[ok])
    asked = next(n for n in walk(earlier) if isinstance(n, Filter) and "filters[0]" in n.source)
    other = replace(asked, predicate=replace(asked.predicate, values=("CANCEL",)))
    said = {"detail": "rules and conditions"}
    bug("bug.combine", check_i3, _anywhere(plan, asked, other), said=said)
    _, plan, earlier = _lookback(rows_in=[RowsIn(table="dw.logs")])
    [semi] = [n for n in walk(earlier) if isinstance(n, SemiJoin)]
    rule = next(n for n in walk(semi.other) if isinstance(n, Filter) and n.scope == "rule")
    loose = replace(semi, other=_anywhere(semi.other, rule, rule.input))
    holder = next(n for n in walk(earlier) if isinstance(n, Filter) and n.predicate is semi)
    unruled = _anywhere(plan, holder, replace(holder, predicate=loose))
    bug("bug.combine", check_i3, unruled, said=said)


def test_i3_is_checked_unless_the_plan_was_rewritten():
    bound, plan, earlier = _lookback()
    rule = next(n for n in walk(earlier) if isinstance(n, Filter) and n.scope == "rule")
    loose = _anywhere(plan, rule, rule.input)
    bug("bug.combine", check_plan, loose, bound, said={"detail": "rules and conditions"})
    check_plan(loose, bound, rewritten=True)


def test_i3_the_parts_a_drill_across_meets_hold_one_grain():
    logs = Measure(table="dw.logs", aggregation="count", label="로그")
    by_guild = Dimension(table="dw.guilds", column="guild_id", label="길드")
    _, plan = derived_plan(dimensions=[by_guild], measures=[amount(), logs])
    [meet] = [n for n in walk(plan) if isinstance(n, Meet)]
    # Unmoved, a part's move may go unnamed.
    check_i3(_anywhere(plan, meet, replace(meet, shifts=())))
    grouped = meet.parts[1].input
    [key] = grouped.grain
    renamed = replace(grouped, grain=(replace(key, name="d9"),))
    bug("bug.meet", check_i3, _anywhere(plan, grouped, renamed), said={"detail": "grain"})


def test_i8_a_snapshot_count_after_another_figure_is_read_too():
    _, plan = planned(
        measures=[
            Measure(table="dw.daily", aggregation="count_distinct", column="user_id", label="유저"),
            Measure(table="dw.daily", aggregation="count", label="행"),
        ],
        period=JULY,
    )
    check_i8(plan)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    first, counted = grouped.measures
    every_day = replace(grouped, measures=(first, replace(counted, pick=None)))
    said = {"measure": "행"}
    bug("bug.snapshot_days", check_i8, _replace_node(plan, grouped, every_day), said=said)


def _text_date(column):
    return replace(column, type="string", form=None)


def test_i9_a_text_date_of_unknown_form_names_its_column_and_its_use():
    def refused(plan):
        with pytest.raises(Unsupported) as found:
            check_i9(plan)
        assert found.value.code == "date.form_unknown"
        return found.value.params

    by_day = Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
    _, plan = planned(
        measures=[amount()],
        dimensions=[by_day],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    period = _rows_filter(plan)
    text = replace(period.predicate, column=_text_date(period.predicate.column))
    asked = _replace_node(plan, period, replace(period, predicate=text))
    assert refused(asked) == {"column": period.predicate.column.label, "use": "기간"}
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [key] = grouped.grain
    bucketed = replace(grouped, grain=(replace(key, column=_text_date(key.column)),))
    said = {"column": key.column.label, "use": "시간 단위"}
    assert refused(_replace_node(plan, grouped, bucketed)) == said
    [figure] = grouped.measures
    own = replace(figure, period=text, time_dim=text.column)
    figured = _replace_node(plan, grouped, replace(grouped, measures=(own,)))
    figured = _replace_node(figured, period, period.input)
    assert refused(figured) == {"column": period.predicate.column.label, "use": "기간"}
    _, plan = planned(
        measures=[Measure(table="dw.daily", aggregation="count", label="유저")], period=JULY
    )
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    [counted] = grouped.measures
    day = _text_date(counted.pick.day)
    picked = replace(counted, pick=replace(counted.pick, day=day))
    said = {"column": day.label, "use": "기준일"}
    assert refused(_replace_node(plan, grouped, replace(grouped, measures=(picked,)))) == said


def test_i12_the_nodes_that_change_what_is_counted_are_the_ones_owed_a_note():
    _, plan = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    filters = {n.scope: n for n in walk(plan) if isinstance(n, Filter)}
    assert changes_meaning(filters["rule"]) and changes_meaning(filters["partition"])
    assert changes_meaning(filters["row"])  # the period
    not_ok = Condition(table="dw.orders", column="status", op="!=", value="OK")
    _, asked_plan = planned(measures=[amount()], filters=[not_ok])
    asked = next(n for n in walk(asked_plan) if isinstance(n, Filter) and "filters[0]" in n.source)
    nullable = replace(asked.predicate.column, nullable=True)
    asked = replace(asked, predicate=replace(asked.predicate, column=nullable))
    for op, kept in [
        ("!=", True),
        ("not in", True),
        ("not like", True),
        ("=", False),
        ("in", False),
    ]:
        changed = replace(asked, predicate=replace(asked.predicate, op=op))
        assert changes_meaning(changed) is kept, op
    plain = replace(asked.predicate, column=replace(asked.predicate.column, nullable=False))
    assert not changes_meaning(replace(asked, predicate=plain))
    [figure] = next(n for n in walk(plan) if isinstance(n, Aggregate)).measures
    bare = replace(figure, empty=Empty(), period=None, pick=None)
    assert not changes_meaning(bare)
    assert changes_meaning(replace(bare, empty=Empty(past_data=T)))
    assert changes_meaning(replace(bare, empty=Empty(before_data=T)))
    assert changes_meaning(replace(bare, period=filters["row"].predicate))
    bound = resolve(
        SHOP,
        QuerySpec(answerable=True, measures=[amount()], rows_in=[RowsIn(table="dw.logs")]),
        today=T,
    )
    [semi] = [n for n in walk(plan_single(bound)) if isinstance(n, SemiJoin)]
    assert changes_meaning(replace(filters["row"], predicate=semi))
    assert changes_meaning(replace(bare, presence=(semi,)))


def test_i12_a_calendar_is_owed_a_note_when_it_reads_back_or_its_data_does_not_cover_it():
    _, plan = derived_plan(
        Measure(label="누적", derive=Derived(op="running_total", of=0)),
        dimensions=[
            Dimension(table="dw.orders", column="ordered_on", label="일", time_grain="day")
        ],
        period=JULY.model_copy(update={"column": ORDERED_ON}),
    )
    [spine] = [n for n in walk(plan) if isinstance(n, TimeSpine)]
    [figure] = spine.figures

    def covered(coverage, **fields):
        return changes_meaning(
            replace(spine, figures=(replace(figure, coverage=coverage),), **fields)
        )

    assert not covered(Coverage())
    assert covered(Coverage(until=T)) and covered(Coverage(since=T))
    day = next(n for n in walk(plan) if isinstance(n, GrainKey)).column
    assert covered(Coverage(taken=day))
    back = {"start": date(2026, 6, 1), "end": date(2026, 7, 31), "question_start": JULY.start}
    assert covered(Coverage(), **back)


def test_i16_a_figure_derived_after_compare_or_on_no_aggregate_is_out_of_order():
    share = Measure(label="비중", derive=Derived(op="share", of=0))
    _, plan = derived_plan(
        share,
        dimensions=[Dimension(table="dw.orders", column="status", label="s")],
        compare=[MeasureCompare(measure=0, op=">", value=1)],
    )
    check_i16(plan)
    [keep] = [n for n in walk(plan) if isinstance(n, Keep)]
    [derive] = [n for n in walk(plan) if isinstance(n, Derive)]
    assert keep.input is derive or derive in walk(keep.input)
    swapped = replace(derive, input=replace(keep, input=derive.input))
    said = {"above": "Derive", "below": "Keep"}
    bug("bug.order", check_i16, _anywhere(plan, keep, swapped), said=said)
    grouped = next(n for n in walk(plan) if isinstance(n, Aggregate))
    rows = _anywhere(plan, keep, replace(keep, input=grouped.input))
    below = type(grouped.input).__name__
    # The first node after the aggregate, down from the top, finds none under it.
    bug("bug.order", check_i16, rows, said={"above": "Limit", "below": below})


def test_i14_an_output_carried_past_the_declared_is_a_bug_and_a_cast_needs_no_alias():
    _, plan = planned(measures=[amount()])
    lowered = lower(plan)
    shown = project_of(plan)
    select = lowered.select.copy()
    select.expressions[0].replace(select.expressions[0].this)
    check_i14(shown, replace(lowered, select=select))
    extra = lowered.select.copy()
    extra.set("expressions", [*extra.expressions, exp.alias_(exp.column("amt"), "sd9")])
    said = {"output": "sd9", "declared": "carried", "lowered": "-"}
    bug("bug.output_type", check_i14, shown, replace(lowered, select=extra), said=said)
    long = lowered.select.copy()
    long.expressions[0].set("this", exp.column("a" * 80))
    found = bug("bug.output_type", check_i14, shown, replace(lowered, select=long))
    assert found.params["lowered"] == "a" * 60


def test_i17_a_select_requiring_one_column_to_be_two_values_is_a_bug():
    check_i17("SELECT a FROM t WHERE x = 1")
    bug(
        "bug.contradiction",
        check_i17,
        "SELECT a FROM t WHERE x = 1 AND x = 2",
        said={"column": "x"},
    )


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
    # The logs hold their user's guild where the orders hold the user.
    by_guild = [
        j.model_copy(update={"pairs": [("user_id", "guild_id")]})
        if j.child_table == "dw.logs"
        else j
        for j in SHOP.joins
    ]
    return {
        _refusal(funnel(plain, plain, measures=[amount()])),
        _refusal(funnel(plain, Step(label="b", table="dw.logs"))),
        _refusal(
            funnel(plain, Step(label="b", table="dw.logs", time="event_dt")),
            SHOP.model_copy(update={"joins": by_guild}),
        ),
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
    """Every refusal of a condition on a code set (definition table cond.code_set), made once."""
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
        # A window of no days, and one of each row against itself (windows.py).
        _refusal(spec(amount(), windows=[window.model_copy(update={"end_days": 0})])),
        _refusal(spec(amount(), windows=[window.model_copy(update={"anchor": ORDERED_ON})])),
        _refusal(spec(amount(), amount().model_copy(update={"period_shift": "previous"}))),
        _refusal(spec(amount(), amount().model_copy(update={"opening": True}))),
        *(
            _refusal(
                spec(
                    amount(),
                    amount().model_copy(update=other),
                    period=JULY.model_copy(update={"column": ORDERED_ON}),
                    dimensions=[
                        Dimension(
                            table="dw.orders", column="ordered_on", label="월", time_grain="month"
                        )
                    ],
                )
            )
            for other in ({"period_shift": "year_ago"}, {"opening": True})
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
        # The inner rows listed with no figure over them.
        _refusal(spec(measures=[], dimensions=[Dimension(table="over", column="d0", label="u")])),
        # An outer figure moved in time: the inner result has no period to move.
        _refusal(
            spec(period=JULY, measures=[outer.model_copy(update={"period_shift": "previous"})])
        ),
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
        said={"table": "dw.logs", "rules": 1},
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
        # A rank or an order by a measure the spec does not have (definition table order.asked).
        _refusal(spec(top=Top(n=3, measure=4))),
        _refusal(spec(sort={"dimension": 4})),
        _refusal(spec(compare=[MeasureCompare(measure=4, op=">", value=1)])),
        _refusal(spec(compare=[MeasureCompare(measure=0, op=">")])),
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
    from core.knowledge.model import PartitionLag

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
    test_post_aggregation_order; bug.contradiction: test_snapshot_day; bug.no_target:
    test_plan_compile)."""
    return {
        "bug.unconsumed",
        "bug.spine_own_time",  # test_plan_derived (a calendar crossed with its own column)
        "bug.base_table",  # test_plan_routed (the table a SQL runs in, none of the knowledge)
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
        "bug.no_target",
        "bug.beside",  # test_plan_overall (a figure over every row beside the groups)
        "bug.roster",  # test_plan_roster (every one of the things of a breakdown)
    }


def plan_refusals() -> set[str]:
    """Every refusal code of the plan, each made by a spec (MADE_BY: the first of each)."""
    from test_plan_membership import asked as membership_spec
    from test_plan_membership import membership
    from test_plan_membership import world as membership_world

    orders = "dw.orders"
    spec = lambda **f: QuerySpec(answerable=True, **f)  # noqa: E731
    condition = lambda op, value, col="amt": Condition(table=orders, column=col, op=op, value=value)  # noqa: E731
    loaded_by_day = SHOP.model_copy(
        update={
            "tables": [
                t
                if t.id != "dw.users"
                else t.model_copy(
                    update={
                        "role": "event",
                        "columns": [*t.columns, column("loaded", "date", "time")],
                        "temporal_partition_keys": ["loaded"],
                        "latest_partition": {"loaded": "2026-07-31"},
                    }
                )
                for t in SHOP.tables
            ]
        }
    )
    moved_join = SHOP.model_copy(deep=True)
    moved_join.joins[0].verification = JoinVerification(
        signature="outdated-comparison",
        measured_at=datetime.now(UTC),
    )
    # The view of a person who may not see what says who some of the rows are of.
    withheld = SHOP.model_copy(deep=True)
    withheld.table(orders).row_identities = [RowIdentity(column="user_id", marker="0", instead="")]
    return {
        _refusal(
            spec(
                measures=[
                    Measure(
                        table=orders, column="user_id", aggregation="count_distinct", label="구매자"
                    )
                ]
            ),
            withheld,
        ),
        # The newest day has a row of every user: a last value over them all is one user's.
        _refusal(
            spec(
                measures=[
                    Measure(
                        table="dw.daily",
                        aggregation="last",
                        column="user_id",
                        by="base_dt",
                        label="마지막",
                    )
                ]
            )
        ),
        _refusal(
            membership_spec(member=membership(time_basis="event_time")),
            membership_world(),
        ),
        _refusal(membership_spec(offset=1), membership_world()),
        _refusal(
            membership_spec(member=membership(entity=ColumnRef(table="unavailable", column="id"))),
            membership_world(),
        ),
        _refusal(
            spec(
                measures=[amount()],
                dimensions=[
                    Dimension(table="dw.users", column="guild_id", label="Guild", via=["missing"])
                ],
            )
        ),
        _refusal(
            spec(
                measures=[amount()],
                dimensions=[
                    Dimension(table="dw.users", column="guild_id", label="Guild"),
                ],
            ),
            moved_join,
        ),
        _refusal(QuerySpec(answerable=False, reason="모름")),
        # A time bucket beside its own column's raw value, read along (§2.3, oracle 5319).
        _refusal(
            spec(
                measures=[amount(), Measure(label="직전", derive=Derived(op="previous", of=0))],
                dimensions=[
                    Dimension(table="dw.orders", column="ordered_on", label="날"),
                    Dimension(
                        table="dw.orders", column="ordered_on", label="월", time_grain="month"
                    ),
                ],
            )
        ),
        # Parts beside a figure: a split question read as answerable.
        _refusal(spec(measures=[amount()], parts=["매출은?", "건수는?"])),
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
                measures=[Measure(table="dw.users", aggregation="count", label="x")],
                period=JULY.model_copy(update={"column": ORDERED_ON}),
            )
        ),
        # Users kept by day and met by no day of the orders': their newest day's alone.
        _refusal(
            spec(
                measures=[amount()],
                period=JULY.model_copy(
                    update={"column": ColumnRef(table="dw.users", column="signup_on")}
                ),
            ),
            loaded_by_day,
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
            PlanSpec(
                answerable=True,
                measures=[amount()],
                period=RelativePeriod(
                    relative="named_range", month=4, day=31, to_month=5, to_day=2, column=ORDERED_ON
                ),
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
        # A figure of the periods themselves, beside the rows inside them: not planned
        # (definition table during counts the rows, broken down by a period's columns).
        _refusal(
            spec(
                measures=[amount(), Measure(table="dw.users", aggregation="count", label="y")],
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
        # A daily snapshot's state over a period through a join not aligned by day
        # (test_plan_join_snapshot_day.py).
        _refusal(JOINED_STATE_ASKED, JOINED_NOT_BY_DAY),
        # A value held on day after day, its reading unsaid, said of another value, or of
        # values some of which are not sticky; entries where no entity is followed
        # (test_plan_entered.py).
        _refusal(sticky_spec(churned()), STICKY),
        _refusal(sticky_spec(churned("holders", value="RETURN")), STICKY),
        _refusal(sticky_spec(churned("entries", value=["CHURN", "ACTIVE"], op="in")), STICKY),
        _refusal(sticky_spec(churned("entries")), UNFOLLOWED),
        _refusal(sticky_spec(entries_beside("any_of")), STICKY),
        _refusal(metric_spec("dw.users.churned"), STICKY_METRICS),
        _refusal(metric_spec("dw.users.users", "holders"), STICKY_METRICS),
        # A population picked first, and a period said from a stated day
        # (test_plan_population.py).
        *(_refusal(s, POPULATION, question=POPULATION_ASKED) for s in POPULATION_REFUSED),
        # The top percents of an inner query's rows (test_plan_top_share.py).
        *(_refusal(s, TOP_SHARE, question=TOP_SHARE_ASKED) for s in TOP_SHARE_REFUSED),
        # A family read combined (test_family_partitions.py).
        *(_refusal(s, k) for s, k in combined_refused()),
        # The only chain through a join measured to meet no row counted
        # (test_dead_join_paths.py).
        *(_refusal(s, k) for s, k in unmet_refused()),
        # Rows near another table's (test_plan_near.py).
        *(_refusal(s, k) for s, k in near_refused()),
        # A number computed on each row (test_plan_expression.py).
        *(_refusal(s, k) for s, k in expression_refused()),
        # The time from one moment of the row to another (test_plan_elapsed.py).
        *(_refusal(s, k) for s, k in elapsed_refused()),
        # A JSON list's values counted as rows (test_json_fields.py).
        *(_refusal(s, k) for s, k in list_rows_refused()),
        # An inner query of its own, and a figure over every row (test_plan_over_inner.py,
        # test_plan_overall.py).
        *(_refusal(s, k) for s, k in inner_refused()),
        *(_refusal(s, k) for s, k in overall_refused()),
        # Conditions as a tree, and labels (test_plan_conditions.py).
        *(_refusal(s, k) for s, k in conditions_refused()),
        # Each group's place among the groups by a figure (test_plan_ranks.py).
        *(_refusal(s, k) for s, k in ranks_refused()),
        # A figure computed from others by a formula (test_plan_formula.py), and one made of
        # figures made of others (test_plan_chain.py).
        *(_refusal(s, k) for s, k in formula_refused()),
        *(_refusal(s, k) for s, k in chains_refused()),
        *(_refusal(s, k) for s, k in one_rows_refused()),
        # A figure shown in so many decimal places (test_plan_decimals.py).
        *(_refusal(s, k) for s, k in decimals_refused()),
        # A median no exact number holds (test_plan_median.py).
        *(_refusal(s, k) for s, k in median_refused()),
        # Every one of the things of a breakdown (test_plan_roster.py).
        *(_refusal(s, k) for s, k in roster_refused()),
        # A part of a date (test_date_parts.py).
        *(_refusal(s, k) for s, k in parts_refused()),
        # A time of day beside its day (test_times_in_conditions.py).
        *(_refusal(s, k) for s, k in times_refused()),
    }


def test_every_refusal_code_is_made_by_a_spec_and_every_plan_bug_by_a_test():
    made = plan_refusals()
    # The plan's block (query/refusals.PLAN); phase 1's and the shared: test_refusals.
    refusals = {c for c in refusal_table.PLAN if not c.startswith("bug.")}
    assert made == refusals, (refusals - made, made - refusals)
    assert _bugs() == {c for c in refusal_table.PLAN if c.startswith("bug.")} - {"bug.date_form"}
    # bug.date_form: lower's own guard, behind I9 (a text date of no form never reaches it).
    bound, _ = planned(measures=[amount()], period=JULY.model_copy(update={"column": ORDERED_ON}))
    from core.query.plan.lower_values import as_day

    with pytest.raises(PlanBug) as guarded:
        as_day(replace(bound.measures[0].time, type="string", form=None), exp.column("x"))
    assert guarded.value.code == "bug.date_form"


def test_i5_binary_sum_checks_each_operand_independently():
    from core.query.plan.nodes import DerivedFigure

    def added(first, second):
        _, original = planned(measures=[first, second])
        part = project_of(original)
        left, right = [output.name for output in part.outputs if output.role == "measure"]
        return Derive(
            input=part,
            figures=(DerivedFigure(name="added", op="sum", of=left, other=right),),
        )

    total = amount()
    count = Measure(table="dw.orders", aggregation="count", label="orders")
    average = Measure(table="dw.orders", column="amt", aggregation="avg", label="average amount")
    check_i5(added(total, count))
    for first, second in ((average, count), (total, average)):
        with pytest.raises(PlanBug) as error:
            check_i5(added(first, second))
        assert error.value.code == "bug.additive"
        assert error.value.params["measure"] == average.label
        operation = error.value.params["what"]
        assert isinstance(operation, str) and operation.strip()


def test_i5_snapshot_share_must_keep_its_day_in_the_denominator():
    from core.query.plan.nodes import DerivedFigure

    count = Measure(table="dw.daily", aggregation="count", label="daily members")
    _, original = planned(
        measures=[count],
        dimensions=[
            Dimension(table="dw.daily", column="base_dt", label="day", time_grain="day"),
            Dimension(table="dw.daily", column="user_id", label="member"),
        ],
        period=JULY,
    )
    part = project_of(original)
    assert isinstance(part.input, Aggregate)
    [figure] = part.input.measures
    assert figure.measure.additivity.kind == "semi_additive"
    [day] = [
        key.name
        for key in part.input.grain
        if key.grain == "day"
        and key.column.name == figure.measure.additivity.along
        and not key.column.via
    ]
    [value] = [output.name for output in part.outputs if output.role == "measure"]
    share = DerivedFigure(name="share", op="share", of=value, within=(day,))
    check_i5(Derive(input=part, figures=(share,)))
    with pytest.raises(PlanBug) as error:
        check_i5(Derive(input=part, figures=(replace(share, within=()),)))
    assert error.value.code == "bug.additive"
    assert error.value.params["measure"] == figure.measure.label
    operation = error.value.params["what"]
    assert isinstance(operation, str) and operation.strip()
