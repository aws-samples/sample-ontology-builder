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


def test_a_join_kept_for_row_enforcement_is_not_a_disclosure_in_knowledge(
    app, client, project_id, as_user
):
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.model import (
        ColumnKnowledge,
        JoinKnowledge,
        KnowledgeSnapshot,
        TableKnowledge,
    )
    from core.query.row_scope import restrictions

    def table(name, *columns):
        return TableKnowledge(
            id=f"db.{name}",
            database="db",
            source_id="source",
            name=name,
            columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        )

    join = JoinKnowledge(
        id="notes_by_region",
        child_table="db.jobs",
        parent_table="db.notes",
        pairs=[("job_id", "job_ref")],
        parent_conditions=[("region", "WestZone")],
        cardinality="1:1",
        inner_safe=False,
    )
    snapshot = KnowledgeSnapshot(
        project_id=project_id,
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table("jobs", "job_id"), table("notes", "job_ref", "region")],
        joins=[join],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    state = app.state
    publish_version(
        state.artifacts, state.knowledge, snapshot, origin="test", applied="approved", replaces=None
    )
    state.projects.add_member(project_id, "vera", Role.VIEWER)
    base = f"/projects/{project_id}/knowledge"

    def read(path, user="vera"):
        response = client.get(base + path, headers=as_user(user))
        assert response.status_code == 200, response.text
        return response.json()

    for region in ("EastZone", "WestZone", "EastZone"):
        rule = {"table": "db.notes", "column": "region", "values": [region]}
        result = _put(client, project_id, as_user, [rule])
        assert result.status_code == 200, result.text
        scope = state.projects.scope_of(project_id, "vera")
        active = state.question_runner.snapshot(project_id, "vera")
        assert active.joins == [join]
        expected = restrictions(snapshot, scope.rows)
        assert expected[0]["db.jobs"].via[0][-1] == (("region", "WestZone"),)

        shown = read("/pages")["data"]
        history = read("/versions")["versions"][0]
        changes = read("/versions/1/changes")
        if region == "EastZone":
            assert shown["snapshot"]["joins"] == []
            assert shown["version"]["joins"] == history["joins"] == 0
            assert "WestZone" not in str([shown, history, changes])
        else:
            assert shown["snapshot"]["joins"][0]["parent_conditions"] == [["region", "WestZone"]]
            assert shown["version"]["joins"] == history["joins"] == 1
        # The original condition is still part of the owner's knowledge and
        # the member's inherited row restrictions after the view is served.
        assert read("/pages", "alice")["data"]["version"]["joins"] == 1
        assert restrictions(active, scope.rows) == expected
        assert state.projects.scope_of(project_id, "vera") == scope


def test_a_member_cannot_read_private_matches_in_stored_sql_even_without_returned_rows(
    app, client, project_id, as_user
):
    from application.questions.answer_scope import CONDITION
    from application.questions.question_store import AnsweredScope, Conversation, Question
    from core.query.answer import Answer

    connected(client, project_id, as_user)
    state = app.state
    state.projects.add_member(project_id, "vera", Role.VIEWER)
    table = _table(app, project_id)
    column = table.columns[0].name

    def allow(*values):
        rule = {"table": table.id, "column": column, "values": list(values)}
        response = _put(client, project_id, as_user, [rule])
        assert response.status_code == 200, response.text

    allow("7")
    now = datetime.now(UTC)
    scope = state.projects.scope_of(project_id, "vera")
    state.conversations.put(
        Conversation(
            id="one",
            title="Records",
            project_id=project_id,
            created_by="vera",
            created_at=now,
            updated_at=now,
        )
    )
    source = f'"{table.database}"."{table.name}"'
    sql = f'SELECT n."{column}" FROM {source} n WHERE n."{column}" = \'13839\''
    state.questions.put(
        Question(
            id="q1",
            project_id=project_id,
            conversation_id="one",
            question="Records",
            asked_by="vera",
            asked_at=now,
            status="answered",
            answered_within=AnsweredScope.of(scope),
            answer=Answer(
                question="Records",
                status="answered",
                knowledge_version=1,
                sql=sql,
                columns=["n"],
                rows=[],
                document_definitions={},
            ),
        )
    )

    def shown(path):
        response = client.get(f"/projects/{project_id}/{path}", headers=as_user("vera"))
        assert response.status_code == 200, response.text
        return response.json()

    for permitted in [False, True, False]:
        if permitted:
            allow("7", "13839")
        else:
            allow("7")
        one = shown("questions/q1")
        all_in_conversation = shown("conversations/one/questions")
        if permitted:
            assert one["answer"]["sql"] == sql and "13839" in str(all_in_conversation)
        else:
            assert one["withheld"] == CONDITION
            assert "13839" not in str([one, all_in_conversation])
        assert state.questions.get(project_id, "q1").answer.sql == sql
