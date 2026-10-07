"""A person kept from part of the data gets the figures everyone gets.

Row rules (a table's own marked rows, and the rows of what a parent table excludes) are
what a figure means, not what a person may see: kept from the marking column or the
parent table, a member's revenue still leaves those rows out, says so without naming
what they may not see, and what they asked is still checked against their scope.
"""

import sys
from pathlib import Path

import pytest

from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from knoria_core.query.compiler import compile_spec
from knoria_core.query.direct import catalog
from knoria_core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from knoria_core.query.sparql import vocabulary
from knoria_core.query.spec import Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query import COUNTRY, SALES, SERVER, SNAPSHOT, USERS

DAILY_USERS = TableKnowledge(
    id="dw.daily_users",
    source_id="s",
    database="dw",
    name="daily_users",
    label="유저",
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    key_columns=["base_dt", "guid"],
    key_verified=True,
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
        ColumnKnowledge(name="excl_user_yn", type="string", excludes_rows_when="Y"),
    ],
)
TO_USERS = JoinKnowledge(
    id="j-users",
    child_table="dw.sales",
    parent_table="dw.daily_users",
    pairs=[("guid", "guid")],
    cardinality="N:1",
    inner_safe=True,
)
WHOLE = SNAPSHOT.model_copy(
    update={
        "tables": [SALES, COUNTRY, SERVER, USERS, DAILY_USERS],
        "joins": [*SNAPSHOT.joins, TO_USERS],
    }
)
REVENUE = QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")])
EVERY_TABLE = frozenset(t.id for t in WHOLE.tables)
KEPT = {
    "the user table": DataScope(tables=EVERY_TABLE - {"dw.daily_users"}),
    "the marking column": DataScope(denied_columns=frozenset({"dw.daily_users.excl_user_yn"})),
}


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_member_kept_from_a_rule_gets_the_figure_everyone_gets(kept):
    everyone = compile_spec(WHOLE, REVENUE)
    member = compile_spec(visible(WHOLE, KEPT[kept]), REVENUE)
    assert "NOT EXISTS" in everyone.sql
    assert member.sql == everyone.sql
    said = [n.code for n in member.notes]
    assert "rows.hidden_rule" in said and "rows.inherited" not in said


@pytest.mark.parametrize("kept", list(KEPT))
def test_what_a_member_asked_is_checked_against_their_scope_the_rules_apart(kept):
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    member = compile_spec(seen, REVENUE)
    # The query they asked for, without the rule, reads only what they may.
    assert "NOT EXISTS" not in member.checked_sql
    guard_sql(member.checked_sql, source_columns(seen), scope)
    # The rule reads what they may not: the query with it is not theirs to write.
    with pytest.raises(Refused):
        guard_sql(member.sql, source_columns(seen), scope)


def test_everyone_sees_no_checked_query_and_no_hidden_rule():
    everyone = compile_spec(WHOLE, REVENUE)
    assert everyone.checked_sql == ""
    assert "rows.hidden_rule" not in [n.code for n in everyone.notes]


@pytest.mark.parametrize("kept", list(KEPT))
def test_sql_a_model_writes_for_a_member_is_not_offered_a_table_whose_rule_is_hidden(kept):
    seen = visible(WHOLE, KEPT[kept])
    assert "dw.sales" not in {t["table"] for t in catalog(seen)["tables"]}
    # Everyone's catalog offers it, with its rule.
    assert "dw.sales" in {t["table"] for t in catalog(WHOLE)["tables"]}


@pytest.mark.parametrize("kept", list(KEPT))
def test_ontop_offers_a_member_a_table_whose_rule_is_hidden_and_names_no_rule(kept):
    """Through Ontop the rule is the mapping's (its rows view), not the model's to write:
    the table is offered, the rule and what it reads are not."""
    counted = WHOLE.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "key_verified": True,
                        "key_columns": t.key_columns or [t.columns[0].name],
                    }
                )
                for t in WHOLE.tables
            ]
        }
    )
    words = vocabulary(visible(counted, KEPT[kept]))
    assert "dw.sales" in {t["table"] for t in words["tables"]}
    assert "excl_user_yn" not in str(words) and "exclude_rows" not in str(words)


def test_a_table_whose_partition_key_is_denied_is_kept_out_whole():
    scope = DataScope(denied_columns=frozenset({"dw.daily_users.base_dt"}))
    seen = visible(WHOLE, scope)
    assert "dw.daily_users" not in {t.id for t in seen.tables}
    # Revenue still leaves out what the user table excludes.
    assert compile_spec(seen, REVENUE).sql == compile_spec(WHOLE, REVENUE).sql


def test_nothing_of_what_a_member_may_not_see_is_passed_through():
    from datetime import UTC, datetime

    from knoria_core.knowledge.model import (
        KnowledgeSnapshot,
        MetricKnowledge,
        RelationType,
        SharedAxis,
    )

    def column(name, kind="varchar"):
        return ColumnKnowledge(name=name, type=kind)

    sales = TableKnowledge(
        id="dw.sales",
        source_id="s",
        database="dw",
        name="sales",
        columns=[column("user_id"), column("amt", "bigint"), column("dt")],
        names={"user_id": "amt"},
    )
    salaries = TableKnowledge(
        id="hr.salaries",
        source_id="s",
        database="hr",
        name="salaries",
        columns=[column("employee_id"), column("salary", "bigint")],
    )
    revenue = MetricKnowledge(
        id="dw.sales.rev",
        name="rev",
        label="매출",
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        time_column=None,
    )
    rows = MetricKnowledge(
        id="dw.sales.cnt",
        name="cnt",
        label="건수",
        table="dw.sales",
        aggregation="count",
        target_column=None,
        time_column=None,
        proposed=revenue,
        proposed_by="analysis",
    )
    whole = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[sales, salaries],
        joins=[],
        shared_axes=[
            SharedAxis(
                id="a",
                table="dw.sales",
                column="user_id",
                other_table="hr.salaries",
                other_column="employee_id",
                shared=10,
                overlap=0.9,
            )
        ],
        shared_domains=[
            SharedAxis(
                id="d",
                table="hr.salaries",
                column="salary",
                other_table="dw.sales",
                other_column="amt",
                shared=3,
                overlap=1.0,
            )
        ],
        code_domains=[],
        concepts=[],
        metrics=[rows],
        relation_types=[RelationType(name="paid", label="지급", domain="employee", range="pay")],
        edits=[{"kind": "table.update", "table": "hr.salaries", "description": "CEO 연봉"}],
    )
    scope = DataScope(tables=frozenset({"dw.sales"}), denied_columns=frozenset({"dw.sales.amt"}))
    seen = visible(whole, scope)
    assert [t.id for t in seen.tables] == ["dw.sales"]
    assert (seen.shared_axes, seen.shared_domains, seen.relation_types, seen.edits) == (
        [],
        [],
        [],
        [],
    )
    [kept] = seen.metrics
    assert (kept.proposed, kept.proposed_by) == (None, None)
    assert seen.tables[0].names == {}
    assert "salar" not in seen.model_dump_json() and "CEO" not in seen.model_dump_json()


@pytest.mark.parametrize("kept", list(KEPT))
def test_the_answer_a_member_reads_names_nothing_the_rule_hides(kept):
    from datetime import date

    from test_query import FakeModel

    from knoria_core.analysis.athena import QueryResult
    from knoria_core.query.answer import answer

    seen = visible(WHOLE, KEPT[kept])
    ran: list[str] = []

    def run_sql(table, sql, *checked):
        ran.append(sql)
        return QueryResult(columns=["m0"], rows=[["10"]], scanned_bytes=0)

    given = answer(
        "매출",
        seen,
        client=FakeModel(REVENUE.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 7, 30),
    )
    assert given.status == "answered"
    # The query run applies the rule (its rows left out); what the member reads of it does
    # not name it.
    assert "NOT (EXISTS(" in ran[0] and '"excl_user_yn"' in ran[0]
    shown = given.model_dump_json()
    assert "daily_users" not in shown and "excl_user_yn" not in shown


def test_a_field_this_release_does_not_know_is_not_shown_to_a_member_kept_to_part():
    scope = DataScope(tables=EVERY_TABLE - {"dw.daily_users"})
    from knoria_core.knowledge.model import STORED

    # Read back from storage, as a newer release wrote it.
    newer = KnowledgeSnapshot.model_validate(
        WHOLE.model_dump(mode="json")
        | {"future_tables": ["dw.daily_users"]}
        | {
            "tables": [
                t.model_dump(mode="json") | {"future_note": "dw.daily_users"} for t in WHOLE.tables
            ]
        },
        context=STORED,
    )
    # Kept for everyone (written back as it was), not shown to a member it cannot decide for.
    assert "future_tables" in visible(newer, DataScope()).model_dump()
    seen = visible(newer, scope).model_dump_json()
    assert "future_tables" not in seen and "future_note" not in seen
