import asyncio

import pytest

from application.projects.access import Role
from application.questions.question_store import AnsweredScope, Question, stored_json
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope
from knoria_answerer.stream import ask


def test_partial_scope_marker_survives_the_real_get_and_answer_stream(
    app, client, as_user, connected, services, scoped, source_queries, monkeypatch
):
    project = connected
    app.state.projects.add_member(project, "viewer", Role.VIEWER)
    table = scoped(project, "game_dw.sales_txn")
    source_queries.sql.clear()

    def finish(question):
        answer = Answer(
            question=question.question,
            status="answered",
            sql="SELECT guid FROM game_dw.sales_txn",
            columns=["guid"],
            rows=[["public-row"]],
            reason_shown="private planning commentary",
            message="private planning message",
            knowledge_version=1,
            document_definitions={},
        )
        app.state.questions.put(
            question.model_copy(
                update={
                    "status": "answered",
                    "answer": answer,
                    "answered_within": AnsweredScope.of(EVERYTHING),
                }
            )
        )
        app.state.projects.set_scope(project, "viewer", DataScope(tables=frozenset({table})))

    monkeypatch.setattr(app.state.question_starter, "start", finish)

    async def stream():
        return [
            event
            async for event in ask(
                services, "viewer", {"project_id": project, "question": "List records"}
            )
        ]

    events = asyncio.run(stream())
    final = next(event["question"] for event in events if event["type"] == "answer")
    assert final["withheld"] == "" and final["answer"]["rows"] == [["public-row"]]
    assert final["answer"]["reason_shown"] == ""
    assert final["projection_scope"]
    fetched = client.get(
        f"/projects/{project}/questions/{final['id']}", headers=as_user("viewer")
    ).json()
    assert fetched["projection_scope"] == final["projection_scope"]
    assert fetched["answer"] == final["answer"]
    facade = client.get(
        f"/projects/{project}/chat/questions/{final['id']}", headers=as_user("viewer")
    )
    assert facade.status_code == 200
    assert facade.json()["projection_scope"] == final["projection_scope"]
    history = client.get(
        f"/projects/{project}/chat/conversations/{final['conversation_id']}/questions",
        headers=as_user("viewer"),
    )
    assert history.status_code == 200
    [listed] = history.json()["questions"]
    assert listed["projection_scope"] == final["projection_scope"]
    assert listed["answer"] == final["answer"]
    with pytest.raises(ValueError, match="not written"):
        stored_json(Question.model_validate(facade.json()))
    stored = app.state.questions.get(project, final["id"])
    assert not stored.projection_scope
    assert stored.answer.reason_shown == "private planning commentary"
    assert source_queries.sql == []


def test_agent_source_frame_carries_partial_scope_marker_without_hiding_rows():
    from packages.apps.answerer.tests.test_agent_observer_frame import Harness

    harness = Harness(source=False)
    harness.spoken = lambda version, scope: False
    harness.scope = DataScope(tables=frozenset({"dw.allowed"}))
    harness.turn.scope = AnsweredScope.of(harness.scope)
    harness.question = harness.question.model_copy(
        update={
            "status": "answered",
            "answered_within": AnsweredScope.of(EVERYTHING),
            "answer": Answer(
                question=harness.question.question,
                status="answered",
                sql="SELECT n FROM dw.allowed",
                columns=["n"],
                rows=[["7"]],
                knowledge_version=1,
                reason_shown="private prior-scope reason",
                document_definitions={},
            ),
        }
    )
    frame = asyncio.run(harness.candidate())
    assert frame.question.projection_scope and not frame.question.withheld
    assert frame.question.answer.rows == [["7"]]
    assert frame.question.answer.reason_shown == ""
