"""A count is never tied to another table's rows through another subject's column, whoever
asks the tie (rows elsewhere, a date picked per subject for a window, periods of a subject)
and whichever table the tie is on: phase 1 refuses it, coded as the plan refuses it. And a
date picked among the counted rows' own table with no subject to pick it per is refused: it
would be one date for every row (a grouped query, a window anchored at the first payment of
the table). Synthetic knowledge (test_tie_counted_subject's club)."""

import pytest
from test_query_semantics import column, join, snapshot, table
from test_tie_counted_subject import MASTERS, REGIONS, VISITS, _members

from knoria_core.knowledge.model import SharedAxis
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.spec import ColumnRef, During, Measure, QuerySpec, Window

BY_REGION = [
    join("club.visits", "club.regions", ("region_cd", "region_cd")),
    join("club.masters", "club.regions", ("home_region_cd", "region_cd")),
]


def _visits(**fields) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="club.visits", column="member_id", aggregation="count_distinct",
                label="방문 회원 수",
            )
        ],
        **fields,
    )  # fmt: skip


def _phase1_code(known, spec) -> str:
    with pytest.raises(CompileError) as refused:
        compile_spec(known, spec)
    return str(refused.value).split("]")[0].lstrip("[")


def test_a_window_s_date_picked_per_member_is_not_tied_through_a_region_code():
    known = snapshot([VISITS, MASTERS, REGIONS], BY_REGION)
    spec = _visits(
        windows=[
            Window(
                column=ColumnRef(table="club.visits", column="visit_dt"),
                anchor=ColumnRef(table="club.masters", column="first_visit_dt"),
                anchor_pick="earliest",
                start_days=0,
                end_days=7,
            )
        ]
    )
    assert _phase1_code(known, spec) == "point.tie"
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "point.tie"


def test_periods_of_a_member_are_not_tied_through_a_region_code():
    campaigns = table(
        "club.campaigns",
        [
            column("campaign_id", "string", "identifier"),
            column("region_cd", "string", "code"),
            column("start_dt", "date", "time"),
            column("end_dt", "date", "time"),
        ],
        role="dimension",
        grain_columns=["campaign_id"],
        key_columns=["campaign_id"],
        key_verified=True,
    )
    known = snapshot(
        [VISITS, campaigns, REGIONS],
        [
            join("club.visits", "club.regions", ("region_cd", "region_cd")),
            join("club.campaigns", "club.regions", ("region_cd", "region_cd")),
        ],
    )
    spec = _visits(
        during=During(
            column=ColumnRef(table="club.visits", column="visit_dt"),
            table="club.campaigns",
            start="start_dt",
            end="end_dt",
        )
    )
    assert _phase1_code(known, spec) == "rows_in.tie"
    # The plan reads another table's periods since unit (c) (05865385), and refuses the tie
    # as phase 1 does.
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "rows_in.tie"


def test_nor_through_a_column_of_a_table_the_counted_rows_reach():
    """The visits reach a members master N:1; the masters share only its region with it:
    tied through the members' region, every member of the region would be counted."""
    members = table(
        "club.members",
        [column("member_id", "string", "identifier"), column("region_cd", "string", "code")],
        role="dimension",
        grain_columns=["member_id"],
        key_columns=["member_id"],
        key_verified=True,
    )
    shared = SharedAxis(
        id="r1", table="club.members", column="region_cd", other_table="club.masters",
        other_column="home_region_cd", shared=10, overlap=1.0,
    )  # fmt: skip
    known = snapshot(
        [VISITS, members, MASTERS],
        [join("club.visits", "club.members", ("member_id", "member_id"))],
        shared_domains=[shared],
    )
    # No tie is found through the members at all: refused, never read over every row.
    with pytest.raises(CompileError):
        compile_spec(known, _members())
    with pytest.raises(PlanRefusal):
        compile_plan(known, _members())


def test_a_date_picked_among_the_counted_table_s_own_rows_needs_a_subject():
    """a grouped query: a window from the first visit, picked among the visits themselves,
    per the visits table: no subject's rows to pick among, so one date for every row."""
    known = snapshot([VISITS, REGIONS], BY_REGION[:1])
    spec = _visits(
        windows=[
            Window(
                column=ColumnRef(table="club.visits", column="visit_dt"),
                anchor=ColumnRef(table="club.visits", column="visit_dt"),
                anchor_pick="earliest",
                per="club.visits",
                start_days=0,
                end_days=1,
            )
        ]
    )
    assert _phase1_code(known, spec) == "point.tie"
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "point.tie"
