"""A person kept from part of the data gets the figures everyone gets.

Row rules (a table's own marked rows, and the rows of what a parent table excludes) are
what a figure means, not what a person may see: kept from the marking column or the
parent table, a member's revenue still leaves those rows out, says so without naming
what they may not see, and what they asked is still checked against their scope.
"""

import sys
from pathlib import Path

import pytest

from knoria_core.knowledge.model import ColumnKnowledge, JoinKnowledge, TableKnowledge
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
        ColumnKnowledge(name="col_07", type="string", excludes_rows_when="Y"),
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
    "the marking column": DataScope(denied_columns=frozenset({"dw.daily_users.col_07"})),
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
    assert all("sales" not in str(t) for t in vocabulary(seen)["tables"])
    # Everyone's catalog offers it, with its rule.
    assert "dw.sales" in {t["table"] for t in catalog(WHOLE)["tables"]}


def test_a_table_whose_partition_key_is_denied_is_kept_out_whole():
    scope = DataScope(denied_columns=frozenset({"dw.daily_users.base_dt"}))
    seen = visible(WHOLE, scope)
    assert "dw.daily_users" not in {t.id for t in seen.tables}
    # Revenue still leaves out what the user table excludes.
    assert compile_spec(seen, REVENUE).sql == compile_spec(WHOLE, REVENUE).sql
