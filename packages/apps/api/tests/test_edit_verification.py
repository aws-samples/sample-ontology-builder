"""A person's edit meets the engine before it is applied (edit_verification): a metric it
adds or redefines is verified as an analysis's are; one that does not compute is refused
and nothing is applied; one the engine could not check for now is to be tried again; and
a version another apply published meanwhile is not overwritten."""

import sys
import time
from pathlib import Path

import pytest

from application.knowledge.knowledge_store import load_snapshot, next_version, publish_version
from application.projects.access import Role
from core.analysis.athena import QueryFailed, QueryResult
from core.query.firewall import Refused
from knoria_api import edit_verification

sys.path.insert(0, str(Path(__file__).parent))
from test_knowledge_changes import Named
from test_knowledge_chat import chat_with

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ADDED = {
    "kind": "metric.add",
    "table": "game_dw.sales_txn",
    "name": "buyers",
    "definition": {"label": "구매자 수", "aggregation": "count_distinct", "target_column": "guid"},
}
RENAMED = {
    "kind": "metric.update",
    "metric": "game_dw.sales_txn.sales_txn_rows",
    "label": "주문 수",
}
REDEFINED = {
    "kind": "metric.update",
    "metric": "game_dw.sales_txn.sales_txn_rows",
    "aggregation": "count_distinct",
    "target_column": "guid",
}


@pytest.fixture
def project_id(app, client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )  # fmt: skip
    return project


def applying(client, project_id, as_user, *changes):
    return client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": list(changes), "apply": True},
        headers=as_user("alice"),
    )


def version(app, project_id) -> int:
    return app.state.knowledge.active(project_id).version


def test_a_metric_added_or_redefined_is_planned_on_the_source_before_it_is_applied(
    app, client, project_id, as_user, source_queries
):
    for change in (ADDED, REDEFINED):
        source_queries.sql.clear()
        response = applying(client, project_id, as_user, change)
        assert response.status_code == 201, response.json()
        [planned] = [s for s in source_queries.sql if s.startswith("EXPLAIN ")]
        assert "count(DISTINCT" in planned or "COUNT(DISTINCT" in planned


def test_a_new_name_alone_asks_the_source_nothing(app, client, project_id, as_user, source_queries):
    source_queries.sql.clear()
    assert applying(client, project_id, as_user, RENAMED).status_code == 201
    assert source_queries.sql == []


def test_a_metric_the_engine_cannot_plan_is_refused_and_nothing_is_applied(
    app, client, project_id, as_user, source_queries, monkeypatch, scoped
):
    before = version(app, project_id)

    def refusing(source, consume, max_scanned_bytes=None):
        def query(sql):
            raise QueryFailed("SYNTAX_ERROR: line 1:8: Column 'guid' cannot be resolved")

        return query

    app.state.question_runner.query_factory = refusing
    response = applying(client, project_id, as_user, ADDED)
    assert response.status_code == 422
    body = response.json()["detail"]
    assert body["code"] == "knowledge.edit_invalid"
    assert scoped(project_id, "game_dw.sales_txn.buyers") in body["metrics"]
    assert version(app, project_id) == before


def test_a_check_the_engine_turned_away_for_now_is_to_be_tried_again(
    app, client, project_id, as_user
):
    proposal = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [ADDED]},
        headers=as_user("alice"),
    ).json()

    def busy(source, consume, max_scanned_bytes=None):
        def query(sql):
            raise QueryFailed("ThrottlingException: Rate exceeded", transient=True)

        return query

    app.state.question_runner.query_factory = busy
    refused = client.post(
        f"/projects/{project_id}/knowledge/changes/{proposal['id']}/apply",
        headers=as_user("alice"),
    )
    assert refused.status_code == 503
    assert refused.json()["detail"]["code"] == "knowledge.verify_retry"
    # Still waiting, and taken for no wrong definition: applied once the engine answers.
    listed = client.get(
        f"/projects/{project_id}/knowledge/changes?status=pending", headers=as_user("alice")
    ).json()["changes"]
    assert [c["id"] for c in listed] == [proposal["id"]]


def test_a_verification_past_its_budget_answers_in_time_and_is_to_be_tried_again(
    app, client, project_id, as_user, monkeypatch, scoped
):
    monkeypatch.setattr(edit_verification, "BUDGET_S", 0.3)

    def slow(source, consume, max_scanned_bytes=None):
        def query(sql):
            time.sleep(5)
            return QueryResult([], [], 0)

        return query

    app.state.question_runner.query_factory = slow
    started = time.monotonic()
    refused = applying(client, project_id, as_user, ADDED)
    took = time.monotonic() - started
    assert refused.status_code == 503
    assert refused.json()["detail"]["unfinished"] == [
        scoped(project_id, "game_dw.sales_txn.buyers")
    ]
    # Answered at the budget, not when the engine would have: within the gateway's time.
    assert took < 0.3 + 3.0  # well before the stuck verification ends, on a slow runner too


def test_a_version_published_while_it_was_verified_is_not_overwritten(
    app, client, project_id, as_user, source_queries, scoped
):
    knowledge, artifacts = app.state.knowledge, app.state.artifacts
    published = []

    def meanwhile(source, consume, max_scanned_bytes=None):
        def query(sql):
            if not published:  # another apply lands while this one is verified
                active = knowledge.active(project_id)
                other = load_snapshot(artifacts, active)
                tables = [
                    t.model_copy(update={"label": "다른 사람의 이름"})
                    if t.name == "user_mst"
                    else t
                    for t in other.tables
                ]
                made = other.model_copy(
                    update={"tables": tables, "version": next_version(knowledge, project_id)}
                )
                published.append(
                    publish_version(
                        artifacts, knowledge, made, origin="other", applied="approved",
                        replaces=active.version,
                    ).version
                )  # fmt: skip
            return QueryResult([], [], 0)

        return query

    app.state.question_runner.query_factory = meanwhile
    response = applying(client, project_id, as_user, ADDED)
    assert response.status_code == 409
    assert version(app, project_id) == published[0]
    now = load_snapshot(artifacts, knowledge.active(project_id))
    assert scoped(project_id, "game_dw.sales_txn.buyers") not in {m.id for m in now.metrics}
    assert not any(m.name == "buyers" for m in now.metrics)


def test_the_steward_s_apply_verifies_what_it_adds_and_refuses_what_does_not_compute(
    app, client, project_id, as_user, source_queries, scoped
):
    chat_with(client, project_id, {"summary": "구매자 수", "changes": [scoped(project_id, ADDED)]})
    source_queries.sql.clear()

    def refusing(source, consume, max_scanned_bytes=None):
        def query(sql):
            source_queries.sql.append(sql)
            raise QueryFailed("SYNTAX_ERROR: cannot be resolved")

        return query

    app.state.question_runner.query_factory = refusing
    before = version(app, project_id)
    refused = client.post(
        f"/projects/{project_id}/knowledge/chats/chat-1/messages/1/apply",
        headers=as_user("alice"),
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "knowledge.edit_invalid"
    assert [s for s in source_queries.sql if s.startswith("EXPLAIN ")]
    assert version(app, project_id) == before
    # Not decided: the proposal can be applied once its metric computes.
    chat = client.get(
        f"/projects/{project_id}/knowledge/chats/chat-1", headers=as_user("alice")
    ).json()
    assert chat["messages"][1]["proposal"]["decided"] is None


def test_only_a_verification_may_ask_for_a_plan_sql_a_model_writes_may_not(
    app, project_id, source_queries, scoped
):
    sales = scoped(project_id, "game_dw.sales_txn")
    runner = app.state.question_runner
    run = runner.sql_runner(project_id, runner.snapshot(project_id))
    planned = 'EXPLAIN SELECT count(*) FROM "game_dw"."sales_txn"'
    # The runner every other path writes SQL through (the direct answer's, a steward's).
    source_queries.sql.clear()
    with pytest.raises(Refused):
        run(sales, planned)
    assert source_queries.sql == []
    run(sales, planned, plan=True)
    assert source_queries.sql == [planned]
    # And the one caller that asks for one is the verification.
    sys.path.insert(0, str(Path(__file__).parents[3] / "adapters/tests"))
    from code_paths import sources

    asking = [where for path, where in sources() if "plan=True" in path.read_text(encoding="utf-8")]
    assert asking == ["knoria_api/edit_verification.py"]


@pytest.fixture
def client(reviewed_client, scoped):
    return Named(reviewed_client, scoped)
