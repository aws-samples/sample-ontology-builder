"""A member kept to some rows (B2): the owner sets the rows by the knowledge's names, any
other is refused; the member is shown them; the SQL a model writes for them runs over those
rows alone; an answer made over every row is not shown to them."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from application.projects.access import Role

sys.path.insert(0, str(Path(__file__).parent))
from test_questions import (
    ROWS_METRIC,
    answers_in_knowledge_ids,  # noqa: F401  (autouse: the fake model answers in ids)
    ask,
    by_tool,
    connected,
)


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def _table(app, project_id):
    tables = app.state.question_runner.snapshot(project_id).tables
    return next(t for t in tables if t.name == ROWS_METRIC.split(".")[1])


def _put(client, project_id, as_user, rows, **scope):
    return client.put(
        f"/projects/{project_id}/members/vera/scope",
        json={"rows": rows, **scope},
        headers=as_user("alice"),
    )


def test_rows_are_set_by_the_knowledge_s_names_and_shown_back(app, client, project_id, as_user):
    connected(client, project_id, as_user)
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    table = _table(app, project_id)
    column = table.columns[0].name

    put = _put(
        client, project_id, as_user, [{"table": table.id, "column": column, "values": ["3", " 4 "]}]
    )

    assert put.status_code == 200, put.text
    member = next(
        m
        for m in client.get(f"/projects/{project_id}/members", headers=as_user("alice")).json()[
            "members"
        ]
        if m["sub"] == "vera"
    )
    assert member["rows"] == [{"table": table.id, "column": column, "values": ["3", "4"]}]
    # Cleared: every row again.
    assert _put(client, project_id, as_user, []).status_code == 200
    assert app.state.projects.scope_of(project_id, "vera").rows == ()


@pytest.mark.parametrize(
    "rule",
    [
        {"table": "nowhere.at_all", "column": "x", "values": ["1"]},
        {"table": "__TABLE__", "column": "no_such_column", "values": ["1"]},
        {"concept": "no_such_concept", "values": ["1"]},
        {"concept": "store", "table": "__TABLE__", "column": "__COLUMN__", "values": ["1"]},
        {"values": ["1"]},
        {"table": "__TABLE__", "column": "__COLUMN__", "values": ["  "]},
        {"table": "__TABLE__", "column": "__COLUMN__", "values": []},
    ],
)
def test_a_rule_naming_nothing_the_knowledge_holds_is_refused(
    app, client, project_id, as_user, rule
):
    connected(client, project_id, as_user)
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    table = _table(app, project_id)
    named = {
        k: v.replace("__TABLE__", table.id).replace("__COLUMN__", table.columns[0].name)
        if isinstance(v, str)
        else v
        for k, v in rule.items()
    }

    assert _put(client, project_id, as_user, [named]).status_code == 422
    assert app.state.projects.scope_of(project_id, "vera").rows == ()


def test_rows_need_the_knowledge_applied(app, client, project_id, as_user):
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    said = _put(client, project_id, as_user, [{"concept": "store", "values": ["1"]}])
    assert said.status_code == 409


def test_the_sql_written_for_a_member_runs_over_their_rows_alone(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    table = _table(app, project_id)
    column = table.columns[0].name
    by_tool(
        model,
        record_query={"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        record_sql={
            "answerable": True,
            "sql": f'SELECT count(*) AS "건수" FROM {table.database}.{table.name}',
        },
    )
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    whole = ask(client, project_id, as_user("alice")).json()
    assert whole["status"] == "answered"

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    assert (
        _put(
            client, project_id, as_user, [{"table": table.id, "column": column, "values": ["7"]}]
        ).status_code
        == 200
    )
    # What the whole knowledge said of her rules reaches the SQL, whatever her view leaves out.
    rows = app.state.projects.scope_of(project_id, "vera").rows
    assert app.state.question_runner.snapshot(project_id, "vera")._row_view.of(rows)
    source_queries.sql.clear()
    kept = ask(client, project_id, as_user("vera")).json()

    assert kept["status"] == "answered", kept
    ran = [s for s in source_queries.sql if "count(" in s.lower()]
    assert ran and all("IN ('7')" in s and column in s for s in ran), source_queries.sql
    # The member is shown the SQL as written, not its rewriting.
    assert "IN ('7')" not in kept["answer"]["sql"]
    # Vera's own answer from before her rows were set, made over every row, is not shown
    # her now: no rows of it.
    assert _put(client, project_id, as_user, []).status_code == 200
    before = ask(client, project_id, as_user("vera")).json()
    assert before["answer"]["rows"] == [["3"]]
    _put(client, project_id, as_user, [{"table": table.id, "column": column, "values": ["7"]}])
    shown = client.get(
        f"/projects/{project_id}/questions/{before['id']}", headers=as_user("vera")
    ).json()
    assert not (shown.get("answer") or {}).get("rows"), shown
    assert shown.get("withheld")
    # The one asked within her rows is shown her.
    again = client.get(
        f"/projects/{project_id}/questions/{kept['id']}", headers=as_user("vera")
    ).json()
    assert again["answer"]["rows"] == [["3"]]


def test_the_owner_is_told_of_a_rule_the_knowledge_no_longer_holds(
    app, client, project_id, as_user, model, source_queries
):
    from core.query.firewall import DataScope
    from core.query.row_scope import RowScope

    connected(client, project_id, as_user)
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    table = _table(app, project_id)
    held = {"table": table.id, "column": table.columns[0].name, "values": ["7"]}
    _put(client, project_id, as_user, [held])

    def vera():
        said = client.get(f"/projects/{project_id}/members", headers=as_user("alice")).json()
        return next(m for m in said["members"] if m["sub"] == "vera")

    assert vera()["rows_unheld"] == []

    # The concept another rule was of is removed after it was set.
    rows = (
        RowScope(values=frozenset({"7"}), table=table.id, column=table.columns[0].name),
        RowScope(values=frozenset({"1"}), concept="store"),
    )
    app.state.projects.set_scope(
        project_id, "vera", DataScope(rows=rows), actor="alice", at=datetime.now(UTC)
    )
    assert vera()["rows_unheld"] == [{"concept": "store", "values": ["1"]}]
    # Until it is set again, no row is read for them: not even those the other rule keeps.
    by_tool(
        model,
        record_query={"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        record_sql={
            "answerable": True,
            "sql": f'SELECT count(*) AS "건수" FROM {table.database}.{table.name}',
        },
    )
    source_queries.sql.clear()
    kept = ask(client, project_id, as_user("vera")).json()
    assert kept["status"] == "failed", kept
    assert "소유자" in kept["error"] and "store" not in kept["error"]
    assert not source_queries.sql
