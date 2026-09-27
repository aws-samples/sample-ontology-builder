"""A compiled query may read what its row rules read, and only that, beyond the scope."""

import sys
from pathlib import Path

import pytest

from knoria_api.questions import _with_rules
from knoria_core.query.compiler import compile_spec
from knoria_core.query.firewall import Refused, guard_sql, source_columns, visible

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_scope_rules import KEPT, REVENUE, WHOLE


@pytest.mark.parametrize("kept", list(KEPT))
def test_the_rules_are_read_and_nothing_else_the_person_may_not_see(kept):
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    compiled = compile_spec(seen, REVENUE)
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

    from knoria_api.questions import QuestionRunner

    ran: list[str] = []
    runner = SimpleNamespace(
        sources=SimpleNamespace(get=lambda *_: object()),
        query_factory=lambda *_: lambda sql: ran.append(sql),
    )
    scope = KEPT[kept]
    seen = visible(WHOLE, scope)
    run = QuestionRunner.sql_runner(runner, "p", seen, scope)
    # Written by a model: refused, the rule it cannot see would not leave its rows out.
    with pytest.raises(Refused, match="규칙"):
        run("dw.sales", "SELECT sum(amt) FROM dw.sales")
    # Compiled, with the query the member asked for beside it: runs with the rule.
    compiled = compile_spec(seen, REVENUE)
    run("dw.sales", compiled.sql, compiled.checked_sql)
    assert ran == [compiled.sql]
