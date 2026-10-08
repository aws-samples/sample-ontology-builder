"""A compiled query may read what its row rules read, and only that, beyond the scope."""

import sys
from pathlib import Path

import pytest

from application.questions.scoped_sql import _with_rules
from core.query.firewall import Refused, guard_sql, source_columns, visible

sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
from test_query_semantics import compiled as plan_compiled
from test_scope_rules import KEPT, REVENUE, WHOLE


@pytest.mark.parametrize("kept", list(KEPT))
def test_the_rules_are_read_and_nothing_else_the_person_may_not_see(kept):
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    compiled = plan_compiled(seen, REVENUE)
    columns = source_columns(seen, "s")
    guard_sql(compiled.checked_sql, columns, scope)
    widened = _with_rules(seen, "s", columns, scope)
    guard_sql(compiled.sql, *widened)
    # The rule's columns are for the rule: the rest of the user table stays unseen.
    with pytest.raises(Refused):
        guard_sql("SELECT * FROM dw.daily_users", *widened)
    with pytest.raises(Refused):
        guard_sql("SELECT secret FROM dw.daily_users", *widened)


def test_a_partition_key_is_not_denied_the_table_is_kept_out_instead(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from knoria_api import projects

    monkeypatch.setattr(projects, "load_snapshot", lambda *_: WHOLE)
    state = SimpleNamespace(knowledge=SimpleNamespace(active=lambda _: object()), artifacts=None)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    body = projects.ScopeInput(denied_columns=["dw.daily_users.base_dt"])
    with pytest.raises(HTTPException) as refused:
        projects._checked_scope(request, "p", body)
    assert refused.value.status_code == 422 and "파티션" in refused.value.detail
    kept_out = projects.ScopeInput(tables=[t.id for t in WHOLE.tables if t.id != "dw.daily_users"])
    assert "dw.daily_users" not in projects._checked_scope(request, "p", kept_out).tables


@pytest.mark.parametrize("kept", list(KEPT))
def test_sql_written_for_a_member_does_not_run_over_a_table_whose_rule_is_hidden(kept):
    from types import SimpleNamespace

    from application.questions.question_runner import QuestionRunner

    ran: list[str] = []
    runner = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: object()),
        query_factory=lambda *_: lambda sql: ran.append(sql),
        scoped_query=None,
    )
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    run = QuestionRunner.sql_runner(runner, "p", seen, scope)
    # Written by a model: refused, the rule it cannot see would not leave its rows out.
    with pytest.raises(Refused, match="규칙"):
        run("dw.sales", "SELECT sum(amt) FROM dw.sales")
    # Compiled, with the query the member asked for beside it: runs with the rule.
    compiled = plan_compiled(seen, REVENUE)
    run("dw.sales", compiled.sql, compiled.checked_sql)
    assert ran == [compiled.sql]


def _ontop_for(kept: str, ontop_sql: str):
    """A member's question through the Ontop path, Ontop answering `ontop_sql`, run by the
    runner's firewall over their scope: (the answer, the SQL that ran)."""
    from datetime import date
    from types import SimpleNamespace

    from application.questions.paths import sparql_path
    from application.questions.question_runner import QuestionRunner
    from core.knowledge.ontop_rows import relation_schema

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
    scope = KEPT[kept]
    seen = visible(counted, scope)
    ran: list[str] = []

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": "SELECT ?x WHERE { ?x ?p ?o }"}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    def query(sql):
        from core.analysis.athena import QueryResult

        ran.append(sql)
        return QueryResult(["s"], [["1"]], 0)

    runner = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: object()),
        query_factory=lambda *_: query,
        scoped_query=None,
    )
    path = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=lambda *_: {"sql": ontop_sql.format(rows=relation_schema(seen))},
        run_sql=lambda known: QuestionRunner.sql_runner(runner, "p", known, scope),
    )
    return path("매출", seen), ran


@pytest.mark.parametrize("kept", list(KEPT))
def test_ontop_for_a_member_applies_the_rule_they_may_not_see_and_shows_none_of_it(kept):
    """The rows view carries every rule; what the member asked is checked against their
    scope without the rule they may not see, the rule's own reads beside it."""
    answer, ran = _ontop_for(kept, 'SELECT SUM(r1."amt") AS "s" FROM "{rows}"."dw__sales" r1')
    assert answer.status == "answered", answer.message
    [sql] = ran
    assert "NOT EXISTS" in sql and "daily_users" in sql
    # What they are shown reads only what they may.
    assert "daily_users" not in answer.sql and "excl_user_yn" not in answer.sql
    assert not any("excl_user_yn" in n for n in answer.notes)
    assert answer.notes
    # What it says it read (answer.read) is what they are shown: the rule applied, unnamed.
    assert answer.read is not None
    assert [t.id for t in answer.read.tables] == ["dw.sales"]
    assert {r.how for r in answer.read.rules or []} == {"hidden"}
    said = answer.read.model_dump_json()
    assert "daily_users" not in said and "hidden_flag_yn" not in said


@pytest.mark.parametrize("kept", list(KEPT))
def test_ontop_sql_reading_what_a_member_may_not_see_does_not_run(kept):
    answer, ran = _ontop_for(
        kept,
        'SELECT COUNT(*) AS "s" FROM "{rows}"."dw__daily_users" r1 WHERE r1."excl_user_yn" = \'Y\'',
    )
    assert (answer.status, ran) == ("failed", [])
