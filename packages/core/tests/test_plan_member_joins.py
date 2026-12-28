"""Regional joins keep their own parent even when keys collide across regions."""

import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.knowledge.model import ColumnKnowledge
from core.knowledge.sql import TableRules
from core.query.firewall import DataScope, visible
from core.query.join_contract import JoinVerification, signature
from core.query.plan import compile_plan
from core.query.plan.bound import BoundPredicate
from core.query.plan.combined import with_members
from core.query.plan.errors import PlanBug, ResolveError, Unsupported
from core.query.plan.nodes import NOT_SNAPSHOT, Filter, JoinN1, Scan
from core.query.plan.resolve_tables import _bound_join, bound_column, bound_table
from core.query.spec import ColumnRef, Dimension, Period

sys.path.insert(0, str(Path(__file__).parent))
from test_family_partitions import (
    JP,
    KR,
    MEASURED,
    USERS,
    amount,
    knowing,
    spec,
)
from test_query_semantics import _ran, join, loaded


def regional(*, approved=True, missing=False, marker=False):
    columns = [
        *USERS.columns,
        ColumnKnowledge(name="kind", type="string", role="attribute"),
        ColumnKnowledge(name="category", type="string", role="attribute"),
    ]
    kr = USERS.model_copy(update={"id": "dw.users_kr", "name": "users_kr", "columns": columns})
    jp = kr.model_copy(deep=True, update={"id": "dw.users_jp", "name": "users_jp"})
    joins = [join(KR, kr.id, ("user_id", "user_id"))]
    if not missing:
        joins.append(join(JP, jp.id, ("user_id", "user_id")))
    known = knowing(joins=joins)
    children = [
        known.table(id).model_copy(
            update={
                "key_columns": ["base_dt", "order_id"],
                "columns": [
                    *known.table(id).columns,
                    ColumnKnowledge(name="order_id", type="string", role="identifier"),
                    *(
                        [ColumnKnowledge(name="__KNORIA_MEMBER", type="string", role="attribute")]
                        if marker
                        else []
                    ),
                ],
            }
        )
        for id in (KR, JP)
    ]
    return known.model_copy(
        update={
            "tables": [*children, kr, jp],
            "partitioned_families": [
                MEASURED.model_copy(update={"key": "order_id"}),
                *(
                    [
                        MEASURED.model_copy(
                            update={"members": [kr.id, jp.id], "held": {kr.id: 30, jp.id: 30}}
                        )
                    ]
                    if approved
                    else []
                ),
            ],
        }
    )


@pytest.mark.parametrize("marker", [False, True])
def test_approved_regional_parents_are_joined_before_the_results_are_combined(marker):
    known = regional(marker=marker)
    question = spec(
        amount(),
        dimensions=[
            Dimension(table="dw.users_kr", column="country", label="country"),
        ],
    )
    plan = compile_plan(known, question, today_is=date(2026, 9, 27))
    extra = ("real value",) if marker else ()
    rows = {
        KR: [("20260729", date(2026, 7, 29), "shared-key", "OK", 10.0, "web", "order-kr", *extra)],
        JP: [("20260729", date(2026, 7, 29), "shared-key", "OK", 20.0, "web", "order-jp", *extra)],
        "dw.users_kr": [("shared-key", "KR", date(2026, 1, 1), "a", "b")],
        "dw.users_jp": [("shared-key", "JP", date(2026, 1, 1), "a", "b")],
    }
    with loaded(known, rows) as database:
        assert sorted(_ran(database, plan.sql)) == [("JP", 20.0), ("KR", 10.0)]
    assert "users_kr" in plan.sql and "users_jp" in plan.sql
    if marker:
        assert "__knoria_member_" in plan.sql


@pytest.mark.parametrize("args", [{"approved": False}, {"missing": True}])
def test_an_unapproved_or_missing_parent_correspondence_is_not_inferred(args):
    with pytest.raises(Unsupported) as error:
        compile_plan(
            regional(**args),
            spec(
                amount(),
                dimensions=[
                    Dimension(table="dw.users_kr", column="country", label="country"),
                ],
            ),
        )
    assert error.value.code == "family.joins_differ"


@pytest.mark.parametrize("change", ["ambiguous", "not_unique", "source", "shape", "latest"])
def test_each_counterpart_must_retain_the_used_join_contract(change):
    known = regional()
    other = known.joins[1]
    if change == "ambiguous":
        known.joins.append(other.model_copy(update={"id": "duplicate"}))
    elif change == "not_unique":
        known.joins[1] = other.model_copy(update={"parent_unique": False})
    else:
        parent = known.table("dw.users_jp")
        if change == "source":
            parent.source_id = "another-source"
        elif change == "shape":
            parent.columns[1] = parent.columns[1].model_copy(
                update={"excludes_rows_when": "hidden", "exclusion_scope": "row"}
            )
        else:
            parent.latest_partition = {"kind": "new"}
    with pytest.raises(Unsupported) as error:
        compile_plan(
            known,
            spec(
                amount(),
                dimensions=[
                    Dimension(table="dw.users_kr", column="country", label="country"),
                ],
            ),
        )
    if change == "source":
        assert (error.value.code, error.value.params) == (
            "across.sources",
            {"tables": f"{KR}, dw.users_jp"},
        )
    else:
        assert (error.value.code, error.value.params) == (
            "family.joins_differ",
            {"table": KR, "others": JP, "parent": "dw.users_kr"},
        )


def test_member_parent_ir_cannot_have_missing_duplicate_or_mutable_mappings():
    known = regional()
    base, member = bound_table(known.table(KR)), bound_table(known.table(JP))
    parent, counterpart = (
        bound_table(known.table("dw.users_kr")),
        bound_table(known.table("dw.users_jp")),
    )
    pair = (parent, (counterpart,))
    for members, parents in [
        ((member,), [pair]),
        ((), (pair,)),
        ((member,), (pair, pair)),
        ((member,), ((parent, ()),)),
    ]:
        with pytest.raises(PlanBug):
            Scan(table=base, days=NOT_SNAPSHOT, members=members, member_parents=parents)


def test_an_extra_join_that_excludes_rows_is_not_treated_as_unused():
    known = knowing(joins=[join(JP, "dw.users", ("user_id", "user_id"))])
    compile_plan(known, spec(amount()))  # no implicit rule: this join is not used
    known = known.model_copy(deep=True)
    parent = known.table("dw.users")
    parent.columns[1] = parent.columns[1].model_copy(
        update={"excludes_rows_when": "JP", "exclusion_scope": "entity"}
    )
    with pytest.raises(Unsupported):
        compile_plan(known, spec(amount()))


@pytest.mark.parametrize(
    "hidden", [("dw.users_kr",), ("dw.users_jp",), ("dw.users_kr", "dw.users_jp")]
)
def test_a_private_parent_row_policy_requires_a_separately_proved_branch_plan(hidden):
    known = regional()
    rules = {}
    for id in ("dw.users_kr", "dw.users_jp"):
        parent = known.table(id)
        parent.columns[1] = parent.columns[1].model_copy(
            update={"excludes_rows_when": "internal", "exclusion_scope": "row"}
        )
        rules[id] = TableRules(own=((parent.columns[1], id in hidden),))
    # A scoped snapshot keeps private policies independently of its visible catalog.
    known._row_rules = rules
    with pytest.raises(Unsupported) as error:
        compile_plan(
            known,
            spec(
                amount(),
                dimensions=[Dimension(table="dw.users_kr", column="country", label="country")],
            ),
        )
    assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})


def test_identical_shared_parent_exclusions_are_applied_to_every_member():
    known = knowing(
        joins=[
            join(KR, "dw.users", ("user_id", "user_id")),
            join(JP, "dw.users", ("user_id", "user_id")),
        ]
    ).model_copy(deep=True)
    parent = known.table("dw.users")
    parent.columns[1] = parent.columns[1].model_copy(
        update={"excludes_rows_when": "internal", "exclusion_scope": "entity"}
    )
    plan = compile_plan(known, spec(amount()), today_is=date(2026, 9, 27))
    rows = {
        KR: [("20260729", date(2026, 7, 29), "external", "OK", 10.0, "web")],
        JP: [("20260729", date(2026, 7, 29), "internal", "OK", 1000.0, "web")],
        "dw.users": [
            ("external", "external", date(2026, 1, 1)),
            ("internal", "internal", date(2026, 1, 1)),
        ],
    }
    with loaded(known, rows) as database:
        assert _ran(database, plan.sql) == [(10.0,)]


def test_different_inherited_policies_are_not_a_shared_population_policy():
    known = regional()
    for id, excluded in [("dw.users_kr", "test"), ("dw.users_jp", "staff")]:
        parent = known.table(id)
        parent.columns[1] = parent.columns[1].model_copy(
            update={"excludes_rows_when": excluded, "exclusion_scope": "entity"}
        )
    with pytest.raises(Unsupported) as error:
        compile_plan(known, spec(amount()))
    assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})


def test_a_parent_reference_outside_a_direct_join_needs_its_own_combined_plan():
    known = regional()
    original = _bound_join(known, known.joins[0])
    predicate = BoundPredicate(
        column=replace(bound_column(known.table("dw.users_kr"), "country"), via=(original,)),
        op="=",
        values=("KR",),
    )
    planned = Filter(
        input=Scan(table=bound_table(known.table(KR)), days=NOT_SNAPSHOT),
        predicate=predicate,
        scope="row",
    )
    with pytest.raises(Unsupported) as error:
        with_members(planned, {KR: (known.table(KR), known.table(JP))}, known)
    assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})


@pytest.mark.parametrize("same_parent", [False, True])
def test_every_used_path_must_agree_on_a_single_parent_counterpart(same_parent):
    known = regional()
    second = join(KR, "dw.users_kr", ("status", "user_id")).model_copy(update={"id": "second"})
    other = join(JP, "dw.users_jp" if same_parent else "dw.users_kr", ("status", "user_id"))
    known.joins.extend([second, other])
    planned = JoinN1(
        input=JoinN1(
            input=Scan(table=bound_table(known.table(KR)), days=NOT_SNAPSHOT),
            via=(_bound_join(known, known.joins[0]),),
        ),
        via=(_bound_join(known, second),),
    )
    members = {KR: (known.table(KR), known.table(JP))}
    if same_parent:
        result = with_members(planned, members, known)
        assert result.input.input.member_parents[0][1][0].id == "dw.users_jp"
    else:
        with pytest.raises(Unsupported) as error:
            with_members(planned, members, known)
        assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})


@pytest.mark.parametrize("hide", ["table", "column"])
def test_shared_private_parent_policies_still_filter_every_region(hide):
    known = knowing(
        joins=[
            join(KR, "dw.users", ("user_id", "user_id")),
            join(JP, "dw.users", ("user_id", "user_id")),
        ]
    ).model_copy(deep=True)
    parent = known.table("dw.users")
    parent.columns[1].excludes_rows_when = "internal"
    parent.columns[1].exclusion_scope = "entity"
    scope = (
        DataScope(tables=frozenset({KR, JP}))
        if hide == "table"
        else DataScope(denied_columns=frozenset({"dw.users.country"}))
    )
    scoped = visible(known, scope)
    plan = compile_plan(scoped, spec(amount()), today_is=date(2026, 9, 27))
    assert "users" not in plan.checked_sql and "country" not in plan.checked_sql
    rows = {
        KR: [("20260729", date(2026, 7, 29), "external", "OK", 10.0, "web")],
        JP: [("20260729", date(2026, 7, 29), "internal", "OK", 1000.0, "web")],
        "dw.users": [
            ("external", "external", date(2026, 1, 1)),
            ("internal", "internal", date(2026, 1, 1)),
        ],
    }
    with loaded(known, rows) as database:
        assert _ran(database, plan.sql) == [(10.0,)]
    assert scoped.table(KR).id == KR  # the reader's snapshot was not expanded in place
    assert ("country" in {c.name for t in scoped.tables for c in t.columns}) is False

    # The two policies still have the same comparison and markings, but the other
    # region's join is no longer N:1. It must fail without naming the hidden source.
    scoped._row_rules[JP].inherited[0].join.parent_unique = False
    with pytest.raises(Unsupported) as error:
        compile_plan(scoped, spec(amount()))
    assert (error.value.code, error.value.params) == ("plan.unplanned", {"field": "combined"})
    assert "users" not in str(error.value) and "country" not in str(error.value)


def regional_by_day(kr_newest, jp_newest, *, kr_then="20260703", jp_then="20260703"):
    """The orders of two regions, and each region's users as they are on each day, joined by day:
    checked to 07-03, when each register's newest day was `*_then` (not known if None), the newest
    it holds now `*_newest`."""
    known = regional()
    day = ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True)

    def users(id_, newest):
        of = known.table(id_)
        return of.model_copy(
            update={
                "role": "snapshot",
                "columns": [day, *of.columns],
                "temporal_partition_keys": ["base_dt"],
                "latest_partition": {"base_dt": newest},
                "key_columns": ["base_dt", "user_id"],
            }
        )

    def checked(of, then):
        return of.model_copy(
            update={
                "aligned_on": ("base_dt", "base_dt"),
                "verification": JoinVerification(
                    project_id=known.project_id,
                    source_id="s",
                    signature=signature(of.pairs, []),
                    measured_at=datetime(2026, 7, 4, tzinfo=UTC),
                    parent_partition={"base_dt": then} if then else {},
                    aligned_days=["20260701", "20260702", "20260703"],
                ),
            }
        )

    orders = [
        known.table(i).model_copy(update={"latest_partition": {"base_dt": "20260705"}})
        for i in (KR, JP)
    ]
    tables = [*orders, users("dw.users_kr", kr_newest), users("dw.users_jp", jp_newest)]
    joins = [checked(known.joins[0], kr_then), checked(known.joins[1], jp_then)]
    return known.model_copy(update={"tables": tables, "joins": joins})


DAILY_ORDERS = {
    KR: [(f"2026070{d}", date(2026, 7, d), "u", "OK", 1.0, "web", f"k{d}") for d in range(1, 6)],
    JP: [(f"2026070{d}", date(2026, 7, d), "u", "OK", 10.0, "web", f"j{d}") for d in range(1, 6)],
    # Each region's own user of that id: on the last two days, in another country.
    "dw.users_kr": [
        (f"2026070{d}", "u", "KR" if d < 4 else "US", date(2026, 1, 1), "a", "b")
        for d in range(1, 6)
    ],
    "dw.users_jp": [
        (f"2026070{d}", "u", "JP" if d < 4 else "US", date(2026, 1, 1), "a", "b")
        for d in range(1, 6)
    ],
}


def by_country(end):
    ordered = ColumnRef(table=KR, column="base_dt")
    return spec(
        amount(),
        dimensions=[Dimension(table="dw.users_kr", column="country", label="country")],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, end), column=ordered),
    )


@pytest.mark.parametrize(
    ("known", "until"),
    [
        pytest.param(regional_by_day("20260705", "20260705"), 5, id="both"),
        pytest.param(regional_by_day("20260705", "20260704"), 4, id="the other later"),
        pytest.param(regional_by_day("20260704", "20260705"), 4, id="the one named later"),
        pytest.param(
            regional_by_day("20260705", "20260705", jp_then="20260704"), 3, id="the other not known"
        ),
        pytest.param(
            regional_by_day("20260705", "20260705", kr_then=None), 3, id="the one named not known"
        ),
    ],
)
def test_the_days_since_are_read_as_far_as_every_region_s_relationship_holds(known, until):
    """Each region's relationship holds until its own register's newest day since: one behind the
    others takes no day from a question of the days all of them hold."""
    answers = {
        3: [("JP", 30.0), ("KR", 3.0)],
        4: [("JP", 30.0), ("KR", 3.0), ("US", 11.0)],
        5: [("JP", 30.0), ("KR", 3.0), ("US", 22.0)],
    }
    for end, expected in answers.items():
        if end <= until:
            plan = compile_plan(known, by_country(end), today_is=date(2026, 7, 6))
            with loaded(known, DAILY_ORDERS) as database:
                assert sorted(_ran(database, plan.sql)) == expected, end
            continue
        with pytest.raises(ResolveError) as refused:
            compile_plan(known, by_country(end), today_is=date(2026, 7, 6))
        assert refused.value.code == "join.unverified_scope", end
