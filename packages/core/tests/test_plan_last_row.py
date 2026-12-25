"""A first or last value where several rows share the place it is read at (definition table
agg.first_last, plan/last_row.py): refused where the table's measured key says so, read as
before wherever a breakdown or a condition holds the rows to one of whom, or may."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Overall,
    QuerySpec,
    RowsIn,
    Top,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
# The depots a condition names, as the question says them.
NAMED = "D1, D2 창고"
STOCK = "wh.stock_day"
DEPOTS = "wh.depots"
REGIONS = "wh.regions"

# How many pallets each depot held at the end of each day: a row a day for each depot.
STOCK_DAY = table(
    STOCK,
    [
        column("on_day", "date", "time"),
        column("depot", "string", "identifier", label="창고", values=["D1", "D2", "D3"]),
        column("pallets", "int", "measure"),
        # Two depots of a zone, as its values say; how `nick` divides them nothing says.
        column("zone", "string", "code", values=["N", "S"]),
        column("nick", "string", "attribute"),
        column("read_on", "date", "time"),
    ],
    role="snapshot",
    key_columns=["on_day", "depot"],
    key_verified=True,
)
# Who the depots are: a name each, a region several share (its key counted so), an owner
# counted to repeat, a code of its own each, and a note nothing was measured of.
DEPOT = table(
    DEPOTS,
    [
        column("depot", "string", "identifier", values=["D1", "D2", "D3"]),
        column("depot_nm", "string", "attribute"),
        column("region_cd", "string", "code"),
        column("size", "string", "code", values=["L", "S"]),
        column("owner", "string", "attribute"),
        column("gate", "string", "attribute"),
        column("note", "string", "attribute"),
    ],
    role="dimension",
    key_columns=["depot"],
    key_verified=True,
    names={"depot": "depot_nm"},
    unique_sets=[["gate"]],
    counted_not_unique=[["owner"]],
)
REGION = table(
    REGIONS,
    [
        column("region_cd", "string", "identifier"),
        column("region_nm", "string", "attribute"),
    ],
    role="dimension",
    key_columns=["region_cd"],
    key_verified=True,
    names={"region_cd": "region_nm"},
)
TO_DEPOT = join(STOCK, DEPOTS, ("depot", "depot"))
TO_REGION = join(DEPOTS, REGIONS, ("region_cd", "region_cd"))
WAREHOUSE = snapshot([STOCK_DAY, DEPOT, REGION], [TO_DEPOT, TO_REGION])
ROWS = {
    STOCK: [
        (date(2026, 7, d), depot, held, zone, nick, date(2026, 7, d))
        for depot, zone, nick, days in (
            ("D1", "N", "one", ((1, 5), (2, 4))),
            ("D2", "S", "two", ((1, 7), (2, 9))),
            ("D3", "S", "three", ((1, 1), (2, 2))),
        )
        for d, held in days
    ],
    DEPOTS: [
        ("D1", "Alder", "E", "L", "Kim", "g1", "x"),
        ("D2", "Birch", "E", "S", "Kim", "g2", "y"),
        ("D3", "Cedar", "W", "S", "Lee", "g3", "z"),
    ],
    REGIONS: [("E", "East"), ("W", "West")],
}


def last(**asked) -> Measure:
    said = {"aggregation": "last", "column": "pallets", "by": "on_day", "label": "마지막 재고"}
    return Measure(table=STOCK, **{**said, **asked})


def shown(table_: str, column_: str, **asked) -> Dimension:
    return Dimension(table=table_, column=column_, label=column_, **asked)


def where(table_: str, column_: str, op: str, value) -> Condition:
    return Condition(table=table_, column=column_, op=op, value=value)


def asked(measure: Measure | None = None, **fields) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[measure or last()], **fields)


def answered(spec: QuerySpec, knowledge=WAREHOUSE, rows=ROWS) -> list[tuple]:
    compiled = compile_plan(knowledge, spec, today_is=T, question=NAMED)
    return sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(knowledge, rows), compiled.sql))


def refused(spec: QuerySpec, knowledge=WAREHOUSE) -> dict:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(knowledge, spec, today_is=T, question=NAMED)
    assert error.value.code == "measure.by_shared", error.value
    return error.value.params


def with_table(changed, knowledge=WAREHOUSE):
    """The knowledge with one of its tables as `changed` says."""
    tables = [changed if t.id == changed.id else t for t in knowledge.tables]
    return knowledge.model_copy(update={"tables": tables})


@pytest.mark.parametrize("aggregation", ["first", "last"])
def test_a_value_on_a_day_each_of_several_has_a_row_of_is_no_one_s(aggregation):
    """The newest day has a row of every depot: the value over all of them is one depot's."""
    told = refused(asked(last(aggregation=aggregation)))
    assert told == {
        "measure": "마지막 재고",
        "by": "on_day",
        "by_label": "on_day",
        "whom": "depot",
        "whom_label": "창고",
    }


@pytest.mark.parametrize(
    "by",
    [
        shown(STOCK, "zone"),  # its own column of fewer values than there are depots
        shown(DEPOTS, "size"),  # the depot's, of fewer values than there are depots
        shown(DEPOTS, "owner"),  # the depot's, counted to repeat
        shown(DEPOTS, "region_cd"),
        shown(REGIONS, "region_cd"),  # two joins away, several depots each
        shown(REGIONS, "region_nm"),
        shown(STOCK, "on_day"),  # the day itself: a row of every depot
        shown(STOCK, "on_day", time_grain="month"),
        shown(STOCK, "pallets", bins=[5.0]),
    ],
    ids=lambda d: f"{d.table}.{d.column}",
)
def test_a_breakdown_several_of_them_share_tells_them_apart_no_more(by):
    knowledge = with_table(
        DEPOT.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"values": ["E", "W"]}) if c.name == "region_cd" else c
                    for c in DEPOT.columns
                ]
            }
        )
    )
    assert refused(asked(dimensions=[by]), knowledge)["whom"] == "depot"


@pytest.mark.parametrize(
    "by, groups",
    [
        (shown(STOCK, "depot"), [("D1", "Alder", 4), ("D2", "Birch", 9), ("D3", "Cedar", 2)]),
        (shown(DEPOTS, "depot"), [("D1", "Alder", 4), ("D2", "Birch", 9), ("D3", "Cedar", 2)]),
        (shown(DEPOTS, "depot_nm"), [("Alder", 4), ("Birch", 9), ("Cedar", 2)]),
        (shown(DEPOTS, "gate"), [("g1", 4), ("g2", 9), ("g3", 2)]),
        # Nothing measured says that several depots share a note, or a nick: read as before.
        (shown(DEPOTS, "note"), [("x", 4), ("y", 9), ("z", 2)]),
        (shown(STOCK, "nick"), [("one", 4), ("three", 2), ("two", 9)]),
    ],
    ids=lambda d: f"{d.table}.{d.column}" if isinstance(d, Dimension) else "",
)
def test_a_breakdown_by_whom_the_rows_are_of_is_each_one_s_own(by, groups):
    assert answered(asked(dimensions=[by])) == groups


@pytest.mark.parametrize(
    "condition",
    [
        where(STOCK, "depot", "=", "D2"),
        where(STOCK, "depot", "in", ["D2"]),
        where(DEPOTS, "depot_nm", "=", "Birch"),
        where(DEPOTS, "depot_nm", "like", "Bir%"),
        where(STOCK, "nick", "=", "two"),
        ConditionTree(
            all_of=[where(STOCK, "depot", "=", "D2"), where(STOCK, "zone", "=", "S")],
        ),
    ],
    ids=str,
)
def test_a_condition_on_one_of_them_reads_its_own(condition):
    assert answered(asked(filters=[condition])) == [(9,)]
    if isinstance(condition, Condition):
        assert answered(asked(last(filters=[condition]))) == [(9,)]


@pytest.mark.parametrize(
    "condition",
    [
        where(STOCK, "depot", "in", ["D1", "D2"]),
        where(STOCK, "depot", "!=", "D1"),
        where(STOCK, "zone", "=", "S"),
        where(DEPOTS, "owner", "=", "Kim"),
        where(DEPOTS, "owner", "like", "K%"),
        where(STOCK, "pallets", ">", "3"),
        ConditionTree(
            any_of=[where(STOCK, "depot", "=", "D1"), where(STOCK, "depot", "=", "D2")],
        ),
    ],
    ids=str,
)
def test_a_condition_that_leaves_several_of_them_does_not(condition):
    refused(asked(filters=[condition]))
    # Nor beside a breakdown they share.
    refused(asked(filters=[condition], dimensions=[shown(STOCK, "zone")]))


def test_having_rows_elsewhere_tells_no_one_apart():
    visits = table(
        "wh.visits",
        [column("depot", "string", "identifier"), column("visited_on", "date", "time")],
    )
    knowledge = WAREHOUSE.model_copy(
        update={
            "tables": [*WAREHOUSE.tables, visits],
            "joins": [*WAREHOUSE.joins, join("wh.visits", DEPOTS, ("depot", "depot"))],
        }
    )
    visited = Dimension(table=STOCK, rows_in=RowsIn(table="wh.visits"), label="점검 여부")
    refused(asked(dimensions=[visited]), knowledge)


def test_a_label_of_each_row_tells_them_apart_only_by_what_it_reads():
    def labelled(condition: Condition) -> QuerySpec:
        labels = Labels(branches=[LabelBranch(when=condition, label="하나")], otherwise="나머지")
        return asked(dimensions=[Dimension(table=STOCK, labels=labels, label="구분")])

    refused(labelled(where(STOCK, "zone", "=", "S")))
    refused(labelled(where(STOCK, "pallets", ">", "3")))
    # By the depot itself: one of them, or the rest; not known to be several.
    compile_plan(WAREHOUSE, labelled(where(STOCK, "depot", "=", "D1")), today_is=T, question=NAMED)


def test_each_one_s_own_then_added_is_read():
    """What the refusal says to write: each depot's own last, then those added."""
    inner = InnerQuery(measures=[last()], dimensions=[shown(STOCK, "depot")])
    total = Measure(table="over", aggregation="sum", column="m0", label="전체 재고")
    assert answered(QuerySpec(answerable=True, over=inner, measures=[total])) == [(15.0,)]
    # An inner query of several depots a group is refused as an outer one is.
    zones = inner.model_copy(update={"dimensions": [shown(STOCK, "zone")]})
    refused(QuerySpec(answerable=True, over=zones, measures=[total]))


def test_a_figure_over_every_row_beside_each_one_s_own_is_no_one_s():
    over_all = last(label="전체", overall=Overall())
    spec = QuerySpec(
        answerable=True, measures=[last(), over_all], dimensions=[shown(STOCK, "depot")]
    )
    assert refused(spec)["measure"] == "전체"
    kept = over_all.model_copy(update={"overall": Overall(within=[0])})
    beside = spec.model_copy(
        update={
            "measures": [last(), kept],
            "dimensions": [shown(STOCK, "depot"), shown(STOCK, "zone")],
        }
    )
    assert answered(beside) == [
        ("D1", "Alder", "N", 4, 4),
        ("D2", "Birch", "S", 9, 9),
        ("D3", "Cedar", "S", 2, 2),
    ]


def test_the_rows_themselves_shown_are_each_one_s_own():
    """`top.rows` adds the key to the breakdown: each group is a row."""
    spec = asked(top=Top(n=2, rows=True), dimensions=[shown(STOCK, "zone")])
    rows = answered(spec)
    assert len(rows) == 2 and {r[0] for r in rows} <= {"N", "S"}


@pytest.mark.parametrize(
    "changed",
    [
        {"key_verified": False},  # stated, not counted
        {"key_columns": ["depot"]},  # its order is no part of the key: what shares it unsaid
        {"key_columns": ["on_day", "nick"], "unique_sets": [["on_day"]]},  # a row a day
        {"key_columns": ["on_day", "read_on"]},  # two times: which of them is not whom
        {"key_columns": ["on_day"]},
    ],
    ids=str,
)
def test_only_what_the_counted_key_says_is_refused(changed):
    knowledge = with_table(STOCK_DAY.model_copy(update=changed))
    [(value,)] = answered(asked(), knowledge)
    assert value in {4, 9, 2}


def test_a_key_of_one_whom_is_one_row_a_day():
    """A table of one depot only (its values, every one, are one): its days are its own."""
    one = STOCK_DAY.model_copy(
        update={
            "columns": [
                c.model_copy(update={"values": ["D1"]}) if c.name == "depot" else c
                for c in STOCK_DAY.columns
            ]
        }
    )
    rows = {**ROWS, STOCK: [r for r in ROWS[STOCK] if r[1] == "D1"]}
    assert answered(asked(), with_table(one), rows) == [(4,)]


def test_another_set_counted_unique_tells_them_apart():
    """The day and the nick are counted one a row: by nick each group has one row a day,
    whatever the values listed say of the depots."""
    columns = [
        c.model_copy(update={"values": ["one", "two"]}) if c.name == "nick" else c
        for c in STOCK_DAY.columns
    ]
    shared = STOCK_DAY.model_copy(update={"columns": columns})
    spec = asked(dimensions=[shown(STOCK, "nick")])
    refused(spec, with_table(shared))
    counted = shared.model_copy(update={"unique_sets": [["on_day", "nick"]]})
    assert answered(spec, with_table(counted)) == [("one", 4), ("three", 2), ("two", 9)]


def test_a_table_kept_apart_by_whom_is_of_several_and_by_the_day_of_times():
    """Partitioned by the depot, its depots are as many; by a day written as text beside the
    order, the day is a time of the row."""
    depot = column("depot", "string", "identifier", label="창고", partition_key=True)
    apart = STOCK_DAY.model_copy(
        update={"columns": [depot if c.name == "depot" else c for c in STOCK_DAY.columns]}
    )
    assert refused(asked(), with_table(apart))["whom"] == "depot"
    loaded_on = column("loaded_on", "string", "time", partition_key=True)
    dated = STOCK_DAY.model_copy(
        update={
            "columns": [*STOCK_DAY.columns, loaded_on],
            "key_columns": ["loaded_on", "on_day"],
            "temporal_partition_keys": ["loaded_on"],
            "latest_partition": {"loaded_on": "2026-07-02"},
        }
    )
    rows = {**ROWS, STOCK: [(*r, r[0].isoformat()) for r in ROWS[STOCK] if r[1] == "D1"]}
    assert answered(asked(), with_table(dated), rows) == [(4,)]


def test_a_key_of_two_takes_both_of_them():
    """A row a day for each depot and item: by the depot alone the newest day has a row of
    each item, by both one."""
    item = column("item", "string", "identifier", label="품목")
    stocked = STOCK_DAY.model_copy(
        update={
            "columns": [*STOCK_DAY.columns, item],
            "key_columns": ["on_day", "depot", "item"],
        }
    )
    knowledge = with_table(stocked)
    rows = {
        **ROWS,
        STOCK: [(*r, i) for r in ROWS[STOCK] for i in ("bolt", "nut")],
    }
    by_depot = asked(dimensions=[shown(STOCK, "depot")])
    assert refused(by_depot, knowledge)["whom"] == "item"
    assert refused(asked(dimensions=[shown(DEPOTS, "depot_nm")]), knowledge)["whom"] == "item"
    assert refused(asked(), knowledge)["whom_label"] == "창고, 품목"
    both = asked(dimensions=[shown(STOCK, "depot"), shown(STOCK, "item")])
    assert len(answered(both, knowledge, rows)) == 6


def test_a_name_of_the_table_s_own_is_whom():
    """A name of each depot in the counted table itself (names, as the profile measured)."""
    named = STOCK_DAY.model_copy(
        update={
            "names": {"depot": "nick"},
            "columns": [
                c.model_copy(update={"values": ["one", "two"]}) if c.name == "nick" else c
                for c in STOCK_DAY.columns
            ],
        }
    )
    spec = asked(dimensions=[shown(STOCK, "nick")])
    assert answered(spec, with_table(named)) == [("one", 4), ("three", 2), ("two", 9)]


def test_a_row_reached_one_to_one_is_its_own():
    """A second table of the depots, joined one to one, tells them apart by its own key."""
    site = table(
        "wh.sites",
        [column("site_id", "string", "identifier"), column("city", "string", "attribute")],
        role="dimension",
        key_columns=["site_id"],
        key_verified=True,
    )
    depot = DEPOT.model_copy(
        update={
            "columns": [
                c.model_copy(update={"name": "site_id"}) if c.name == "gate" else c
                for c in DEPOT.columns
            ],
            "unique_sets": [["site_id"]],
        }
    )
    to_site = join(DEPOTS, "wh.sites", ("site_id", "site_id"))
    spec = asked(dimensions=[shown("wh.sites", "site_id")])

    def knowing(cardinality):
        tables = [STOCK_DAY, depot, REGION, site]
        joins = [TO_DEPOT, to_site.model_copy(update={"cardinality": cardinality})]
        return snapshot(tables, joins)

    rows = {**ROWS, "wh.sites": [("g1", "a"), ("g2", "b"), ("g3", "c")]}
    assert answered(spec, knowing("1:1"), rows) == [("g1", 4), ("g2", 9), ("g3", 2)]
    refused(spec, knowing("N:1"))
