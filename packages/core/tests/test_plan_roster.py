"""Every one of the things a breakdown is by, those no row is counted for too (definition
table roster.every, query-compiler.md), run on rows: which table registers them, what of
the question keeps one of them, what a figure is where no row is counted, and what is left
to another path."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanCompiled, PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import BoundTree
from core.query.plan.check import check_i10, check_plan
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.nodes import Filter, Meet, Roster, own_scans, walk
from core.query.plan.resolve import resolve
from core.query.plan.roster import one_roster
from core.query.spec import (
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
    RowsIn,
    Top,
    TopPerGroup,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import compare
from oracle.interpreter import Undefined, interpret
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
SHOPS = table(
    "x.shops",
    [
        column("shop_id", "string", "identifier"),
        column("shop_name", "string", "attribute"),
        column("region", "string", "code"),
        column("opened", "date", "time"),
        column("is_test", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["shop_id"],
    key_verified=True,
    names={"shop_id": "shop_name"},
)
REPAIRS = table(
    "x.repairs",
    [
        column("repair_id", "string", "identifier"),
        column("shop_id", "string", "identifier"),
        column("done_on", "date", "time"),
        column("kind", "string", "code"),
        column("fee", "double", "measure"),
        column("hours", "double", "measure"),
    ],
    key_columns=["repair_id"],
    key_verified=True,
)
VISITS = table(
    "x.visits",
    [
        column("visit_id", "string", "identifier"),
        column("shop_id", "string", "identifier"),
        column("seen_on", "date", "time"),
        column("bought", "string", "code"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
KNOWN = snapshot(
    [SHOPS, REPAIRS, VISITS],
    [
        join("x.repairs", "x.shops", ("shop_id", "shop_id")),
        join("x.visits", "x.shops", ("shop_id", "shop_id")),
    ],
)
MARCH = Period(start=date(2026, 3, 1), end=date(2026, 3, 31))
ROWS = {
    "x.shops": [
        ("s1", "Alder", "north", date(2020, 1, 1), "N"),
        ("s2", "Birch", "north", date(2021, 1, 1), "N"),
        ("s3", "Cedar", "south", date(2022, 1, 1), "N"),
        ("s4", "Dogwood", "east", date(2023, 1, 1), "N"),
        ("s9", "Test bench", "west", date(2020, 1, 1), "Y"),  # its rule leaves it out
    ],
    "x.repairs": [
        ("r1", "s1", date(2026, 3, 2), "tyre", 10.0, 1.0),
        ("r2", "s1", date(2026, 3, 5), "chain", 30.0, 3.0),
        ("r3", "s2", date(2026, 3, 9), "tyre", 5.0, None),
        ("r4", "s3", date(2026, 2, 1), "tyre", 99.0, 9.0),  # another month
        ("r5", "s7", date(2026, 3, 9), "tyre", 7.0, 2.0),  # a shop not registered
        ("r6", None, date(2026, 3, 9), "tyre", 2.0, 4.0),  # of no shop
    ],
    "x.visits": [
        ("v1", "s1", date(2026, 3, 1), "Y"),
        ("v2", "s3", date(2026, 3, 1), "N"),
        ("v3", "s3", date(2026, 3, 2), "Y"),
    ],
}
COUNT = Measure(table="x.repairs", aggregation="count", label="repairs")
FEES = Measure(table="x.repairs", aggregation="sum", column="fee", label="fees")
HOURS = Measure(table="x.repairs", aggregation="avg", column="hours", label="hours")
SEEN = Measure(table="x.visits", aggregation="count", label="visits")


def shop(column_="shop_id", table_="x.repairs", fill=True, **fields) -> Dimension:
    return Dimension(table=table_, column=column_, label="shop", fill=fill, **fields)


NAMED = shop("shop_name", "x.shops")
REGION = Dimension(table="x.shops", column="region", label="region")


def spec(measures, dimensions, period=MARCH, **fields) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=measures, dimensions=dimensions, period=period, **fields
    )


def compiled(asked: QuerySpec, knowledge=KNOWN) -> PlanCompiled:
    return compile_plan(knowledge, asked, today_is=T)


def answer(asked: QuerySpec, rows=ROWS, knowledge=KNOWN) -> list[tuple]:
    """The answer's rows, each what the reference interpreter reads of the same rows (it
    shows no name beside a key, whose rows the asserts read)."""
    c = compiled(asked, knowledge)
    ran, _ = answer_rows(c, [list(r) for r in _ran(loaded(knowledge, rows), c.sql)])
    found = [tuple(_plain(v) for v in r) for r in ran]
    if not c.name_columns:
        assert compare(interpret(knowledge, asked, rows), found) is None, found
    return sorted(found, key=repr)


def refused(asked: QuerySpec, knowledge=KNOWN) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as error:
        compiled(asked, knowledge)
    return error.value


def where(table_: str, column_: str, value, op="=") -> Condition:
    return Condition(table=table_, column=column_, op=op, value=value)


def test_every_registered_one_is_a_row_and_only_what_adds_up_is_zero():
    asked = spec([COUNT, FEES, HOURS], [NAMED])
    assert answer(asked) == [
        ("Alder", 2, 40.0, 2.0),
        ("Birch", 1, 5.0, None),
        # No repair in March: none is counted, none is summed, and no average is of none.
        ("Cedar", 0, 0.0, None),
        ("Dogwood", 0, 0.0, None),
        # The rows of no registered shop stay in their own group, as without the roster.
        (None, 2, 9.0, 3.0),
    ]
    unasked = spec([COUNT, FEES, HOURS], [shop("shop_name", "x.shops", fill=False)])
    assert [r[0] for r in answer(unasked)] == ["Alder", "Birch", None]
    [said] = [n for n in compiled(asked).notes if n.code == "roster.every"]
    assert said.params == {"table": "shops", "breakdown": "shop"}
    assert "roster.every" not in {n.code for n in compiled(unasked).notes}


def test_a_key_of_the_counted_rows_names_the_table_that_registers_it():
    rows = answer(spec([COUNT], [shop()]))
    # The key alone, or with the name shown beside it: the shops' rows, s7 kept as counted.
    assert [(r[0], r[-1]) for r in rows] == [
        ("s1", 2),
        ("s2", 1),
        ("s3", 0),
        ("s4", 0),
        ("s7", 1),
        (None, 1),
    ]
    both = answer(spec([COUNT], [shop(), NAMED.model_copy(update={"fill": False})]))
    assert ("s4", "Dogwood", 0) in both and ("s7", None, 1) in both and len(both) == 6


def test_a_column_the_registered_ones_share_is_a_row_of_each_of_its_values():
    asked = spec([COUNT], [REGION.model_copy(update={"fill": True})])
    assert answer(asked) == [("east", 0), ("north", 3), ("south", 0), (None, 2)]


def test_a_condition_on_the_registered_ones_keeps_them_and_one_on_the_rows_does_not():
    north = where("x.shops", "region", "north")
    assert answer(spec([COUNT], [NAMED], filters=[north])) == [("Alder", 2), ("Birch", 1)]
    # Of the counted rows: which repairs are counted, not which shops there are.
    tyres = where("x.repairs", "kind", "chain")
    assert answer(spec([COUNT], [NAMED], filters=[tyres])) == [
        ("Alder", 1),
        ("Birch", 0),
        ("Cedar", 0),
        ("Dogwood", 0),
    ]
    # The key the counted row holds is the registered one's own.
    keyed = where("x.repairs", "shop_id", "", op="is not null")
    assert answer(spec([COUNT], [NAMED], filters=[keyed])) == [
        ("Alder", 2),
        ("Birch", 1),
        ("Cedar", 0),
        ("Dogwood", 0),
        (None, 1),
    ]
    either = ConditionTree(any_of=[north, where("x.shops", "region", "east")])
    assert [r[0] for r in answer(spec([COUNT], [NAMED], filters=[either]))] == [
        "Alder",
        "Birch",
        "Dogwood",
    ]
    # Read on the shop's own row, not over a join to it.
    [(_, moved)] = resolve(KNOWN, spec([COUNT], [NAMED], filters=[either]), today=T).roster.filters
    assert isinstance(moved, BoundTree) and [i.column.via for i in moved.items] == [(), ()]
    # A condition on the counted rows says nothing of the next one, on the shops.
    both = spec([COUNT], [NAMED], filters=[tyres, north])
    assert answer(both) == [("Alder", 1), ("Birch", 0)]
    # Partly of each: which shops such a condition leaves is not theirs to say.
    mixed = ConditionTree(any_of=[north, where("x.repairs", "kind", "tyre")])
    assert refused(spec([COUNT], [NAMED], filters=[mixed])).code == "plan.unplanned"


def test_a_figure_s_own_conditions_never_leave_one_out():
    chains = COUNT.model_copy(update={"filters": [where("x.repairs", "kind", "chain")]})
    assert answer(spec([chains], [NAMED])) == [
        ("Alder", 1),
        ("Birch", 0),
        ("Cedar", 0),
        ("Dogwood", 0),
        (None, 0),
    ]


def test_figures_of_two_tables_are_met_before_the_registered_ones():
    asked = spec([COUNT, SEEN, HOURS], [NAMED])
    assert answer(asked) == [
        ("Alder", 2, 1, 2.0),
        ("Birch", 1, 0, None),
        ("Cedar", 0, 2, None),
        ("Dogwood", 0, 0, None),
        (None, 2, 0, 3.0),
    ]
    plan = compiled(asked).plan
    [roster] = [n for n in walk(plan) if isinstance(n, Roster)]
    assert isinstance(roster.input, Meet)


def test_what_is_made_of_the_groups_is_made_of_every_one():
    share = Measure(label="share", derive=Derived(op="share", of=0))
    rank = Measure(label="rank", derive=Derived(op="rank", of=0, lowest=False))
    registered = where("x.shops", "shop_id", "", op="is not null")
    asked = spec([COUNT, share, rank], [NAMED], filters=[registered])
    assert answer(asked) == [
        ("Alder", 2, round(2 / 3, 6), 1),
        ("Birch", 1, round(1 / 3, 6), 2),
        ("Cedar", 0, 0.0, 3),
        ("Dogwood", 0, 0.0, 3),
    ]
    few = [MeasureCompare(measure=0, op="<", value=2)]
    assert answer(spec([COUNT], [NAMED], filters=[registered], compare=few)) == [
        ("Birch", 1),
        ("Cedar", 0),
        ("Dogwood", 0),
    ]


def test_the_first_ones_are_cut_from_every_one():
    asked = spec([COUNT], [NAMED], top=Top(n=2, lowest=True))
    assert answer(asked) == [("Cedar", 0), ("Dogwood", 0)]
    each = spec([COUNT], [NAMED, REGION], top_per_group=TopPerGroup(dimension=1, n=1))
    assert answer(each) == [
        ("Alder", "north", 2),
        ("Cedar", "south", 0),
        ("Dogwood", "east", 0),
        (None, None, 2),
    ]


def test_the_key_of_the_ones_two_joins_away_is_the_nearer_row_s_too():
    """The region a shop is of, each region registered: what the shop's row says of its key
    is said of the region's own."""
    regions = table(
        "x.regions",
        [column("region", "string", "identifier"), column("title", "string", "attribute")],
        role="dimension",
        key_columns=["region"],
        key_verified=True,
    )
    known = snapshot(
        [*KNOWN.tables, regions], [*KNOWN.joins, join("x.shops", "x.regions", ("region", "region"))]
    )
    rows = {**ROWS, "x.regions": [("north", "North"), ("south", "South"), ("west", "West")]}
    titled = Dimension(table="x.regions", column="title", label="region", fill=True)
    assert answer(spec([COUNT], [titled]), rows, known) == [
        ("North", 3),
        ("South", 0),
        ("West", 0),
        (None, 2),
    ]
    there = where("x.shops", "region", "south", op="!=")
    assert answer(spec([COUNT], [titled], filters=[there]), rows, known)[:2] == [
        ("North", 3),
        ("West", 0),
    ]
    # What the shop's row says of anything else is said of which rows are counted.
    old = where("x.shops", "opened", "2021-01-01", op="<")
    assert answer(spec([COUNT], [titled], filters=[old]), rows, known)[:3] == [
        ("North", 2),
        ("South", 0),
        ("West", 0),
    ]


def test_two_breakdowns_of_one_registered_row_are_that_row_s():
    asked = spec([COUNT], [NAMED, REGION])
    assert answer(asked) == [
        ("Alder", "north", 2),
        ("Birch", "north", 1),
        ("Cedar", "south", 0),
        ("Dogwood", "east", 0),
        (None, None, 2),
    ]


@pytest.mark.parametrize(
    "asked",
    [
        # Beside a breakdown of the counted rows: which kinds a shop of no repair has?
        spec([COUNT], [NAMED, Dimension(table="x.repairs", column="kind", label="kind")]),
        spec(
            [COUNT],
            [
                NAMED,
                Dimension(table="x.repairs", column="done_on", label="month", time_grain="month"),
            ],
        ),
        # A calendar of its own beside it.
        spec(
            [COUNT],
            [
                NAMED,
                Dimension(
                    table="x.repairs",
                    column="done_on",
                    label="month",
                    time_grain="month",
                    fill=True,
                ),
            ],
        ),
        # Of two tables' things at once.
        spec([COUNT], [NAMED, Dimension(table="x.repairs", column="kind", label="k", fill=True)]),
        # Beside something made of the registered one's own column: a month, a label.
        spec(
            [COUNT],
            [
                NAMED,
                Dimension(table="x.shops", column="opened", label="opened", time_grain="month"),
            ],
        ),
        spec(
            [COUNT],
            [
                NAMED,
                Dimension(
                    table="x.shops",
                    label="side",
                    labels=Labels(
                        branches=[
                            LabelBranch(
                                when=Condition(
                                    table="x.shops", column="region", op="=", value="north"
                                ),
                                label="cold",
                            )
                        ],
                        otherwise="warm",
                    ),
                ),
            ],
        ),
        # A list of rows holds no figure to be 0.
        spec([], [NAMED]),
    ],
)
def test_what_is_not_said_of_a_thing_without_rows_is_left_to_another_path(asked):
    assert refused(asked).code == "plan.unplanned"


def test_a_range_beside_the_registered_ones_and_a_join_with_a_condition_are_left_too():
    sized = SHOPS.model_copy(
        update={"columns": [*SHOPS.columns, column("size", "double", "measure")]}
    )
    linked = join("x.repairs", "x.shops", ("shop_id", "shop_id"))
    known = snapshot([sized, REPAIRS], [linked])
    size = Dimension(table="x.shops", column="size", label="size", bins=[10, 20])
    assert refused(spec([COUNT], [NAMED, size]), known).params == {"field": "dimensions[0].fill"}
    # A shop as the join reads it, not as it is registered: only the ones of one region.
    partly = linked.model_copy(update={"parent_conditions": [("region", "north")]})
    known = snapshot([SHOPS, REPAIRS], [partly])
    assert refused(spec([COUNT], [NAMED]), known).code == "plan.unplanned"


def test_parts_whose_things_differ_are_left_to_another_path():
    """Figures of several tables each aggregated on its own: the things they are of are one
    set, by the same columns and conditions, or which are meant is not known."""

    def bound(*dimensions, **fields):
        return resolve(KNOWN, spec([COUNT], [*dimensions], **fields), today=T)

    named, keyed = bound(NAMED), bound(shop())
    plain = bound(NAMED.model_copy(update={"fill": False}))
    fewer = bound(NAMED, filters=[where("x.shops", "region", "north")])
    assert one_roster([named, bound(NAMED)]) is named.roster is not None
    assert one_roster([plain, plain]) is None
    for parts in (
        [named, keyed],
        [named, fewer],
        [named, plain],
        [plain, named],
        [named, named, keyed],
    ):
        with pytest.raises(Unsupported) as error:
            one_roster(parts)
        assert error.value.code == "plan.unplanned"
        assert error.value.params == {"field": "dimensions[0].fill"}


def over(inner: dict, dimensions=(), **fields) -> QuerySpec:
    """The repairs of each member's day counted once, then `dimensions` over them."""
    shown = Measure(table="over", aggregation="count", label="kinds")
    summed = Measure(table="over", column="m0", aggregation="sum", label="fees")
    return QuerySpec(
        answerable=True,
        measures=[shown, summed],
        dimensions=list(dimensions),
        over=InnerQuery(measures=[FEES], period=MARCH, **inner),
        **fields,
    )


EACH_KIND = [
    shop(fill=False),
    Dimension(table="x.repairs", column="kind", label="kind"),
]


def test_a_question_over_an_inner_query_shows_every_one_of_the_inner_breakdown():
    every = Dimension(table="over", column="d0", label="shop", fill=True)
    asked = over({"dimensions": EACH_KIND}, [every])
    rows = answer(asked)
    assert [(r[0], *r[-2:]) for r in rows] == [
        ("s1", 2, 40.0),
        ("s2", 1, 5.0),
        ("s3", 0, 0.0),
        ("s4", 0, 0.0),
        ("s7", 1, 7.0),
        (None, 1, 2.0),
    ]
    # The shops' own conditions, written inside or outside, keep them; one on the inner
    # figure or the counted rows does not.
    north = where("x.shops", "region", "north")
    inside = over({"dimensions": EACH_KIND, "filters": [north]}, [every])
    assert [r[0] for r in answer(inside)] == ["s1", "s2"]
    chains = where("x.repairs", "kind", "chain")
    counted = over({"dimensions": EACH_KIND, "filters": [chains]}, [every])
    assert [(r[0], r[-1]) for r in answer(counted)] == [
        ("s1", 30.0),
        ("s2", 0.0),
        ("s3", 0.0),
        ("s4", 0.0),
    ]
    some = over({"dimensions": EACH_KIND}, [every], filters=[where("over", "m0", "9", op=">")])
    assert [(r[0], r[-1]) for r in answer(some)][:3] == [("s1", 40.0), ("s2", 0.0), ("s3", 0.0)]
    keyed = over(
        {"dimensions": EACH_KIND}, [every], filters=[where("over", "d0", "", op="is not null")]
    )
    assert [r[0] for r in answer(keyed)] == ["s1", "s2", "s3", "s4", "s7"]
    # Each of the two says which: the inner condition and the outer one.
    others = [where("over", "d0", "s2", op="!=")]
    twice = over({"dimensions": EACH_KIND, "filters": [north]}, [every], filters=others)
    assert [r[0] for r in answer(twice)] == ["s1"]


@pytest.mark.parametrize(
    "asked",
    [
        # The inner query itself shows every one: each a subject of the figure over them.
        over({"dimensions": [NAMED]}),
        # An inner figure, or an inner bucket, is no thing a table registers.
        over(
            {"dimensions": EACH_KIND},
            [Dimension(table="over", column="m0", label="fee", fill=True)],
        ),
        over(
            {
                "dimensions": [
                    Dimension(table="x.shops", column="opened", label="month", time_grain="month"),
                    Dimension(table="x.repairs", column="kind", label="kind"),
                ]
            },
            [Dimension(table="over", column="d0", label="month", fill=True)],
        ),
        # Of the inner query's first ones.
        over(
            {"dimensions": EACH_KIND, "top": Top(n=1)},
            [Dimension(table="over", column="d0", label="shop", fill=True)],
        ),
        # Beside an inner breakdown of the counted rows.
        over(
            {"dimensions": EACH_KIND},
            [
                Dimension(table="over", column="d0", label="shop", fill=True),
                Dimension(table="over", column="d1", label="kind"),
            ],
        ),
    ],
)
def test_what_an_inner_query_does_not_say_of_them_is_left_to_another_path(asked):
    assert refused(asked).code == "plan.unplanned"


def roster_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    ranged = Dimension(table="x.repairs", column="fee", label="fee", bins=[10, 20], fill=True)
    owners = table(
        "x.owners",
        [column("shop_id", "string", "identifier"), column("owner", "string", "attribute")],
        role="dimension",
        key_columns=["shop_id"],
        key_verified=True,
    )
    two = snapshot(
        [SHOPS, REPAIRS, owners],
        [
            join("x.repairs", "x.shops", ("shop_id", "shop_id")),
            join("x.repairs", "x.owners", ("shop_id", "shop_id")),
        ],
    )
    return [(spec([COUNT], [ranged]), KNOWN), (spec([COUNT], [shop()]), two)]


def test_a_number_s_range_and_a_key_two_tables_register_are_refused_saying_why():
    found = []
    for asked, known in roster_refused():
        error = refused(asked, known)
        with pytest.raises(Undefined) as undefined:
            interpret(known, asked, {})
        assert undefined.value.code == error.code
        found.append((error.code, error.params))
    assert found == [
        ("fill.no_time", {"dimension": "fee"}),
        ("fill.which_table", {"dimension": "shop", "tables": "owners, shops"}),
    ]


def test_a_column_a_code_list_names_is_left_to_a_path_that_reads_the_list():
    kinds = KNOWN.model_copy(deep=True)
    next(c for c in kinds.table("x.repairs").columns if c.name == "kind").code_domain = "kinds"
    by_kind = Dimension(table="x.repairs", column="kind", label="kind", fill=True)
    error = refused(spec([COUNT], [by_kind]), kinds)
    assert (error.code, error.params) == ("plan.unplanned", {"field": "dimensions[0].fill"})
    # Of no list, the values the table holds at any time are the ones there are, whatever
    # else is asked of the counted rows.
    today = Period(start=T, end=T)
    assert answer(spec([COUNT], [by_kind], period=today)) == [("chain", 0), ("tyre", 0)]
    dear = where("x.repairs", "fee", "20", op=">")
    assert answer(spec([COUNT], [by_kind], filters=[dear])) == [("chain", 1), ("tyre", 0)]
    # No chain ever cost so little: that is of the repairs counted, not of which kinds there are.
    cheap = where("x.repairs", "fee", "8", op="<")
    assert answer(spec([COUNT], [by_kind], filters=[cheap])) == [("chain", 0), ("tyre", 3)]
    tyres = where("x.repairs", "kind", "tyre")
    assert answer(spec([COUNT], [by_kind], period=today, filters=[tyres])) == [("tyre", 0)]


def test_a_condition_on_other_rows_of_the_counted_one_leaves_every_thing():
    parts = table(
        "x.parts",
        [column("part_id", "string", "identifier"), column("repair_id", "string", "identifier")],
        key_columns=["part_id"],
        key_verified=True,
    )
    repaired = join("x.parts", "x.repairs", ("repair_id", "repair_id"))
    known = snapshot([*KNOWN.tables, parts], [*KNOWN.joins, repaired])
    rows = {**ROWS, "x.parts": [("p1", "r1"), ("p2", "r1"), ("p3", "r3")]}
    # The repairs that took a part: which repairs are counted, not which shops there are.
    took = RowsIn(table="x.parts", present=True, within="ever")
    assert answer(spec([COUNT], [NAMED], rows_in=[took]), rows, known) == [
        ("Alder", 1),
        ("Birch", 1),
        ("Cedar", 0),
        ("Dogwood", 0),
    ]
    # The shops with a visit: which shops those are is not said by the shops' own rows.
    visited = RowsIn(table="x.visits", present=True, subject="x.shops")
    assert refused(spec([COUNT], [NAMED], rows_in=[visited]), known).code == "plan.unplanned"


def test_a_snapshot_of_the_registered_ones_is_left_to_another_path():
    daily = SHOPS.model_copy(
        update={
            "columns": [*SHOPS.columns, column("base_dt", "string", "time", partition_key=True)],
            "temporal_partition_keys": ["base_dt"],
        }
    )
    known = snapshot([daily, REPAIRS], [join("x.repairs", "x.shops", ("shop_id", "shop_id"))])
    assert refused(spec([COUNT], [NAMED]), known).code == "plan.unplanned"


def test_the_registered_ones_are_read_by_their_rules_and_nothing_else():
    asked = spec([COUNT], [NAMED], filters=[where("x.shops", "region", "north")])
    bound = resolve(KNOWN, asked, today=T)
    plan = compiled(asked).plan
    [roster] = [n for n in walk(plan) if isinstance(n, Roster)]
    [scan] = own_scans(roster.every)
    assert scan.table.id == "x.shops"
    check_plan(plan, bound)

    def changed(**fields):
        def swap(node):
            return replace(node, **fields) if isinstance(node, Roster) else None

        return _with(plan, swap)

    grouped = roster.every.input
    kept = grouped.input
    assert isinstance(kept, Filter)
    unruled = replace(roster.every, input=replace(grouped, input=kept.input))
    with pytest.raises(PlanBug) as error:
        check_i10(changed(every=unruled), bound)
    assert error.value.code == "bug.roster"
    with pytest.raises(PlanBug) as error:
        check_i10(plan, replace(bound, roster=None))
    assert error.value.code == "bug.roster"


def _with(node, swap):
    """`node` with each part `swap` gives another for in its place."""
    new = swap(node)
    if new is not None:
        return new
    child = getattr(node, "input", None)
    return node if child is None else replace(node, input=_with(child, swap))
