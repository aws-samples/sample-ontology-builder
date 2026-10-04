"""A count of an identifier is never tied through another subject's column.

"Members whose first visit was yesterday" asked of a visits table, read from a members
master that keeps its own key (no join, no measured same values to the visits' member
id): the only thing the two tables share is a region code both join, or a date column of
the same values. Tied through it, the count is of every member of a region (or a day)
where someone first visited: a silent wrong number (sg advanced-011, 6.1: rows 30 for the
gold's 20). Both compilers refuse it, coded rows_in.tie, as the plan already did; a tie
through the counted identifier, or through another identifier, is kept."""

import pytest
from test_query_semantics import column, join, snapshot, table

from knoria_core.knowledge.model import SharedAxis
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan import PlanRefusal, compile_plan
from knoria_core.query.spec import Condition, Measure, QuerySpec, RowsIn

VISITS = table(
    "club.visits",
    [
        column("visit_id", "string", "identifier"),
        column("member_id", "string", "identifier"),
        column("region_cd", "string", "code"),
        column("visit_dt", "date", "time"),
    ],
    grain_columns=["visit_id"],
    key_columns=["visit_id"],
    key_verified=True,
)
# Keyed by its own kind of key: nothing measured ties it to the visits' member id.
MASTERS = table(
    "club.masters",
    [
        column("key_kind", "string", "code"),
        column("key_val", "string", "identifier"),
        column("home_region_cd", "string", "code"),
        column("first_visit_dt", "date", "time"),
    ],
    role="dimension",
    grain_columns=["key_kind", "key_val"],
    key_columns=["key_kind", "key_val"],
    key_verified=True,
)
REGIONS = table(
    "club.regions",
    [column("region_cd", "string", "identifier"), column("region_nm", "string", "attribute")],
    role="dimension",
    grain_columns=["region_cd"],
    key_columns=["region_cd"],
    key_verified=True,
)
FIRST_YESTERDAY = RowsIn(
    table="club.masters",
    filters=[Condition(table="club.masters", column="first_visit_dt", op="=", value="2026-07-28")],
)


def _members(rows_in: RowsIn = FIRST_YESTERDAY) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="club.visits",
                column="member_id",
                aggregation="count_distinct",
                label="방문 회원 수",
            )
        ],
        rows_in=[rows_in],
    )


def _refused_on_both(known, spec: QuerySpec) -> None:
    with pytest.raises(CompileError, match=r"\[rows_in\.tie\]"):
        compile_spec(known, spec)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "rows_in.tie"


def test_a_count_of_members_is_not_tied_through_a_region_code_both_tables_join():
    known = snapshot(
        [VISITS, MASTERS, REGIONS],
        [
            join("club.visits", "club.regions", ("region_cd", "region_cd")),
            join("club.masters", "club.regions", ("home_region_cd", "region_cd")),
        ],
    )
    _refused_on_both(known, _members())


def test_nor_through_a_date_column_of_the_same_values():
    shared = SharedAxis(
        id="d1",
        table="club.visits",
        column="visit_dt",
        other_table="club.masters",
        other_column="first_visit_dt",
        shared=30,
        overlap=1.0,
    )
    known = snapshot([VISITS, MASTERS], [], shared_domains=[shared])
    _refused_on_both(known, _members())


def test_a_tie_through_the_counted_identifier_itself_is_kept():
    """Both tables join the members on the member id the visits count: tied on it."""
    members = table(
        "club.members",
        [column("member_id", "string", "identifier")],
        role="dimension",
        grain_columns=["member_id"],
        key_columns=["member_id"],
        key_verified=True,
    )
    firsts = table(
        "club.firsts",
        [
            column("member_id", "string", "identifier"),
            column("first_visit_dt", "date", "time"),
        ],
        role="dimension",
        grain_columns=["member_id"],
        key_columns=["member_id"],
        key_verified=True,
    )
    known = snapshot(
        [VISITS, firsts, members, REGIONS],
        [
            join("club.visits", "club.members", ("member_id", "member_id")),
            join("club.firsts", "club.members", ("member_id", "member_id")),
            join("club.visits", "club.regions", ("region_cd", "region_cd")),
        ],
    )
    spec = _members(
        RowsIn(
            table="club.firsts",
            filters=[
                Condition(table="club.firsts", column="first_visit_dt", op="=", value="2026-07-28")
            ],
        )
    )
    sql = compile_spec(known, spec).sql
    assert '"member_id"' in sql.split("LEFT JOIN")[-1] and "region_cd" not in sql
    compile_plan(known, spec)


SPEND = Measure(table="club.visits", column="fee", aggregation="sum", label="요금")


def _spend(rows_in: RowsIn = FIRST_YESTERDAY) -> QuerySpec:
    """A sum counted, no identifier: the rule is about whom the rows elsewhere are, not
    what is counted (sg advanced-011 counted revenue by a product code, 32 rows for 20)."""
    return QuerySpec(answerable=True, measures=[SPEND], rows_in=[rows_in])


def _with_fee(*tables):
    visits = VISITS.model_copy(
        update={"columns": [*VISITS.columns, column("fee", "double", "measure")]}
    )
    return [visits, *tables]


def test_a_population_is_not_tied_to_the_counted_rows_through_a_code_whatever_is_counted():
    for role in ("dictionary", "dimension"):
        regions = REGIONS.model_copy(update={"role": role})
        known = snapshot(
            _with_fee(MASTERS, regions),
            [
                join("club.visits", "club.regions", ("region_cd", "region_cd")),
                join("club.masters", "club.regions", ("home_region_cd", "region_cd")),
            ],
        )
        _refused_on_both(known, _spend())


def test_a_population_tied_through_its_own_identifier_off_its_key_is_kept():
    """An event table keyed by its row (a visit) whose subject is the member it names: the
    rows elsewhere tie through that identifier, as every stored tie of the reports does."""
    signups = table(
        "club.signups",
        [
            column("signup_id", "string", "identifier"),
            column("member_id", "string", "identifier"),
            column("first_visit_dt", "date", "time"),
        ],
        grain_columns=["signup_id"],
        key_columns=["signup_id"],
        key_verified=True,
    )
    members = table(
        "club.members",
        [column("member_id", "string", "identifier")],
        role="dimension",
        grain_columns=["member_id"],
        key_columns=["member_id"],
        key_verified=True,
    )
    known = snapshot(
        _with_fee(signups, members),
        [
            join("club.visits", "club.members", ("member_id", "member_id")),
            join("club.signups", "club.members", ("member_id", "member_id")),
        ],
    )
    spec = _spend(
        RowsIn(
            table="club.signups",
            filters=[
                Condition(table="club.signups", column="first_visit_dt", op="=", value="2026-07-28")
            ],
        )
    )
    assert "member_id" in compile_spec(known, spec).sql
    compile_plan(known, spec)
