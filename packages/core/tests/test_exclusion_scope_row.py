"""Whom a table's exclusion is about is knowledge a person confirms (exclusion.set scope):
"entity" leaves out the rows referring to what is marked too, "row" leaves out the table's
own rows alone. Set through the edit and replayed over a new analysis, "row" stops the
rule reaching any other table in every path that reads rules: phase 1, the plan, the
Direct path's catalog, Ontop's rows and the answer's basis (one row_rules, read by all).
Inheritance stays the default; a project whose rule is of its rows says so once."""

import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.knowledge.edit import ExclusionSet, recorded, replay
from knoria_core.knowledge.ontop_rows import rows_view
from knoria_core.knowledge.sql import row_rules
from knoria_core.query import direct
from knoria_core.query.compiler import compile_spec
from knoria_core.query.plan import compile_plan
from knoria_core.query.read import answer_read
from knoria_core.query.spec import Measure, QuerySpec
from knoria_core.sqltree import render

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

USERS = table(
    "dw.users",
    [
        column("user_id", "string", "identifier"),
        column("test_yn", "string", "code", excludes_rows_when="Y"),
    ],
    role="dimension",
    key_columns=["user_id"],
)
SALES = table(
    "dw.sales",
    [
        column("sale_id", "string", "identifier"),
        column("user_id", "string", "identifier"),
        column("amt", "double", "measure"),
    ],
    key_columns=["sale_id"],
)
ANALYSED = snapshot([USERS, SALES], [join("dw.sales", "dw.users", ("user_id", "user_id"))])
COUNT = QuerySpec(
    answerable=True, measures=[Measure(table="dw.sales", aggregation="count", label="건수")]
)
ROW = ExclusionSet(table="dw.users", column="test_yn", value="Y", scope="row")


def _confirmed_row_and_reanalysed():
    """The person's edit recorded, then a new analysis (no scope confirmed) replayed."""
    edited = recorded(ANALYSED, [ROW])
    again, skipped = replay(ANALYSED.model_copy(update={"edits": edited.edits}))
    assert skipped == []
    return again


def _reads_users(sql: str) -> bool:
    return "test_yn" in sql and '"users"' in sql


@pytest.mark.parametrize("scope", ["entity", "row"])
def test_a_rule_s_scope_decides_whether_it_reaches_the_rows_referring_to_it(scope):
    known = ANALYSED if scope == "entity" else _confirmed_row_and_reanalysed()
    sales = known.table("dw.sales")
    reaches = scope == "entity"
    assert bool(row_rules(known, sales).inherited) is reaches
    # Phase 1 and the plan: the sales counted with, or without, the users' rule.
    phase1 = compile_spec(known, COUNT)
    assert _reads_users(phase1.sql) is reaches
    assert any(n.code == "rows.inherited" for n in phase1.notes) is reaches
    planned = compile_plan(known, COUNT, today_is=date(2026, 7, 30))
    assert _reads_users(planned.sql) is reaches
    # The Direct path's catalog: the rules shown beside the sales table.
    [shown] = [t for t in direct.catalog(known)["tables"] if t["table"] == "dw.sales"]
    assert any("test_yn" in r for r in shown.get("rules", [])) is reaches
    # Ontop's rows of the sales class.
    assert _reads_users(render(rows_view(known, sales))) is reaches
    # The answer's basis names the rule it inherited and its source table.
    read = answer_read(known, phase1.sql, phase1.notes)
    inherited = [r for r in read.rules or [] if r.how == "inherited"]
    assert bool(inherited) is reaches
    if reaches:
        assert inherited[0].table == "dw.users" and "test_yn" in inherited[0].value
    # The users' own rows are left out either way.
    assert [c.name for c, _ in row_rules(known, known.table("dw.users")).own] == ["test_yn"]
