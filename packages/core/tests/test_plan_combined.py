"""plan/combined.py, part by part (definition table family.combined): the knowledge a combined read
is planned on, the scans that read the members, the SQL that reads their rows together,
and what the answer says. The answers themselves: test_family_partitions.py."""

import sys
from datetime import date
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from core.knowledge.model import JoinKnowledge
from core.query.notes import note
from core.query.plan.combined import (
    _cover,
    _kept_by,
    _reads_one_day,
    _rebuilt,
    _together,
    _union,
    combined_notes,
    combined_view,
    union_sources,
    with_members,
)
from core.query.plan.errors import PlanBug, ResolveError, Unsupported
from core.query.plan.nodes import NOT_SNAPSHOT, Filter, Newest, Pin, Scan, walk
from core.query.plan.render import Said
from core.query.plan.resolve_tables import bound_column, bound_table
from core.query.spec import ConditionTree, Dimension, Measure, OneRow

sys.path.insert(0, str(Path(__file__).parent))
from test_family_partitions import JP, KR, amount, knowing, orders, spec
from test_query_semantics import join, table


def test_the_members_together_cover_from_the_first_day_any_holds_to_the_newest():
    kr = orders(
        "orders_kr",
        latest_partition={"base_dt": "20260729"},
        earliest_partition={"base_dt": "20260102"},
        newest_date="2026-07-29",
        earliest_date="2026-01-02",
    )
    jp = orders(
        "orders_jp",
        latest_partition={"base_dt": "20260730"},
        earliest_partition={"base_dt": "20260101"},
        newest_date="2026-07-30",
        earliest_date="2026-01-01",
    )
    wide = _cover(kr, (kr, jp))
    assert wide.latest_partition == {"base_dt": "20260730"}
    assert wide.earliest_partition == {"base_dt": "20260101"}
    assert (wide.newest_date, wide.earliest_date) == ("2026-07-30", "2026-01-01")
    assert wide.id == KR and wide.columns == kr.columns
    # One member's first or newest not known: the rows together's is not either.
    unknown = jp.model_copy(update={"earliest_partition": {}, "newest_date": None})
    wide = _cover(kr, (kr, unknown))
    assert wide.earliest_partition == {} and wide.newest_date is None
    assert wide.earliest_date == "2026-01-01"
    assert _together(["b", "a"], max) == "b" and _together(["b", None], max) is None


def test_the_view_widens_each_combined_table_and_names_every_member_in_order():
    known = knowing(jp=orders("orders_jp", latest_partition={"base_dt": "20260730"}))
    view, members = combined_view(known, spec(amount(), combined=(KR, KR)))
    assert list(members) == [KR] and [t.id for t in members[KR]] == [JP, KR]
    assert view.table(KR).latest_partition == {"base_dt": "20260730"}
    assert view.table(JP) == known.table(JP)  # a member not asked combined is as it is
    assert view.tables[0].id == KR  # in their places
    untouched, none = combined_view(known, spec(amount(), combined=()))
    assert untouched is known and none == {}


def test_the_view_refuses_what_is_not_one_table_s_rows_in_parts():
    def refused(known, combined=(KR,), kind=Unsupported):
        with pytest.raises(kind) as error:
            combined_view(known, spec(amount(), combined=combined))
        return error.value

    error = refused(knowing(partitioned=()), kind=ResolveError)
    assert error.code == "family.not_partitioned" and error.params == {"table": KR}
    error = refused(knowing(), combined=(KR, JP))
    assert error.code == "plan.unplanned" and error.params == {"field": "combined"}
    other = orders("orders_jp")
    other.columns[3] = other.columns[3].model_copy(update={"excludes_rows_when": None})
    error = refused(knowing(jp=other))
    assert error.code == "family.columns_differ"
    assert error.params == {"table": KR, "others": JP}
    error = refused(knowing(jp=orders("orders_jp", source_id="s2")))
    assert error.code == "across.sources" and error.params == {"tables": f"{JP}, {KR}"}
    users = ("user_id", "user_id")
    for differ in (
        join(JP, "dw.users", ("status", "user_id")),
        join(JP, "dw.users", users).model_copy(update={"parent_conditions": [("country", "JP")]}),
        join(JP, "dw.users", users).model_copy(update={"aligned_on": ("base_dt", "base_dt")}),
        JoinKnowledge(
            id="x", child_table=JP, parent_table="dw.others", pairs=[users],
            cardinality="N:1", inner_safe=True,
        ),
    ):  # fmt: skip
        from core.query.plan import compile_plan

        known = knowing(joins=[join(KR, "dw.users", users), differ])
        # Unused relationships do not invalidate a count/sum of the source rows.
        combined_view(known, spec(amount()))
        with pytest.raises(Unsupported) as failed:
            compile_plan(
                known,
                spec(
                    amount(),
                    dimensions=[
                        Dimension(table="dw.users", column="country", label="country"),
                    ],
                ),
            )
        error = failed.value
        assert error.code == "family.joins_differ", differ
        assert error.params["table"] == KR and error.params["others"] == JP
    combined_view(
        knowing(joins=[join(JP, "dw.zeta", users), join(KR, "dw.alpha", users)]), spec(amount())
    )


def _scan(known, table_id=KR, days=NOT_SNAPSHOT):
    return Scan(table=bound_table(known.table(table_id)), days=days)


def test_each_scan_of_a_combined_table_reads_its_members_wherever_it_is():
    known = knowing()
    members = {KR: (known.table(JP), known.table(KR))}
    plan = Filter(input=_scan(known), predicate=_pin(known), scope="partition")
    built = with_members(plan, members)
    assert isinstance(built, Filter) and isinstance(built.input, Scan)
    assert [m.id for m in built.input.members] == [JP]
    assert built.input.source == frozenset({"combined"})
    assert _rebuilt(plan, {}) == plan  # nothing combined: the same plan
    # Each scan of it in the parts of a drill-across too, a scan of another table as it was.
    users = Measure(table="dw.users", aggregation="count", label="u")
    jp = (bound_table(known.table(JP)),)
    across = _rebuilt(_planned(spec(amount(), users, combined=()), known), {KR: jp})
    scans = {n.table.id: n.members for n in walk(across) if isinstance(n, Scan)}
    assert scans == {KR: jp, "dw.users": ()}


def _pin(known, table_id=KR):
    t = known.table(table_id)
    return Pin(bound_table(t), ((bound_column(t, "base_dt"), "20260729"),))


def _planned(question, known):
    """The plan compile_plan makes of `question`, read alone (nothing combined)."""
    from core.query.plan import compile_plan

    return compile_plan(known, question, today_is=date(2026, 9, 27)).plan


def test_a_plan_reading_a_combined_table_otherwise_than_by_its_scan_is_not_planned():
    items = table(
        "dw.items",
        [
            {"name": "user_id", "type": "string", "role": "identifier"},
            {"name": "qty", "type": "double", "role": "measure"},
        ],
    )
    pair = ("user_id", "user_id")

    def beside_items(known):
        joins = [*known.joins, join("dw.items", JP, pair), join("dw.items", KR, pair)]
        return known.model_copy(update={"tables": [*known.tables, items], "joins": joins})

    known = beside_items(knowing())

    def unplanned(plan, known=known):
        with pytest.raises(Unsupported) as error:
            with_members(plan, {KR: (known.table(JP), known.table(KR))})
        assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})

    unplanned(_scan(known, JP))  # no scan of it
    period = {"period": spec(amount()).period}
    del period
    beside = spec(amount(), amount(JP), combined=())
    unplanned(_planned(beside, known))  # another member's scan beside it
    # As a parent, orders kept in one table: of those in a partition for each day an item is
    # not joined to its own day's (definition table join.snapshot_day).
    undated = {"temporal_partition_keys": [], "latest_partition": {}, "key_columns": ["amt"]}
    whole = beside_items(knowing(orders("orders_kr", **undated), orders("orders_jp", **undated)))
    qty = Measure(table="dw.items", aggregation="sum", column="qty", label="q")
    by_jp = Dimension(table=JP, column="status", label="s")
    parent = _planned(spec(qty, combined=(), dimensions=[by_jp]), whole)
    unplanned(parent, whole)  # a member as parent
    by_kr = Dimension(table=KR, column="status", label="s")
    both = spec(amount(), qty, combined=(), dimensions=[by_kr])
    unplanned(_planned(both, whole), whole)  # its own scan, and it as a join's parent


def test_a_row_kept_of_each_thing_is_not_planned_where_members_are_read_together():
    # Which row of a thing is the one would be told among one member's rows, or every one's.
    from core.query.plan import compile_plan

    undated = {"temporal_partition_keys": [], "latest_partition": {}, "key_columns": ["amt"]}
    known = knowing(orders("orders_kr", **undated), orders("orders_jp", **undated))

    def compiled(*filters, combined=(KR,)):
        question = spec(amount(), combined=combined, filters=list(filters))
        return compile_plan(known, question, today_is=date(2026, 9, 27))

    assert compiled()
    own = OneRow(table=KR, each=["user_id"], by="ordered_on")
    of_parent = OneRow(table="dw.users", each=["country"], by="signup_on")
    for one in (ConditionTree(one_row=own), ConditionTree(one_row=of_parent)):
        assert compiled(one, combined=())
        with pytest.raises(Unsupported) as error:
            compiled(one)
        assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})


def test_a_newest_day_of_members_whose_newest_differ_is_refused():
    known = knowing(jp=orders("orders_jp", latest_partition={"base_dt": "20260728"}))
    members = {KR: (known.table(JP), known.table(KR))}
    pinned = Filter(input=_scan(known), predicate=_pin(known), scope="partition")
    with pytest.raises(Unsupported) as error:
        with_members(pinned, members)
    assert error.value.code == "family.newest_differs"
    assert error.value.params == {"table": KR, "others": JP}
    assert with_members(_scan(known), members).members  # no day read: combined
    # Their newest the same: the pin is every member's.
    same = knowing()
    assert with_members(pinned, {KR: (same.table(JP), same.table(KR))}).input.members
    nodes = list(walk(pinned))
    assert _reads_one_day(nodes, bound_table(known.table(KR)))
    assert not _reads_one_day(nodes, bound_table(known.table(JP)))
    assert not _reads_one_day([_scan(known)], bound_table(known.table(KR)))


def test_a_snapshot_family_whose_newest_differ_is_refused_any_day():
    def daily(name, newest):
        return orders(name, role="snapshot", latest_partition={"base_dt": newest})

    kr, jp = daily("daily_kr", "20260729"), daily("daily_jp", "20260728")
    scan = Scan(table=bound_table(kr), days=Newest())
    assert _reads_one_day([scan], scan.table)
    with pytest.raises(Unsupported) as error:
        with_members(scan, {kr.id: (jp, kr)})
    assert error.value.code == "family.newest_differs"


def test_only_the_conditions_on_its_own_partition_keys_are_read_in_each_branch():
    select = sqlglot.parse_one(
        "SELECT 1 FROM x AS t0 WHERE t0.base_dt = '1' AND t0.amt > 2 AND t1.base_dt = '3' "
        "AND (t0.base_dt >= '0' OR t0.base_dt IS NULL) AND 1 = 1",
        read="trino",
    )
    kept = _kept_by(select, "t0", {"base_dt"})
    assert [k.sql() for k in kept] == ["base_dt = '1'", "base_dt >= '0' OR base_dt IS NULL"]
    one = sqlglot.parse_one("SELECT 1 FROM x AS t0 WHERE t0.base_dt = '1'", read="trino")
    assert [k.sql() for k in _kept_by(one, "t0", {"base_dt"})] == ["base_dt = '1'"]
    assert _kept_by(sqlglot.parse_one("SELECT 1 FROM x AS t0"), "t0", {"base_dt"}) == []
    # The original condition is left where it was, qualified.
    assert "t0.base_dt = '1'" in one.sql()


def _combined_scan():
    known = knowing()
    return with_members(_scan(known), {KR: (known.table(JP), known.table(KR))})


def test_the_union_reads_every_member_s_columns_in_the_table_s_order():
    scan = _combined_scan()
    kept = [sqlglot.parse_one("base_dt = '1'")]
    union = _union(scan, kept)
    assert isinstance(union, exp.Union) and not union.args.get("distinct")
    sql = union.sql(dialect="trino")
    columns = '"base_dt", "ordered_on", "user_id", "status", "amt", "channel"'
    assert sql == (
        f'SELECT {columns} FROM "dw"."orders_kr" WHERE base_dt = \'1\' UNION ALL '
        f'SELECT {columns} FROM "dw"."orders_jp" WHERE base_dt = \'1\''
    )
    assert "WHERE" not in _union(scan, []).sql()


def test_a_read_of_the_table_becomes_the_union_under_its_alias_wherever_it_is():
    scan = _combined_scan()
    tree = sqlglot.parse_one(
        'SELECT 1 FROM "dw"."orders_kr" AS t0 LEFT JOIN "dw"."orders_kr" AS t1 ON 1 = 1 '
        "WHERE t0.base_dt = '1' AND t1.base_dt = '2' AND EXISTS (SELECT 1 FROM dw.orders_kr)",
        read="trino",
    )
    read = union_sources(tree, scan)
    assert read == {JP}
    sql = tree.sql(dialect="trino")
    assert sql.count("UNION ALL") == 3 and ") AS t0 LEFT JOIN (" in sql and ") AS t1 ON" in sql
    assert ") AS orders_kr)" in sql  # unaliased: under its own name
    # The FROM's table reads its conditions in each branch; a join's side, none of its own.
    from_union = tree.args["from_"].this.this
    assert from_union.sql().count("base_dt = '1'") == 2
    joined = tree.args["joins"][0].this.this
    assert "WHERE" not in joined.sql()
    # A plan of no combined scan changes nothing.
    other = sqlglot.parse_one('SELECT 1 FROM "dw"."orders_kr" AS t0', read="trino")
    assert union_sources(other, _scan(knowing())) == frozenset()
    assert "UNION" not in other.sql()


def test_each_table_read_combined_is_said_once_with_its_members_and_their_newest_days():
    known = knowing(jp=orders("orders_jp", latest_partition={"base_dt": "20260728"}))
    members = {KR: (known.table(JP), known.table(KR))}
    scan = with_members(_scan(known), members)
    said = Said()
    combined_notes(scan, said, known)
    combined_notes(scan, said, known)
    assert said.notes == [
        note("table.combined", n=2, tables="orders_kr, orders_jp"),
        note("table.combined_days", days="orders_kr 2026-07-29, orders_jp 2026-07-28"),
    ]
    assert said.noted == {id(scan)}
    # Two scans of it in one plan: said once, each noted.
    other = with_members(_scan(known), members)
    pair = Said()
    combined_notes(Filter(input=other, predicate=_pin(known), scope="partition"), pair, known)
    assert len(pair.notes) == 2 and id(other) in pair.noted
    same = Said()
    combined_notes(with_members(_scan(knowing()), {KR: members[KR]}), same, knowing())
    assert [n.code for n in same.notes] == ["table.combined"]
    none = Said()
    combined_notes(_scan(known), none, known)
    assert none.notes == [] and none.noted == set()


def test_a_scan_of_members_is_the_table_s_others_each_once_and_said():
    known = knowing()
    kr, jp = bound_table(known.table(KR)), bound_table(known.table(JP))
    for members in ((kr,), (jp, jp)):
        with pytest.raises(PlanBug):
            Scan(table=kr, days=NOT_SNAPSHOT, members=members)
    from core.query.plan.check import changes_meaning

    assert changes_meaning(Scan(table=kr, days=NOT_SNAPSHOT, members=(jp,)))
    assert not changes_meaning(Scan(table=kr, days=NOT_SNAPSHOT))


def test_a_combined_scan_not_said_is_a_plan_bug():
    from core.query.plan.check import check_i12

    scan = _combined_scan()
    with pytest.raises(PlanBug, match=r"bug\.note"):
        check_i12(scan, set())
    check_i12(scan, {id(scan)})
