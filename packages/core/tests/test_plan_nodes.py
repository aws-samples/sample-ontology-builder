"""The invariants that are types: a constructor refuses the plan that breaks one
(query-compiler.md, I2, I4, I7, I8), and what a plan consumed is read from
its nodes' sources."""

import sys
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.query.plan.bound import (
    BoundFigure,
    BoundFormula,
    BoundNumber,
    BoundPredicate,
    JoinEvidence,
    OwnRule,
)
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import (
    NOT_SNAPSHOT,
    Aggregate,
    Combine,
    Compared,
    Derive,
    DerivedFigure,
    Each,
    Filter,
    GrainKey,
    InPeriod,
    JoinN1,
    Keep,
    Limit,
    Newest,
    Observed,
    Output,
    Project,
    Rank,
    Scan,
    Sort,
    SortKey,
    TimedAgg,
    TimeSpine,
    TotalOrder,
    Trim,
    Window,
    WindowFigure,
    Within,
    consumed,
)
from core.query.plan.resolve import resolve
from core.query.spec import Dimension, Measure, Period, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_resolve import DAILY, SHOP, T

JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))


def _bound(**spec):
    return resolve(SHOP, QuerySpec(answerable=True, **spec), today=T)


AMOUNT = Measure(table="dw.orders", aggregation="sum", column="amt", label="금액")
TIMED = _bound(measures=[Measure(metric="dw.orders.ordered", label="주문액")], period=JULY)
[ORDERED] = TIMED.measures
ORDERS = ORDERED.table
DAILY_TABLE = _bound(
    measures=[Measure(table="dw.daily", aggregation="count", label="유저")]
).tables[0]


def refuses(make, what: str):
    with pytest.raises(PlanBug) as refused:
        make()
    assert refused.value.code == "bug.node" and what in refused.value.text, refused.value


def test_i2_a_measure_that_takes_a_period_cannot_be_made_without_its_time_dimension():
    with pytest.raises(TypeError):
        TimedAgg(name="m0", measure=ORDERED)  # type: ignore[call-arg]
    refuses(lambda: TimedAgg(name="m0", measure=ORDERED, time_dim=None), "time dimension")
    shipped = replace(ORDERED.time, name="shipped_on")
    refuses(
        lambda: TimedAgg(
            name="m0",
            measure=ORDERED,
            time_dim=ORDERED.time,
            period=InPeriod(shipped, JULY.start, JULY.end),
        ),
        "own time dimension",
    )


def _shown():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT)
    grouped = Aggregate(
        input=scan,
        grain=(),
        measures=(TimedAgg(name="m0", measure=ORDERED, time_dim=ORDERED.time),),
    )
    return Project(
        input=grouped,
        outputs=(Output(name="m0", label="주문액", sql_type="DOUBLE", value="m0"),),
    )


def test_i4_a_limit_cannot_be_made_over_anything_but_a_sort_of_a_total_order():
    shown = _shown()
    refuses(lambda: Limit(input=shown, n=5), "sorted plan")
    refuses(lambda: TotalOrder((SortKey("m0"),), ("d0",)), "not total")
    refuses(lambda: Sort(input=shown, keys=(SortKey("m0"),)), "TotalOrder")
    ordered = Sort(input=shown, keys=TotalOrder((SortKey("m0", desc=True),), ()))
    assert Limit(input=ordered, n=5).input is ordered


def _spine(shown, **extra):
    return TimeSpine(
        input=shown,
        axis="d0",
        grain="month",
        start=JULY.start,
        end=JULY.end,
        groups=(),
        figures=(),
        **extra,
    )


def test_i7_a_time_ordered_window_cannot_be_made_over_anything_but_a_calendar():
    shown = _shown()
    previous = (WindowFigure(name="m1", op="previous", of="m0"),)
    refuses(lambda: Window(input=shown.input, figures=previous), "SpineAligned")
    refuses(lambda: Window(input=shown, figures=previous), "SpineAligned")
    refuses(lambda: _spine(shown.input), "aligns a part")
    spine = _spine(shown)
    assert Window(input=spine, figures=previous).input is spine
    later = Window(input=Trim(input=_back(shown), start=JULY.start), figures=previous)
    assert isinstance(later.input, Trim)
    refuses(lambda: Trim(input=shown, start=JULY.start), "a trim cuts a calendar")
    refuses(lambda: Observed(input=shown), "cut from a calendar")
    moving = WindowFigure(name="m1", op="moving_average", of="m0")
    refuses(lambda: Window(input=spine, figures=(moving,)), "number of periods")
    rows_alone = WindowFigure(name="m1", op="previous", of="m0", observed=True)
    refuses(lambda: Window(input=spine, figures=(rows_alone,)), "only a total so far")


def test_a_calendar_s_row_is_computed_on_by_its_own_figures_alone():
    """A share or a place among them makes them the answer's: over the question's buckets only,
    and read along no time (derive.chain)."""
    ratio = DerivedFigure(name="m1", op="ratio", of="m0", other="m0")
    share = DerivedFigure(name="m2", op="share", of="m0")
    place = DerivedFigure(name="m2", op="rank", of="m0", lowest=False)
    previous = (WindowFigure(name="m3", op="previous", of="m1"),)
    back = _back(_shown())
    trimmed = Trim(input=back, start=JULY.start)
    assert Window(input=Derive(input=back, figures=(ratio,)), figures=previous)
    for of_the_rows in (share, place):
        beside = (ratio, of_the_rows)
        refuses(lambda made=beside: Derive(input=back, figures=made), "Trim first")
        answers = Derive(input=trimmed, figures=beside)
        refuses(lambda on=answers: Window(input=on, figures=previous), "SpineAligned")


def test_a_figure_names_those_it_is_made_of_each_once():
    share = DerivedFigure(name="m3", op="share", of="m0")
    ratio = DerivedFigure(name="m3", op="ratio", of="m2", other="m0")
    net = BoundFormula("-", BoundFigure(1), BoundFigure(0))
    rate = BoundFormula("/", net, BoundFormula("*", BoundFigure(1), BoundNumber(Decimal(100))))
    formula = DerivedFigure(name="m3", op="formula", of="m1", formula=rate)
    assert (share.reads, ratio.reads, formula.reads) == (("m0",), ("m2", "m0"), ("m1", "m0"))


def _back(shown):
    """A calendar over the question's part and the buckets read back before it."""
    return TimeSpine(
        input=Combine(parts=(shown, shown)),
        axis="d0",
        grain="month",
        start=date(2026, 6, 1),
        end=JULY.end,
        groups=(),
        figures=(),
        question_start=JULY.start,
    )


def test_the_answer_s_figures_read_the_question_s_buckets_only_once_trimmed():
    """§2.3's order by construction: a share, a rank or a comparison over a calendar that
    reads buckets back is refused until the calendar is trimmed to the question's."""
    shown = _shown()
    back = _back(shown)
    share = (DerivedFigure(name="m1", op="share", of="m0"),)
    refuses(lambda: Derive(input=back, figures=share), "Trim first")
    refuses(
        lambda: Rank(input=Window(input=back, figures=()), by="m0", per="d1", n=1, grain=()),
        "Trim first",
    )
    refuses(lambda: Keep(input=back, compared=()), "Trim first")
    refuses(lambda: Trim(input=back, start=date(2026, 6, 1)), "question's buckets start")
    trimmed = Trim(input=back, start=JULY.start)
    assert Derive(input=trimmed, figures=share).input is trimmed
    refuses(lambda: _spine(shown, question_start=JULY.start), "before the question's")
    refuses(lambda: _spine(Combine(parts=(shown, shown))), "read back before")
    refuses(lambda: Combine(parts=(shown,)), "two or more parts")
    other = replace(shown, outputs=(replace(shown.outputs[0], sql_type="BIGINT"),))
    refuses(lambda: Combine(parts=(shown, other)), "same outputs")
    refuses(lambda: DerivedFigure(name="m1", op="ratio", of="m0"), "the others two")
    refuses(lambda: Compared(measure="m0", op=">", other=None, value=None), "or with a number")
    refuses(
        lambda: Project(input=shown.input, outputs=shown.outputs, carried=("lb0",)),
        "carry nothing",
    )


def test_i8_a_scan_cannot_be_made_without_the_days_it_reads():
    with pytest.raises(TypeError):
        Scan(table=ORDERS)  # type: ignore[call-arg]
    refuses(lambda: Scan(table=ORDERS, days="newest"), "DaySelection")
    refuses(lambda: Scan(table=DAILY_TABLE, days=NOT_SNAPSHOT), "snapshot names its days")
    refuses(lambda: Scan(table=ORDERS, days=Newest()), "NOT_SNAPSHOT")
    for days in (Newest(), Within(JULY.start, JULY.end), Each()):
        assert Scan(table=DAILY_TABLE, days=days).days == days
    assert DAILY.role == "snapshot"


def test_a_filter_and_a_join_cannot_be_made_of_the_wrong_kind():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT)
    [rule, *_] = TIMED.rules_of("dw.orders")
    assert isinstance(rule, OwnRule)
    refuses(lambda: Filter(input=scan, predicate=rule, scope="row"), "rules and only rules")
    condition = BoundPredicate(rule.column, "=", ("OK",))
    refuses(lambda: Filter(input=scan, predicate=condition, scope="rule"), "rules and only rules")
    refuses(lambda: Filter(input=scan, predicate=condition, scope="partition"), "partition filter")
    refuses(lambda: Filter(input=scan, predicate=condition, scope="row", hidden=True), "hidden")
    through = (
        _bound(
            measures=[AMOUNT],
            dimensions=[Dimension(table="dw.users", column="signup_on", label="가입")],
        )
        .dimensions[0]
        .column.via
    )
    repeated = replace(through[0], evidence=JoinEvidence("N:1", 1.0, False, True))
    refuses(lambda: JoinN1(input=scan, via=(repeated,)), "one row per key")
    assert JoinN1(input=scan, via=through).via == through


def test_what_a_plan_consumed_is_every_source_its_nodes_and_parts_carry():
    scan = Scan(table=ORDERS, days=NOT_SNAPSHOT, source=frozenset({"period"}))
    key = GrainKey(
        name="d0",
        label="월",
        column=ORDERED.time,
        grain="month",
        dimension=0,
        source=frozenset({"dimensions[0]"}),
    )
    measure = TimedAgg(
        name="m0", measure=ORDERED, time_dim=ORDERED.time, source=frozenset({"measures[0]"})
    )
    grouped = Aggregate(input=scan, grain=(key,), measures=(measure,))
    shown = Project(
        input=grouped,
        outputs=(Output(name="d0", label="월", sql_type="DATE", value="d0"),),
    )
    top = Limit(
        input=Sort(input=shown, keys=TotalOrder((SortKey("d0"),), ("d0",))),
        n=3,
        source=frozenset({"top"}),
    )
    assert consumed(top) == {"period", "dimensions[0]", "measures[0]", "top"}


def _named(make, node: str, what: str):
    """A refusal that says which node broke its invariant, and how."""
    with pytest.raises(PlanBug) as refused:
        make()
    said = refused.value.text
    assert refused.value.code == "bug.node" and said.startswith(f"{node}: ") and what in said, said


def test_a_figure_over_buckets_read_back_is_refused_naming_the_node_that_reads_them():
    shown = _shown()
    back = _back(shown)
    share = (DerivedFigure(name="m1", op="share", of="m0"),)
    _named(lambda: Derive(input=back, figures=share), "Derive", "Trim first")
    _named(
        lambda: Rank(input=Window(input=back, figures=()), by="m0", per="d1", n=1, grain=()),
        "Rank",
        "Trim first",
    )
    _named(lambda: Keep(input=back, compared=()), "Keep", "Trim first")


def test_a_moving_average_of_one_period_is_a_window_of_its_own_bucket():
    spine = _spine(_shown())
    one = WindowFigure(name="m1", op="moving_average", of="m0", periods=1)
    assert Window(input=spine, figures=(one,)).figures == (one,)
    none = WindowFigure(name="m1", op="moving_average", of="m0", periods=0)
    _named(lambda: Window(input=spine, figures=(none,)), "Window", "number of periods")


def _drawn(kind: str, seed: int, typed: bool = True):
    """The first node of `kind` in a plan the oracle's generator draws, from `seed` on: the
    first draw that plans one (the generator's worlds change, a seed's draw with them)."""
    from oracle.generator import RandomChooser, example, typed_example

    from core.query.plan import PlanRefusal, compile_plan
    from core.query.plan.nodes import walk

    for at in range(seed, seed + 200):
        ex = (typed_example if typed else example)(RandomChooser(at))
        try:
            plan = compile_plan(ex.world.snapshot, ex.spec, today_is=date(2026, 9, 27)).plan
        except PlanRefusal:
            continue
        found = next((n for n in walk(plan) if type(n).__name__ == kind), None)
        if found is not None:
            return found
    raise AssertionError(f"no draw from seed {seed} plans a {kind}")


def test_a_window_holds_some_days_and_its_anchor_is_not_the_row_s_own_date():
    window = _drawn("InWindow", 20)
    same = window.start_days
    _named(lambda: replace(window, end_days=same), "InWindow", "some days")
    own = replace(window.anchor, column=window.column, picked=None)
    _named(lambda: replace(window, anchor=own), "InWindow", "own date")


def test_rows_elsewhere_are_tied_by_columns_on_each_side_and_broken_down_both_ways():
    semi = _drawn("SemiJoin", 0)
    _named(lambda: replace(semi, mine=(), theirs=()), "SemiJoin", "as many columns")
    _named(lambda: replace(semi, use="breakdown", present=False), "SemiJoin", "those without")


def test_a_date_picked_elsewhere_is_tied_by_columns_and_read_off_that_table():
    pick = _drawn("Pick", 19)
    _named(lambda: replace(pick, mine=(), theirs=()), "Pick", "as many columns")
    elsewhere = (
        replace(pick.column, table=pick.subject) if pick.subject.id != pick.table.id else None
    )
    if elsewhere is not None:
        _named(lambda: replace(pick, column=elsewhere), "Pick", "its own table")


def test_a_funnel_s_steps_read_its_tables_and_steps_before_them():
    funnel = _drawn("Funnel", 1)
    step = funnel.steps[0]
    beyond = replace(step, rows=len(funnel.tables))
    _named(lambda: replace(funnel, steps=(beyond, *funnel.steps[1:])), "Funnel", "")
    last = len(funnel.steps) - 1
    again = replace(funnel.steps[last], again=(last,))
    _named(lambda: replace(funnel, steps=(*funnel.steps[:last], again)), "Funnel", "")


def _drawn_by(kind: str, strategy: str, keep=lambda n: True):
    """The first node of `kind` (one `keep` takes) in a plan the generator's `strategy`
    draws."""
    from oracle import generator
    from oracle.generator import RandomChooser

    from core.query.plan import PlanRefusal, compile_plan
    from core.query.plan.nodes import walk

    draw = getattr(generator, strategy)
    for at in range(400):
        ex = draw(RandomChooser(at))
        try:
            plan = compile_plan(ex.world.snapshot, ex.spec, today_is=date(2026, 9, 27)).plan
        except PlanRefusal:
            continue
        found = next((n for n in walk(plan) if type(n).__name__ == kind and keep(n)), None)
        if found is not None:
            return found
    raise AssertionError(f"no {strategy} draw plans a {kind}")


def test_a_population_s_figure_is_of_its_rows_not_of_each_row_s_days():
    having = _drawn_by("SemiJoin", "population_example", lambda n: n.having is not None)
    spanned = _drawn_by("SemiJoin", "ranged_example", lambda n: n.span is not None)
    _named(lambda: replace(having, span=spanned.span), "SemiJoin", "not of each row's days")


def test_the_things_a_breakdown_is_by_are_its_keys_grouped_without_a_figure():
    """Definition table roster.every: the groups an aggregation makes (or parts met) and
    the rows registering what they are by, by the same keys."""
    roster = _drawn_by("Roster", "rostered_example", lambda n: isinstance(n.input, Project))
    _named(lambda: replace(roster, every=roster.input), "Roster", "no figure")
    _named(lambda: replace(roster, on=()), "Roster", "the breakdown's keys")
    _named(lambda: replace(roster, on=(*roster.on, "d9")), "Roster", "the breakdown's keys")
    _named(lambda: replace(roster, input=roster), "Roster", "an aggregation's")
    shown = replace(roster.every, input=roster)
    _named(lambda: replace(roster, every=shown), "Roster", "grouped by the breakdown's keys")
    dated = replace(roster.figures[0], dated=("d0",))
    _named(lambda: replace(roster, figures=(dated,)), "Roster", "no time bucket")
    counted = replace(roster.figures[0], adds=True)
    _named(lambda: replace(roster, figures=(counted,), blank=True), "Roster", "never 0 there")


def test_a_row_inside_periods_is_tied_by_as_many_columns_on_each_side():
    periods = _drawn_by("JoinPeriods", "during_example")
    _named(lambda: replace(periods, mine=(), theirs=()), "JoinPeriods", "as many columns")


def test_the_extra_row_can_be_put_first_after_a_plain_limit_without_offset():
    order = TotalOrder((SortKey("m0", desc=True),), ())
    limited = Limit(input=Sort(input=_shown(), keys=order), n=5)
    assert Sort(input=limited, keys=order, beyond_first=True).input is limited


@pytest.mark.parametrize(
    ("offset", "inner_values", "outer_values"),
    [
        (1, (), ()),
        (0, ("1", "2"), ()),
        (0, (), ("1", "2")),
    ],
)
def test_putting_the_extra_row_first_refuses_offsets_and_custom_value_orders(
    offset, inner_values, outer_values
):
    """A spill row can only be identified past a plain, unoffset limit."""
    inner = TotalOrder((SortKey("m0", among=inner_values),), ())
    outer = TotalOrder((SortKey("m0", among=outer_values),), ())
    limited = Limit(input=Sort(input=_shown(), keys=inner), n=5, offset=offset)
    refuses(
        lambda: Sort(input=limited, keys=outer, beyond_first=True),
        "plain limit only",
    )


@pytest.fixture
def membership_node_pair():
    """Real bound nodes; each test damages only the constructor contract it names."""
    from test_plan_membership import TODAY, asked, world

    from core.query.plan import compile_plan
    from core.query.plan.nodes import MembershipRows, MembershipTotals, walk

    plan = compile_plan(world(), asked(), today_is=TODAY).plan
    assert plan is not None
    [rows] = [node for node in walk(plan) if isinstance(node, MembershipRows)]
    [totals] = [node for node in walk(plan) if isinstance(node, MembershipTotals)]
    return rows, totals


def _rejects_invalid_node(make):
    """A compiler invariant is an alarm, not an uncaught Python exception."""
    with pytest.raises(PlanBug) as caught:
        make()
    assert caught.value.code == "bug.node"


@pytest.mark.parametrize(
    ("field", "value"),
    [("version", 2), ("time_basis", "event_time"), ("null_policy", "drop")],
)
def test_membership_rows_refuse_each_unsupported_policy_independently(
    membership_node_pair, field, value
):
    rows, _ = membership_node_pair
    changed = replace(rows.binding, **{field: value})
    _rejects_invalid_node(lambda: replace(rows, binding=changed))


@pytest.mark.parametrize("identity", ["fact", "entity", "category"])
def test_membership_rows_require_each_canonical_identity_to_be_non_null(
    membership_node_pair, identity
):
    rows, _ = membership_node_pair
    nullable = replace(getattr(rows.binding, identity), nullable=True)
    changed = replace(rows.binding, **{identity: nullable})
    _rejects_invalid_node(lambda: replace(rows, binding=changed))


@pytest.mark.parametrize("edge", ["entity_join", "category_join"])
@pytest.mark.parametrize("endpoint", ["child", "parent"])
def test_membership_rows_require_each_relationship_endpoint_independently(
    membership_node_pair, edge, endpoint
):
    rows, _ = membership_node_pair
    binding = rows.binding
    changed_endpoint = binding.fact.table.id if endpoint == "child" else binding.bridge
    changed_join = replace(getattr(binding, edge), **{endpoint: changed_endpoint})
    changed = replace(binding, **{edge: changed_join})
    _rejects_invalid_node(lambda: replace(rows, binding=changed))


@pytest.mark.parametrize("change", ["missing", "duplicate"])
def test_membership_rows_require_all_lookup_scopes_exactly_once(membership_node_pair, change):
    rows, _ = membership_node_pair
    lookups = rows.lookups[1:] if change == "missing" else (*rows.lookups, rows.lookups[0])
    _rejects_invalid_node(lambda: replace(rows, lookups=lookups))


def test_membership_totals_cannot_be_attached_to_an_ordinary_aggregation(membership_node_pair):
    rows, totals = membership_node_pair
    without_membership = replace(totals.input.input, input=rows.input)
    ordinary = replace(totals.input, input=without_membership)
    _rejects_invalid_node(lambda: replace(totals, input=ordinary))


@pytest.mark.parametrize("field", ["category", "measure"])
def test_membership_totals_require_each_declared_output_to_exist(membership_node_pair, field):
    _, totals = membership_node_pair
    _rejects_invalid_node(lambda: replace(totals, **{field: "missing_output"}))


def test_drill_across_refuses_a_grain_key_missing_from_both_parts():
    from core.query.plan.nodes import Meet

    shown = _shown()
    assert Meet(parts=(shown, shown), on=(), axis=None, figures=()).on == ()
    _rejects_invalid_node(lambda: Meet(parts=(shown, shown), on=("d0",), axis=None, figures=()))


def test_calendar_lookup_without_a_calendar_raises_a_structured_plan_bug():
    from core.query.plan.nodes import spine_of

    spine = _spine(_shown())
    assert spine_of(Window(input=spine, figures=())) is spine
    leaf = Scan(table=ORDERS, days=NOT_SNAPSHOT)
    _rejects_invalid_node(lambda: spine_of(leaf))
