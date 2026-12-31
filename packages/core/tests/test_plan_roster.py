"""Every one of the things a breakdown is by, those no row is counted for too (definition
table roster.every, query-compiler.md), run on rows: which table registers them, what of
the question keeps one of them, what a figure is where no row is counted, and what is left
to another path."""

import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.knowledge.model import MetricKnowledge, TermKnowledge, TermRef, ValueLabel
from core.query.plan import PlanCompiled, PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import BoundTree
from core.query.plan.check import check_i10, check_plan
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.nodes import Filter, Meet, Roster, Scan, own_scans, walk, walk_own
from core.query.plan.resolve import resolve
from core.query.plan.roster import bound_roster, one_roster
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    Overall,
    Period,
    QuerySpec,
    RowsIn,
    Top,
    TopPerGroup,
    Unlisted,
)

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import compare
from oracle.interpreter import Undefined, interpret
from test_plan_decimals import _swapped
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
# A server is told from another within its game: a login's server code alone names none.
GAMES = snapshot(
    [
        table(
            "g.servers",
            [
                column("game", "string", "identifier"),
                column("server", "string", "identifier"),
                column("title", "string", "attribute"),
                column("host", "string", "identifier"),
            ],
            role="dimension",
            key_columns=["game", "server"],
            key_verified=True,
        ),
        table(
            "g.logins",
            [
                column("login_id", "string", "identifier"),
                column("game", "string", "identifier"),
                column("server", "string", "identifier"),
                column("device", "string", "identifier"),
            ],
            key_columns=["login_id"],
            key_verified=True,
        ),
    ],
    [join("g.logins", "g.servers", ("game", "game"), ("server", "server"))],
)
LOGINS = Measure(table="g.logins", aggregation="count", label="logins")
SERVER = Dimension(table="g.logins", column="server", label="server", fill=True)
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


def test_a_registered_row_of_no_value_in_the_breakdown_is_none_of_the_things():
    """A shop of no region is no region: a row of no name at 0 would be read as one."""
    shops = [*ROWS["x.shops"], ("s5", "Elm", None, date(2024, 1, 1), "N")]
    asked = spec([COUNT], [REGION.model_copy(update={"fill": True})])
    north = {**ROWS, "x.shops": shops, "x.repairs": ROWS["x.repairs"][:3]}
    assert answer(asked, north) == [("east", 0), ("north", 3), ("south", 0)]
    # Its repairs are counted, as any of no region are.
    of_it = {**north, "x.repairs": [("r8", "s5", date(2026, 3, 4), "tyre", 1.0, 1.0)]}
    assert answer(asked, of_it) == [("east", 0), ("north", 0), ("south", 0), (None, 1)]


@pytest.mark.parametrize("no_shop", [None, ""])
def test_a_group_of_no_name_and_no_figure_is_no_row_and_one_of_either_is(no_shop):
    """Repairs of no shop that none has the hours of: averaged by shop, they were a last row of
    empty cells alone (2026-12-31)."""
    waiting = ("r7", no_shop, date(2026, 3, 9), "tyre", None, None)
    rows = {**ROWS, "x.repairs": [*ROWS["x.repairs"][:4], waiting]}
    assert answer(spec([HOURS], [NAMED]), rows) == [
        ("Alder", 2.0),
        ("Birch", None),
        ("Cedar", None),
        ("Dogwood", None),
    ]
    by_key = [(r[0], r[-1]) for r in answer(spec([HOURS], [shop()]), rows)]
    assert by_key == [("s1", 2.0), ("s2", None), ("s3", None), ("s4", None)]
    # Counted, it is a row: what the rows add up to is not less for it.
    counted = answer(spec([COUNT, HOURS], [NAMED]), rows)
    assert (None, 1, None) in counted and sum(r[1] for r in counted) == 4
    assert (no_shop, 1) in [(r[0], r[-1]) for r in answer(spec([COUNT], [shop()]), rows)]
    # So is one that has a name, no one registered it or not.
    unknown = {**rows, "x.repairs": [("r5", "s7", date(2026, 3, 9), "tyre", 7.0, None)]}
    assert ("s7", None) in [(r[0], r[-1]) for r in answer(spec([HOURS], [shop()]), unknown)]


def test_a_group_of_no_name_and_no_figure_is_not_counted_after_it_is_left_out():
    waiting = ("r7", None, date(2026, 3, 9), "tyre", None, None)
    rows = {**ROWS, "x.repairs": [*ROWS["x.repairs"][:4], waiting]}
    inner = InnerQuery(measures=[HOURS], dimensions=[NAMED], period=MARCH)
    shops = Measure(table="over", aggregation="count", label="shops")
    assert answer(QuerySpec(answerable=True, over=inner, measures=[shops]), rows) == [(4,)]


def test_every_registered_one_is_said_by_each_breakdown_it_is_shown_by():
    [said] = [n for n in compiled(spec([COUNT], [NAMED, REGION])).notes if n.code == "roster.every"]
    assert said.params == {"table": "shops", "breakdown": "shop, region"}


def test_the_first_rows_of_the_registered_ones_are_not_every_one_of_them():
    # The first two shops, each a row, and every shop: both cannot be shown.
    shops = Measure(table="x.shops", aggregation="count", label="shops")
    error = refused(spec([shops], [NAMED], period=None, top=Top(n=2, rows=True)))
    assert (error.code, error.params) == ("plan.unplanned", {"field": "top"})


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


def test_a_ratio_of_two_tables_figures_is_of_every_one_and_empty_where_nothing_divides_it():
    visits = MetricKnowledge(
        id="x.visits.visits",
        name="visits",
        label="visits",
        table="x.visits",
        aggregation="count",
        target_column=None,
        time_column="seen_on",
    )
    known = KNOWN.model_copy(update={"metrics": [visits]})
    each = COUNT.model_copy(update={"label": "a visit", "divide_by": visits.id})
    assert answer(spec([each, FEES], [NAMED]), knowledge=known) == [
        ("Alder", 2.0, 40.0),
        ("Birch", None, 5.0),
        ("Cedar", 0.0, 0.0),
        ("Dogwood", None, 0.0),
        (None, None, 9.0),
    ]


@pytest.mark.parametrize(
    "counted, registered, met",
    [("int", "bigint", True), ("bigint", "int", True), ("string", "bigint", False)],
)
def test_the_ones_are_met_by_a_key_of_one_kind(counted, registered, met):
    """A number and the text of one: whether two are one is not known."""

    def keyed(of, kind: str):
        first = {"x.shops": 0, "x.repairs": 1}[of.id]
        columns = [
            c.model_copy(update={"type": kind}) if i == first else c
            for i, c in enumerate(of.columns)
        ]
        return of.model_copy(update={"columns": columns, "names": {}})

    known = snapshot(
        [keyed(SHOPS, registered), keyed(REPAIRS, counted)],
        [join("x.repairs", "x.shops", ("shop_id", "shop_id"))],
    )
    asked = spec([COUNT], [shop()])
    if not met:
        error = refused(asked, known)
        assert (error.code, error.params) == ("plan.unplanned", {"field": "dimensions[0].fill"})
        return
    rows = {
        "x.shops": [(int(r[0][1:]), *r[1:]) for r in ROWS["x.shops"]],
        "x.repairs": [(r[0], r[1] and int(r[1][1:]), *r[2:]) for r in ROWS["x.repairs"]],
    }
    assert answer(asked, rows, known) == [(1, 2), (2, 1), (3, 0), (4, 0), (7, 1), (None, 1)]


EMPTY = NAMED.model_copy(update={"blank": True})


def test_no_figure_of_one_without_a_row_has_a_value_where_that_is_asked():
    """A document that has every one listed may have one with nothing left empty, "not written
    as 0": a count and a sum of no rows are then of no value, as an average is."""
    asked = spec([COUNT, FEES, HOURS], [EMPTY])
    assert answer(asked) == [
        ("Alder", 2, 40.0, 2.0),
        ("Birch", 1, 5.0, None),
        ("Cedar", None, None, None),
        ("Dogwood", None, None, None),
        (None, 2, 9.0, 3.0),
    ]
    [said] = [n for n in compiled(asked).notes if n.code.startswith("roster.")]
    assert said.code == "roster.every_blank"
    assert said.params == {"table": "shops", "breakdown": "shop"}
    # One with a row that a figure's own condition leaves out has rows: none of them is 0.
    chains = COUNT.model_copy(update={"filters": [where("x.repairs", "kind", "chain")]})
    assert answer(spec([chains], [EMPTY])) == [
        ("Alder", 1),
        ("Birch", 0),
        ("Cedar", None),
        ("Dogwood", None),
        (None, 0),
    ]
    # So has one that a row of the other table is counted for.
    assert answer(spec([COUNT, SEEN], [EMPTY])) == [
        ("Alder", 2, 1),
        ("Birch", 1, 0),
        ("Cedar", 0, 2),
        ("Dogwood", None, None),
        (None, 2, 0),
    ]


def test_what_is_made_of_a_figure_left_empty_is_empty_and_it_meets_no_condition():
    share = Measure(label="share", derive=Derived(op="share", of=0))
    rank = Measure(label="rank", derive=Derived(op="rank", of=0, lowest=False))
    registered = where("x.shops", "shop_id", "", op="is not null")
    asked = spec([COUNT, share, rank], [EMPTY], filters=[registered])
    assert answer(asked) == [
        ("Alder", 2, round(2 / 3, 6), 1),
        ("Birch", 1, round(1 / 3, 6), 2),
        ("Cedar", None, None, None),
        ("Dogwood", None, None, None),
    ]
    few = [MeasureCompare(measure=0, op="<", value=2)]
    assert answer(spec([COUNT], [EMPTY], filters=[registered], compare=few)) == [("Birch", 1)]
    # None of them is the first or the last by it.
    assert answer(spec([COUNT], [EMPTY], filters=[registered], top=Top(n=1, lowest=True))) == [
        ("Birch", 1)
    ]


def test_a_figure_is_left_empty_by_the_code_alone():
    """What a table writes for one with nothing is read of the document that has it listed: a
    writer is shown no such field, and one it writes is refused."""
    said = EMPTY.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    assert said["blank"] is True and Dimension.model_validate(said) == EMPTY
    with pytest.raises(ValidationError, match="blank is server-issued"):
        Dimension.model_validate(said, context={"model": True})
    assert "blank" not in Dimension.model_json_schema()["properties"]
    assert "blank" not in NAMED.model_dump(mode="json")
    # Said of a breakdown that lists only those counted, it is read by no part of the plan.
    alone = EMPTY.model_copy(update={"fill": False})
    with pytest.raises(PlanBug) as error:
        compiled(spec([COUNT], [alone]))
    assert error.value.code == "bug.unconsumed"
    assert error.value.params == {"fields": "dimensions[0].blank"}


def leaving(*regions, of=NAMED, column_="region") -> Dimension:
    return of.model_copy(update={"unlisted": Unlisted(column=column_, values=[*regions])})


def test_a_kind_left_unlisted_has_no_row_of_its_own_and_every_row_is_counted():
    """Definition table roster.unlisted: which of the registered ones are rows, never which of
    the counted ones are counted."""
    asked = spec([COUNT, FEES, HOURS], [NAMED])
    rest = [r for r in answer(asked) if r[0] not in ("Cedar", "Dogwood")]
    assert answer(spec([COUNT, FEES, HOURS], [leaving("south", "east")])) == rest
    assert (None, 2, 9.0, 3.0) in rest  # the rows of no registered shop
    # A repair at a shop of such a kind is counted, and the shop shown.
    assert answer(spec([COUNT], [leaving("north", "east")])) == [
        ("Alder", 2),
        ("Birch", 1),
        ("Cedar", 0),
        (None, 2),
    ]
    # One that says no kind is of none of them.
    elm = {**ROWS, "x.shops": [*ROWS["x.shops"], ("s5", "Elm", None, date(2024, 1, 1), "N")]}
    assert ("Elm", 0) in answer(spec([COUNT], [leaving("south", "east")]), elm)
    # By the key the counted rows name them by, beside a condition on them, and left empty.
    keyed = answer(spec([COUNT], [leaving("east", of=shop())]))
    assert [r[0] for r in keyed] == ["s1", "s2", "s3", "s7", None]
    either = where("x.shops", "region", ["north", "east"], op="in")
    assert answer(spec([COUNT], [leaving("east", of=EMPTY)], filters=[either])) == [
        ("Alder", 2),
        ("Birch", 1),
    ]
    # Of two tables' figures: a row of either is one.
    assert ("Cedar", 0, 2) in answer(spec([COUNT, SEEN], [leaving("south", "east")]))


def test_what_a_table_leaves_unlisted_is_said_and_is_the_code_s_alone():
    asked = leaving("south", "east")
    notes = compiled(spec([COUNT], [asked])).notes
    [told] = [n for n in notes if n.code == "roster.unlisted"]
    assert told.params == {"table": "shops", "column": "region", "left": "south, east"}
    assert "filter.null_kept" not in {n.code for n in notes}
    said = asked.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    assert said["unlisted"] == {"column": "region", "values": ["south", "east"]}
    assert Dimension.model_validate(said) == asked
    with pytest.raises(ValidationError, match="unlisted is server-issued"):
        Dimension.model_validate(said, context={"model": True})
    assert refused(spec([COUNT], [leaving("a", column_="size")])).code == "column.unknown"


def test_a_kind_left_unlisted_is_said_as_its_label_is_shown():
    """As a screen shows it before what it means, and as it is written where neither is said."""
    region = next(c for c in SHOPS.columns if c.name == "region")
    labels = {
        "north": ValueLabel(display="N", meaning="the north"),
        "south": ValueLabel(meaning="the south"),
        "east": ValueLabel(category="far"),
    }
    named = region.model_copy(update={"value_labels": labels})
    columns = [named if c is region else c for c in SHOPS.columns]
    known = snapshot([SHOPS.model_copy(update={"columns": columns}), REPAIRS, VISITS], KNOWN.joins)
    notes = compiled(spec([COUNT], [leaving("north", "south", "east", "west")]), known).notes
    [told] = [n for n in notes if n.code == "roster.unlisted"]
    assert told.params["left"] == "N, the south, east, west"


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

    named, keyed = bound(NAMED).roster, bound(shop()).roster
    plain = bound(NAMED.model_copy(update={"fill": False})).roster
    fewer = bound(NAMED, filters=[where("x.shops", "region", "north")]).roster
    assert one_roster([named, bound(NAMED).roster]) is named is not None
    assert one_roster([plain, plain]) is plain is None
    for rosters in (
        [named, keyed],
        [named, fewer],
        [named, plain],
        [plain, named],
        [named, named, keyed],
    ):
        with pytest.raises(Unsupported) as error:
            one_roster(rosters)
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


def test_an_inner_query_leaves_one_without_a_row_empty_where_that_is_asked():
    """Of the outer figures: summed over the inner ones, none of a shop of no repair is 0."""
    every = Dimension(table="over", column="d0", label="shop", fill=True, blank=True)
    asked = over({"dimensions": EACH_KIND}, [every])
    assert [(r[0], *r[-2:]) for r in answer(asked)] == [
        ("s1", 2, 40.0),
        ("s2", 1, 5.0),
        ("s3", None, None),
        ("s4", None, None),
        ("s7", 1, 7.0),
        (None, 1, 2.0),
    ]
    assert "roster.every_blank" in {n.code for n in compiled(asked).notes}
    # Of two tables' figures: a shop of a visit and no repair has rows.
    region = Dimension(table="over", column="d1", label="region", fill=True, blank=True)
    met = met_over([shop(table_="x.shops", fill=False), REGION], [region])
    assert answer(met) == [
        ("east", None, None, None),
        ("north", 3, 1, 3.0),
        ("south", 0, 2, 0.0),
        (None, 2, 0, None),
    ]


def met_over(dimensions, asked, **fields) -> QuerySpec:
    """The repairs and the visits of each of `dimensions` counted once, then each of `asked`
    shown with both and the repairs a visit."""
    inner = {k: v for k, v in fields.items() if k in InnerQuery.model_fields and k != "filters"}
    inner["filters"] = fields.get("inside", [])
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(table="over", column="m0", aggregation="sum", label="repairs"),
            Measure(table="over", column="m1", aggregation="sum", label="visits"),
            Measure(label="a visit", derive=Derived(op="ratio", of=0, other=1)),
        ],
        dimensions=asked,
        filters=fields.get("outside", []),
        over=InnerQuery(
            measures=[COUNT, SEEN], dimensions=dimensions, **{"period": MARCH, **inner}
        ),
    )


def test_a_question_over_figures_of_two_tables_shows_every_one_of_the_inner_breakdown():
    """The things are read once, whichever of the two tables' rows name them: one of neither
    is a row of 0 and 0, and of no ratio."""
    shops = [shop(table_="x.shops", fill=False), REGION]
    region = Dimension(table="over", column="d1", label="region", fill=True)
    asked = met_over(shops, [region])
    assert answer(asked) == [
        ("east", 0, 0, None),
        ("north", 3, 1, 3.0),
        ("south", 0, 2, 0.0),
        (None, 2, 0, None),
    ]
    assert [n.code for n in compiled(asked).notes].count("roster.every") == 1
    # By the key the counted rows hold, as each table's own rows name the shop.
    each = Dimension(table="over", column="d0", label="shop", fill=True)
    keyed = met_over([shop(fill=False)], [each])
    assert [(r[0], *r[-3:]) for r in answer(keyed)] == [
        ("s1", 2, 1, 2.0),
        ("s2", 1, 0, None),
        ("s3", 0, 2, 0.0),
        ("s4", 0, 0, None),
        ("s7", 1, 0, None),
        (None, 1, 0, None),
    ]
    # What is said of the shops, inside or outside, says which there are; what is said of the
    # rows one of the two counts says which of them are counted.
    north = where("x.shops", "region", "north")
    assert [r[0] for r in answer(met_over(shops, [region], inside=[north]))] == ["north"]
    others = [where("over", "d1", "north", op="!=")]
    kept = answer(met_over(shops, [region], outside=others))
    assert [r[0] for r in kept] == ["east", "south", None]
    busy = [where("over", "m0", "1", op=">")]
    assert [r[:3] for r in answer(met_over(shops, [region], outside=busy))] == [
        ("east", 0, 0),
        ("north", 2, 1),
        ("south", 0, 0),
        (None, 2, 0),
    ]


def test_the_first_ones_of_an_inner_query_of_two_tables_are_not_every_one():
    shops = [shop(table_="x.shops", fill=False)]
    each = Dimension(table="over", column="d0", label="shop", fill=True)
    assert compiled(met_over(shops, [each]))
    first = refused(met_over(shops, [each], top=Top(n=1)))
    assert (first.code, first.params) == ("plan.unplanned", {"field": "dimensions[0].fill"})


def test_what_leaves_a_registered_one_out_is_a_rule_of_a_question_over_an_inner_query_too():
    """The bench is no shop: whoever reads the shops, for the inner rows or for every one of
    them, keeps their rule, and a plan reading them without it is a bug (invariant I5)."""
    every = Dimension(table="over", column="d0", label="shop", fill=True)
    bound = resolve(KNOWN, over({"dimensions": EACH_KIND}, [every]), today=T)
    assert bound.roster is not None and bound.roster.rules
    assert bound.rules_of("x.shops") == bound.roster.rules
    unfilled = Dimension(table="over", column="d0", label="shop")
    bound = resolve(KNOWN, over({"dimensions": EACH_KIND}, [unfilled]), today=T)
    assert bound.roster is None and bound.rules_of("x.shops") == ()


@pytest.mark.parametrize(
    "asked",
    [
        # An inner figure is no thing a table registers.
        over(
            {"dimensions": EACH_KIND},
            [Dimension(table="over", column="m0", label="fee", fill=True)],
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
    return [
        (spec([COUNT], [ranged]), KNOWN),
        (spec([COUNT], [DONE_ON]), KNOWN),
        (spec([COUNT], [OPENED]), KNOWN),
        (spec([COUNT], [shop()]), two),
        (spec([LOGINS], [SERVER], period=None), GAMES),
    ]


# A date of the counted rows, and one of the registered ones, by no time unit.
DONE_ON = Dimension(table="x.repairs", column="done_on", label="day", fill=True)
OPENED = Dimension(table="x.shops", column="opened", label="opened", fill=True)


def test_what_is_refused_of_every_registered_one_says_why():
    found = []
    for asked, known in roster_refused():
        error = refused(asked, known)
        with pytest.raises(Undefined) as undefined:
            interpret(known, asked, {})
        assert undefined.value.code == error.code
        found.append((error.code, error.params))
    assert found == [
        ("fill.no_time", {"dimension": "fee"}),
        ("fill.no_time", {"dimension": "day"}),
        ("fill.no_time", {"dimension": "opened"}),
        ("fill.which_table", {"dimension": "shop", "tables": "owners, shops"}),
        ("fill.unlisted", {"dimension": "server"}),
    ]


def test_the_days_there_are_are_the_calendar_s():
    # Never the days some row holds at any time, those of no month asked among them.
    asked = [DONE_ON.model_copy(update={"time_grain": "day"})]
    days = dict(answer(spec([COUNT], asked)))
    assert len(days) == 31 and [days[date(2026, 3, d)] for d in (1, 2, 9)] == [0, 1, 3]
    # The month an inner query counts by is a day to the outer question.
    month = Dimension(table="x.shops", column="opened", label="month", time_grain="month")
    every = Dimension(table="over", column="d0", label="month", fill=True)
    error = refused(over({"dimensions": [month, EACH_KIND[1]]}, [every]))
    assert (error.code, error.params) == ("fill.no_time", {"dimension": "month"})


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
    tyres = where("x.repairs", "kind", "tyre")
    assert answer(spec([COUNT], [by_kind], period=today, filters=[tyres])) == [("tyre", 0)]
    # Of the figure alone, a condition on another column is of the repairs it counts.
    dear = where("x.repairs", "fee", "20", op=">")
    counted = COUNT.model_copy(update={"filters": [dear]})
    assert answer(spec([counted], [by_kind])) == [("chain", 1), ("tyre", 0)]


def test_a_condition_beside_the_values_the_counted_rows_hold_does_not_say_which_there_are():
    """The kinds of the dear repairs, or of every repair, the dear ones counted? A shop's
    other repairs, of kinds it never does, were each shown at 0."""
    by_kind = Dimension(table="x.repairs", column="kind", label="kind", fill=True)
    dear = where("x.repairs", "fee", "20", op=">")
    north = where("x.shops", "region", "north")
    for kept in (dear, north, ConditionTree(any_of=[dear, north])):
        error = refused(spec([COUNT], [by_kind], filters=[kept]))
        assert (error.code, error.params) == ("plan.unplanned", {"field": "dimensions[0].fill"})
        with pytest.raises(Undefined):
            interpret(KNOWN, spec([COUNT], [by_kind], filters=[kept]), ROWS)
    # So are the ones with rows of another table, of each kind or of each counted row.
    visited = RowsIn(table="x.visits", present=True, subject="x.shops")
    assert refused(spec([COUNT], [by_kind], rows_in=[visited])).code == "plan.unplanned"


def test_what_no_one_key_registers_is_broken_down_by_the_table_that_does():
    """The servers a login names are not all there are: one nobody has logged in to is in the
    servers' table alone, and a login names it by its game too."""
    rows = {
        "g.servers": [
            ("a", "1", "A one", "h1"),
            ("a", "2", "A two", "h2"),
            ("b", "1", "B one", "h1"),
            ("b", "2", "B new", "h3"),
        ],
        "g.logins": [("l1", "a", "1", "d1"), ("l2", "a", "1", "d2"), ("l3", "b", "1", "d1")],
    }
    game = Dimension(table="g.logins", column="game", label="game")
    for asked in ([SERVER], [game, SERVER], [SERVER.model_copy(update={"column": "device"})]):
        assert refused(spec([LOGINS], asked, period=None), GAMES).code == "fill.unlisted"
    # Whatever role the column was given: the relation says it names a server.
    coded = GAMES.model_copy(deep=True)
    [server] = [c for c in coded.table("g.logins").columns if c.name == "server"]
    server.role = "code"
    assert refused(spec([LOGINS], [SERVER], period=None), coded).code == "fill.unlisted"
    # No relation says it either: an identifier the counted rows alone hold.
    alone = snapshot([t for t in GAMES.tables if t.id == "g.logins"])
    assert refused(spec([LOGINS], [SERVER], period=None), alone).code == "fill.unlisted"

    def of(column_: str, fill: bool = False) -> Dimension:
        return Dimension(table="g.servers", column=column_, label=column_, fill=fill)

    both = spec([LOGINS], [of("game"), of("server", fill=True)], period=None)
    every = [("a", "1", 2), ("a", "2", 0), ("b", "1", 1), ("b", "2", 0)]
    assert answer(both, rows, GAMES) == every
    titled = answer(spec([LOGINS], [of("title", fill=True)], period=None), rows, GAMES)
    assert titled == [("A one", 2), ("A two", 0), ("B new", 0), ("B one", 1)]
    # A host the servers name is of a table not known here, unless it tells each server.
    host = spec([LOGINS], [of("host", fill=True)], period=None)
    assert refused(host, GAMES).code == "fill.unlisted"
    told = GAMES.model_copy(deep=True)
    told.table("g.servers").unique_sets = [["host"]]
    each = {**rows, "g.servers": [(*r[:3], f"h{i}") for i, r in enumerate(rows["g.servers"])]}
    assert answer(host, each, told) == [("h0", 2), ("h1", 0), ("h2", 1), ("h3", 0)]


def _shared(shop_column, repair_column, *joins, **tables):
    """KNOWN with one more column of the shops and one of the repairs."""
    shops = SHOPS.model_copy(update={"columns": [*SHOPS.columns, shop_column]})
    repairs = REPAIRS.model_copy(update={"columns": [*REPAIRS.columns, repair_column]})
    others = [t for t in KNOWN.tables if t.id not in (SHOPS.id, REPAIRS.id)]
    return snapshot([shops, repairs, *others, *tables.values()], [*KNOWN.joins, *joins])


OWNERS = table(
    "x.owners",
    [column("owner_id", "string", "identifier"), column("tier", "string", "code")],
    role="dimension",
    key_columns=["owner_id"],
    key_verified=True,
)
PAID_BY = join("x.repairs", "x.owners", ("payer_id", "owner_id"))
OWNED_BY = join("x.shops", "x.owners", ("owner_id", "owner_id"))
PAYER = column("payer_id", "string", "identifier")
OWNER = column("owner_id", "string", "identifier")


@pytest.mark.parametrize(
    "known, kept, both",
    [
        # One name in each: the repairs of an open status, or those of an open shop?
        (
            _shared(column("status", "string", "code"), column("status", "string", "code")),
            where("x.repairs", "status", "a"),
            True,
        ),
        (
            _shared(
                column("status", "string", "code", values=["a", "b"]),
                column("status", "string", "code", values=["b", "c"]),
            ),
            where("x.repairs", "status", "a"),
            True,
        ),
        (
            _shared(
                column("status", "string", "code", values=["open", "shut"]),
                column("status", "string", "code", values=["a", "c"]),
            ),
            where("x.repairs", "status", "a"),
            False,
        ),
        (
            _shared(column("status", "string", "code"), column("state", "string", "code")),
            where("x.repairs", "state", "a"),
            False,
        ),
        # A date is each row's own.
        (
            _shared(column("noted", "date", "attribute"), column("noted", "date", "attribute")),
            where("x.repairs", "noted", "2026-01-01"),
            False,
        ),
        # Which of many keys a sample held tells nothing: a client's repairs, or its shops'?
        (
            _shared(
                column("client_id", "string", "identifier", values=["c2", "c9"]),
                column("client_id", "string", "identifier", values=["c1", "c5"]),
            ),
            where("x.repairs", "client_id", "c1"),
            True,
        ),
        (
            _shared(
                column("client_id", "string", "code", values=["c2", "c9"]),
                column("client_id", "string", "identifier", values=["c1", "c5"]),
            ),
            where("x.repairs", "client_id", "c1"),
            True,
        ),
        (
            _shared(
                column("client_id", "string", "identifier", values=["c2", "c9"]),
                column("client_id", "string", "code", values=["c1", "c5"]),
            ),
            where("x.repairs", "client_id", "c1"),
            True,
        ),
        # Nor of two columns naming the rows of one table.
        (
            _shared(
                column("owner_id", "string", "code", values=["c2", "c9"]),
                column("owner_id", "string", "code", values=["c1", "c5"]),
                join("x.repairs", "x.owners", ("owner_id", "owner_id")),
                OWNED_BY,
                owners=OWNERS,
            ),
            where("x.repairs", "owner_id", "c1"),
            True,
        ),
        # Another name of the same thing: who paid for a repair may be who owns the shop.
        (
            _shared(OWNER, PAYER, PAID_BY, OWNED_BY, owners=OWNERS),
            where("x.repairs", "payer_id", "a"),
            True,
        ),
        (
            _shared(OWNER, PAYER, PAID_BY, owners=OWNERS),
            where("x.repairs", "payer_id", "a"),
            False,
        ),
        # What is said of it is said of either.
        (
            _shared(OWNER, PAYER, PAID_BY, OWNED_BY, owners=OWNERS),
            where("x.owners", "tier", "gold").model_copy(update={"via": [PAID_BY.id]}),
            True,
        ),
        (
            _shared(OWNER, PAYER, PAID_BY, owners=OWNERS),
            where("x.owners", "tier", "gold").model_copy(update={"via": [PAID_BY.id]}),
            False,
        ),
    ],
)
def test_a_condition_on_what_the_registered_ones_say_too_does_not_say_which_there_are(
    known, kept, both
):
    done = MARCH.model_copy(update={"column": ColumnRef(table="x.repairs", column="done_on")})
    asked = spec([COUNT], [NAMED], period=done, filters=[kept])
    dated = known.table("x.repairs").columns[-1].type == "date"
    a, b, c = (date(2026, 1, d) if dated else "abc"[d - 1] for d in (1, 2, 3))
    rows = {
        "x.shops": [(*r, a if r[0] == "s1" else b) for r in ROWS["x.shops"]],
        "x.repairs": [(*r, a if r[0] == "r1" else c) for r in ROWS["x.repairs"]],
        "x.visits": [],
        "x.owners": [("a", "gold"), ("b", "gold"), ("c", "tin")],
    }
    if both:
        assert refused(asked, known).params == {"field": "dimensions[0].fill"}
        return
    held = {t.id: rows[t.id] for t in known.tables}
    assert answer(asked, held, known) == [("Alder", 1), ("Birch", 0), ("Cedar", 0), ("Dogwood", 0)]


def test_an_outer_condition_is_of_what_the_inner_breakdown_is_by():
    # The outer question keeps kinds by the name of an inner breakdown: of the repairs, or,
    # where the shops hold a kind too, of either.
    every = Dimension(table="over", column="d0", label="shop", fill=True)
    chains = [where("over", "d1", "chain")]
    asked = over({"dimensions": EACH_KIND}, [every], filters=chains)
    assert [r[0] for r in answer(asked)] == ["s1", "s2", "s3", "s4"]
    kinds = column("kind", "string", "code")
    shops = SHOPS.model_copy(update={"columns": [*SHOPS.columns, kinds]})
    known = snapshot([shops, REPAIRS, VISITS], KNOWN.joins)
    assert refused(asked, known).code == "plan.unplanned"


def _made(table_: str, value: str, **fields) -> tuple[Dimension, Condition]:
    """An inner breakdown by what it makes of a column, and the outer condition on it."""
    return Dimension(table=table_, label="made", **fields), where("over", "d1", value)


VISITED = RowsIn(table="x.visits", present=True, subject="x.shops")


@pytest.mark.parametrize(
    ("made", "counted"),
    [
        # Of the shops: the year one opened in, its bays' range, whether it was visited. A
        # shop that is not so is none of those asked for, never one at 0.
        (_made("x.shops", "2020-01-01", column="opened", time_grain="year"), None),
        (_made("x.shops", "1", column="bays", bins=[2]), None),
        (_made("x.repairs", "Y", rows_in=VISITED), None),
        # Of the repairs: which are counted, not which shops there are.
        (_made("x.repairs", "2026-03-01", column="done_on", time_grain="month"), "s1 s2"),
    ],
)
def test_an_outer_condition_on_what_an_inner_breakdown_makes_of_a_column_is_of_the_column(
    made, counted
):
    shops = SHOPS.model_copy(update={"columns": [*SHOPS.columns, column("bays", "int", "measure")]})
    known = snapshot([shops, REPAIRS, VISITS], KNOWN.joins)
    every = Dimension(table="over", column="d0", label="shop", fill=True)
    breakdown, condition = made
    asked = over({"dimensions": [shop(fill=False), breakdown]}, [every], filters=[condition])
    if counted is None:
        assert refused(asked, known).params == {"field": "dimensions[0].fill"}
        return
    rows = ROWS | {"x.shops": [(*r, n) for n, r in enumerate(ROWS["x.shops"])]}
    found = {r[0]: r[-2] for r in answer(asked, rows, known)}
    assert [s for s in ("s1", "s2", "s3", "s4") if found[s]] == counted.split()


def test_what_an_inner_query_calls_a_row_is_of_each_column_its_labels_read():
    def called(*branches: tuple[str, str, str]) -> Dimension:
        made = [LabelBranch(when=where(*b), label=b[2]) for b in branches]
        return Dimension(table="x.repairs", label="called", labels=Labels(branches=made))

    every = Dimension(table="over", column="d0", label="shop", fill=True)
    chain, north = ("x.repairs", "kind", "chain"), ("x.shops", "region", "north")

    def asked(label: str, *branches: tuple[str, str, str]) -> QuerySpec:
        inner = {"dimensions": [shop(fill=False), called(*branches)]}
        return over(inner, [every], filters=[where("over", "d1", label)])

    # A label of the repairs alone says which of them are counted: every shop is shown.
    assert [(r[0], r[-1]) for r in answer(asked("chain", chain))] == [
        ("s1", 30.0),
        ("s2", 0.0),
        ("s3", 0.0),
        ("s4", 0.0),
    ]
    # One the shop decides too, by whichever of its conditions, says which shops as well: which
    # of those of no repair would be called so is not known.
    for branches in ((chain, north), (north, chain)):
        assert refused(asked("north", *branches)).params == {"field": "dimensions[0].fill"}


def test_an_inner_query_asked_every_one_has_a_row_of_each():
    """Each registered shop is a row the question over them reads, one of no repair too, and
    the repairs of no registered shop stay in their own."""
    asked = over({"dimensions": [NAMED]})
    # Alder 40, Birch 5, Cedar and Dogwood 0, and 9 of no shop.
    assert answer(asked) == [(5, 54.0)]
    [said] = [n for n in compiled(asked).notes if n.code == "roster.every"]
    assert said.params == {"table": "shops", "breakdown": "shop"}
    # Not said of them: whom a figure counts.
    assert "over.population" not in {n.code for n in compiled(asked).notes}
    unasked = over({"dimensions": [shop("shop_name", "x.shops", fill=False)]})
    assert answer(unasked) == [(3, 54.0)]
    assert "over.population" in {n.code for n in compiled(unasked).notes}


def test_the_things_of_an_inner_query_are_held_to_its_own_question():
    """A plan reading them without their rule or the inner question's condition on them, or with
    neither question asking for them, is a bug: none would tell a shop at 0 from one left out."""
    north = where("x.shops", "region", "north")
    asked = over({"dimensions": [NAMED], "filters": [north]})
    bound = resolve(KNOWN, asked, today=T)
    assert bound.roster is None and bound.inner is not None and bound.inner.roster is not None
    plan = compiled(asked).plan
    check_plan(plan, bound)
    [things] = [n for n in walk(plan) if isinstance(n, Roster)]
    kept = [n for n in walk_own(things.every) if isinstance(n, Filter)]
    assert [f.scope for f in kept] == ["row", "rule"]
    for f in kept:
        with pytest.raises(PlanBug) as error:
            check_i10(_swapped(plan, f, f.input), bound)
        assert (error.value.code, error.value.params) == ("bug.roster", {"detail": "conditions"})
    unasked = replace(bound.inner, roster=None)
    for told in (replace(bound, inner=unasked), replace(bound, roster=things, inner=unasked)):
        with pytest.raises(PlanBug) as error:
            check_i10(plan, told)
        assert (error.value.code, error.value.params) == ("bug.roster", {"detail": "unasked"})


def test_every_one_not_planned_is_answered_by_a_later_path_never_asked_without():
    """Told that the shape is not planned, the writer could only leave the rest out, saying
    nothing: a later path answers what was asked. What can be written another way is."""
    from core.query.answer import _compiled

    def handed_on(asked: QuerySpec, knowledge=KNOWN) -> bool:
        made = _compiled(knowledge, asked, "", T)
        assert made.ready is None and made.refusal is not None
        return made.ended

    of_first = COUNT.model_copy(update={"label": "of it", "overall": Overall(within=[0])})
    kind = Dimension(table="x.repairs", column="kind", label="kind")
    assert handed_on(spec([COUNT], [NAMED, kind]))
    assert handed_on(spec([COUNT, of_first], [NAMED, REGION]))
    first = {"dimensions": EACH_KIND, "top": Top(n=1)}
    assert handed_on(over(first, [Dimension(table="over", column="d0", label="shop", fill=True)]))
    # The words of these say what to write in its place.
    for asked, knowledge in roster_refused():
        assert not handed_on(asked, knowledge)
    # A calendar's own figure within each bucket, and a list, whose rows are all it shows.
    by_day = DONE_ON.model_copy(update={"time_grain": "day"})
    each_day = spec([COUNT, of_first], [by_day, kind])
    for asked in (each_day, spec([], [NAMED])):
        assert refused(asked).code == "plan.unplanned"
        assert not handed_on(asked)


def test_a_project_asked_by_one_customer_s_people_is_left_to_a_path_scoping_them():
    """The shops' own customer is no condition of a question counted by the repairs' (each
    table's own share: scope.default_filter): another customer's shop was shown at 0."""
    ours = TermKnowledge(
        term="our shops",
        meaning="the shops of the north",
        refers=[TermRef(table="x.repairs", column="kind", values=["tyre"])],
        default_filter=True,
        source="t",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    known = KNOWN.model_copy(update={"terms": [ours]})
    error = refused(spec([COUNT], [NAMED]), known)
    assert (error.code, error.params) == ("plan.unplanned", {"field": "dimensions[0].fill"})
    unasked = spec([COUNT], [NAMED.model_copy(update={"fill": False})])
    assert answer(unasked, knowledge=known) == [("Alder", 2), ("Birch", 1), (None, 2)]
    # Any other term is a word of the project's.
    known.terms = [ours.model_copy(update={"default_filter": False})]
    assert len(answer(spec([COUNT], [NAMED]), knowledge=known)) == 5


def test_tables_read_as_one_are_left_to_another_path():
    # Each member of the family names its own things: the first one's are not all there are.
    asked = spec([COUNT], [NAMED])
    bound = resolve(KNOWN, asked, today=T)
    assert bound_roster(KNOWN, asked, bound.dimensions, []) == bound.roster
    combined = asked.model_copy(update={"combined": ["x.repairs"]})
    with pytest.raises(Unsupported) as error:
        bound_roster(KNOWN, combined, bound.dimensions, [])
    assert error.value.params == {"field": "dimensions[0].fill"}


def test_a_figure_of_every_row_stands_beside_every_registered_one_and_one_of_a_group_does_not():
    overall = COUNT.model_copy(update={"label": "all", "overall": Overall()})
    assert answer(spec([COUNT, overall], [NAMED])) == [
        ("Alder", 2, 5),
        ("Birch", 1, 5),
        ("Cedar", 0, 5),
        ("Dogwood", 0, 5),
        (None, 2, 5),
    ]
    # Within a region of no repair there is no such figure to stand beside its shops.
    within = COUNT.model_copy(update={"label": "of region", "overall": Overall(within=[1])})
    error = refused(spec([COUNT, within], [NAMED, REGION]))
    assert (error.code, error.params) == ("plan.unplanned", {"field": "measures[1].overall"})
    plain = [NAMED.model_copy(update={"fill": False}), REGION]
    assert answer(spec([COUNT, within], plain)) == [
        ("Alder", "north", 2, 3),
        ("Birch", "north", 1, 3),
        (None, None, 2, 2),
    ]


def test_a_figure_of_each_bucket_is_not_set_beside_a_calendar_s_empty_ones():
    """As within a region of no repair: a day of none holds no figure of the whole day."""
    kind = Dimension(table="x.repairs", column="kind", label="kind")
    by_day = DONE_ON.model_copy(update={"time_grain": "day"})
    of_day = COUNT.model_copy(update={"label": "of day", "overall": Overall(within=[0])})
    of_kind = COUNT.model_copy(update={"label": "of kind", "overall": Overall(within=[1])})
    error = refused(spec([COUNT, of_day], [by_day, kind]))
    assert (error.code, error.params) == ("plan.unplanned", {"field": "measures[1].overall"})
    # Kept within the kinds, every day of each kind has it.
    assert len(answer(spec([COUNT, of_kind], [by_day, kind]))) >= 31
    # A month beside its own dates has no calendar: each row there is one of repairs.
    month = DONE_ON.model_copy(update={"time_grain": "month", "label": "month", "fill": False})
    dates = DONE_ON.model_copy(update={"fill": False})
    of_month = of_day.model_copy(update={"label": "of month"})
    assert answer(spec([COUNT, of_month], [month, dates])) == [
        (date(2026, 3, 1), date(2026, 3, 2), 1, 5),
        (date(2026, 3, 1), date(2026, 3, 5), 1, 5),
        (date(2026, 3, 1), date(2026, 3, 9), 3, 5),
    ]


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
    # A key and the name shown beside it, each said to be the breakdown's.
    [named] = [n for n in walk(compiled(spec([COUNT], [shop()])).plan) if isinstance(n, Roster)]
    asked_for = frozenset({"dimensions[0].fill"})
    assert [(o.name, o.role, o.of, o.source) for o in named.every.outputs] == [
        ("d0", "dimension", None, asked_for),
        ("d0_name", "dimension_label", "d0", asked_for),
    ]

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


def test_a_plan_whose_registered_ones_are_not_the_ones_asked_is_a_bug_said_by_its_part():
    """Each part of roster.every is held apart: a plan breaking one is refused for it, and
    not by another that happens to fail with it."""
    asked = spec([COUNT, HOURS], [NAMED], filters=[where("x.shops", "region", "north")])
    bound = resolve(KNOWN, asked, today=T)
    plan = compiled(asked).plan
    [roster] = [n for n in walk(plan) if isinstance(n, Roster)]

    def broken(of=bound, **fields) -> dict:
        changed = _with(plan, lambda n: replace(n, **fields) if isinstance(n, Roster) else None)
        with pytest.raises(PlanBug) as error:
            check_i10(changed, of)
        assert error.value.code == "bug.roster"
        return error.value.params

    def every(drop=None, table=None):
        """The things, read without the conditions of one kind, or of another table."""

        def swap(node):
            if isinstance(node, Filter) and node.scope == drop:
                return _with(node.input, swap)
            return replace(node, table=table) if table and isinstance(node, Scan) else None

        return _with(roster.every, swap)

    # Nobody asked for them.
    assert broken(replace(bound, roster=None)) == {"detail": "unasked"}
    # The repairs' own rows read as the shops.
    [counted] = own_scans(roster.input)
    assert broken(every=every(table=counted.table)) == {"detail": "table"}
    # The bench its rule leaves out, or a shop of another region, shown at 0.
    assert broken(every=every(drop="rule")) == {"detail": "conditions"}
    assert broken(every=every(drop="row")) == {"detail": "conditions"}
    # A figure with nothing said of it for a shop of no repair, or one the groups do not hold.
    assert broken(figures=roster.figures[:1]) == {"detail": "figures"}
    more = replace(roster.figures[0], name="m9")
    assert broken(figures=(*roster.figures, more)) == {"detail": "figures"}
    # A count left empty that the question has as 0, or 0 where it is to be left empty.
    empty = tuple(replace(f, adds=False) for f in roster.figures)
    assert broken(blank=True, figures=empty) == {"detail": "blank"}
    left_empty = replace(bound, roster=replace(bound.roster, blank=frozenset({"x"})))
    assert broken(left_empty) == {"detail": "blank"}


def _with(node, swap):
    """`node` with each part `swap` gives another for in its place."""
    new = swap(node)
    if new is not None:
        return new
    child = getattr(node, "input", None)
    return node if child is None else replace(node, input=_with(child, swap))
