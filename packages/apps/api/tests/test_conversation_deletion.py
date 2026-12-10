"""A conversation is deleted by the person who started it or an owner: its turns and the
answers in it go; what the project learned from it (examples, reference cases, words it
taught) stays and is said. Refused while it is answering, and run again it finishes a
deletion stopped part way."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from application.knowledge.evaluation_models import ReferenceCase
from application.projects.access import Role
from application.questions.agent_models import AgentTurn
from application.questions.agent_store import CLAIM_SECONDS, supersede_stalled
from application.questions.question_store import (
    AnsweredScope,
    Conversation,
    KnowledgeAdded,
    Question,
    new_id,
)
from application.questions.verified_store import VerifiedQuery
from core.query.answer import Answer


def now() -> datetime:
    """The time of the call, not of the module's import: a question running since a time
    read at collection is past its deadline (deadlines.QUESTION_DEADLINE) once the suite
    has run longer than that before this module's tests, and reads as failed then."""
    return datetime.now(UTC)


@pytest.fixture
def project_id(client, as_user, app):
    made = client.post("/projects", json={"name": "p"}, headers=as_user("owner")).json()["id"]
    app.state.projects.add_member(made, "mia", Role.VIEWER)
    app.state.projects.add_member(made, "vera", Role.EDITOR)
    return made


def conversation(app, project_id: str, user: str = "mia") -> Conversation:
    made = Conversation(
        id=new_id("conversation"),
        project_id=project_id,
        title="7월 매출",
        created_by=user,
        created_at=now(),
        updated_at=now(),
    )
    app.state.conversations.put(made)
    return made


def asked(app, held: Conversation, status: str = "answered", **more) -> Question:
    question = Question(
        id=new_id("question"),
        project_id=held.project_id,
        conversation_id=held.id,
        question="7월 매출",
        asked_by=held.created_by,
        asked_at=now(),
        status=status,
        answer=Answer(
            question="7월 매출",
            status="answered",
            sql="SELECT 1",
            engine="direct",
            knowledge_version=1,
        )
        if status == "answered"
        else None,
        **more,
    )
    app.state.questions.put(question)
    return question


def turn(
    app, held: Conversation, status: str = "completed", deadline=None, created_at=None
) -> AgentTurn:
    made = AgentTurn(
        id=new_id("question"),
        project_id=held.project_id,
        user=held.created_by,
        request_id=new_id("request"),
        conversation_id=held.id,
        question="7월 매출",
        model_id="m",
        created_at=created_at or now(),
        deadline=deadline or now() + timedelta(minutes=15),
        scope=AnsweredScope(),
        status=status,
    )
    return app.state.agent_service.turns.create(made)


def delete(client, project_id: str, conversation_id: str, headers):
    return client.delete(f"/projects/{project_id}/conversations/{conversation_id}", headers=headers)


def listed(client, project_id: str, headers) -> list[str]:
    said = client.get(f"/projects/{project_id}/conversations", headers=headers).json()
    return [c["id"] for c in said["conversations"]]


def test_rename_persists_without_changing_activity_and_can_be_deleted(
    app, client, project_id, as_user
):
    held = conversation(app, project_id)
    question = asked(app, held)
    url = f"/projects/{project_id}/conversations/{held.id}"
    result = client.patch(url, json={"title": "  월별 매출 분석  "}, headers=as_user("mia"))
    assert result.status_code == 200, result.text
    assert result.json()["title"] == "월별 매출 분석"
    # A worker finishing an earlier request must not overwrite the chosen name.
    app.state.conversations.put(held.model_copy(update={"updated_at": now()}))
    read = client.get(f"/projects/{project_id}/conversations", headers=as_user("mia")).json()
    assert read["conversations"][0]["title"] == "월별 매출 분석"
    assert app.state.questions.get(project_id, question.id) == question
    assert delete(client, project_id, held.id, as_user("mia")).status_code == 200
    assert client.patch(url, json={"title": "삭제 후"}, headers=as_user("mia")).status_code == 404


@pytest.mark.parametrize("title", ["", "   ", "a" * 121, None])
def test_rename_rejects_invalid_names(app, client, project_id, as_user, title):
    held = conversation(app, project_id)
    result = client.patch(
        f"/projects/{project_id}/conversations/{held.id}",
        json={"title": title},
        headers=as_user("mia"),
    )
    assert result.status_code == 422
    assert app.state.conversations.get(project_id, held.id).title == held.title


def test_rename_requires_starter_or_owner(app, client, project_id, as_user):
    held = conversation(app, project_id)
    url = f"/projects/{project_id}/conversations/{held.id}"
    for user, status in [("stranger", 404), ("vera", 403), ("owner", 200)]:
        assert (
            client.patch(url, json={"title": "이름 변경"}, headers=as_user(user)).status_code
            == status
        )


def test_its_starter_deletes_it_with_its_answers_and_turns(app, client, project_id, as_user):
    held = conversation(app, project_id)
    other = conversation(app, project_id)
    answered = asked(app, held)
    clarified = asked(app, held, status="needs_clarification")
    agent = turn(app, held)
    elsewhere = asked(app, other)
    assert set(listed(client, project_id, as_user("mia"))) == {held.id, other.id}

    said = delete(client, project_id, held.id, as_user("mia"))

    assert said.status_code == 200, said.text
    assert said.json() == {
        "id": held.id,
        "questions_deleted": 2,
        "turns_deleted": 1,
        "kept": {"questions": [], "verified": [], "references": [], "knowledge_changes": []},
    }
    assert listed(client, project_id, as_user("mia")) == [other.id]
    for gone in (answered, clarified):
        assert app.state.questions.get(project_id, gone.id) is None
    assert app.state.agent_service.turns.get(project_id, agent.id) is None
    read = client.get(
        f"/projects/{project_id}/conversations/{held.id}/questions", headers=as_user("mia")
    )
    assert read.status_code == 404
    # Another conversation of theirs is untouched.
    assert app.state.questions.get(project_id, elsewhere.id) is not None


def test_an_owner_deletes_a_member_s_conversation_another_member_may_not(
    app, client, project_id, as_user
):
    held = conversation(app, project_id)
    asked(app, held)
    refused = delete(client, project_id, held.id, as_user("vera"))
    assert refused.status_code == 403
    assert delete(client, project_id, held.id, as_user("stranger")).status_code == 404
    assert listed(client, project_id, as_user("mia")) == [held.id]

    assert delete(client, project_id, held.id, as_user("owner")).status_code == 200
    assert listed(client, project_id, as_user("mia")) == []


def test_a_conversation_not_there_is_not_found(client, project_id, as_user):
    assert delete(client, project_id, "conversation-none", as_user("mia")).status_code == 404


def test_it_is_refused_while_a_question_or_a_turn_of_it_runs(app, client, project_id, as_user):
    held = conversation(app, project_id)
    running = asked(app, held, status="running", started_at=now())
    said = delete(client, project_id, held.id, as_user("mia"))
    assert said.status_code == 409
    assert "삭제할 수 없습니다" in said.json()["detail"]
    assert listed(client, project_id, as_user("mia")) == [held.id]
    assert app.state.questions.get(project_id, running.id) is not None

    again = conversation(app, project_id)
    turn(app, again, status="running")
    assert delete(client, project_id, again.id, as_user("mia")).status_code == 409
    assert again.id in listed(client, project_id, as_user("mia"))


def test_a_turn_taken_in_and_not_yet_started_holds_it(app, client, project_id, as_user):
    held = conversation(app, project_id)
    turn(app, held, status="queued")
    assert delete(client, project_id, held.id, as_user("mia")).status_code == 409


def test_a_turn_no_runner_started_ended_by_the_next_question_does_not_hold_it(
    app, client, project_id, as_user
):
    held = conversation(app, project_id)
    taken = turn(
        app,
        held,
        status="queued",
        created_at=now() - timedelta(seconds=CLAIM_SECONDS + 1),
    )
    turns = app.state.agent_service.turns
    assert supersede_stalled(turns, held.created_by, now()) is not None
    assert turns.get(project_id, taken.id).status == "failed"
    assert delete(client, project_id, held.id, as_user("mia")).status_code == 200


def test_a_turn_left_past_its_deadline_does_not_hold_it(app, client, project_id, as_user):
    held = conversation(app, project_id)
    turn(app, held, status="running", deadline=now() - timedelta(minutes=10))
    assert delete(client, project_id, held.id, as_user("mia")).status_code == 200


def test_what_the_project_learned_from_it_is_kept_and_said(app, client, project_id, as_user):
    held = conversation(app, project_id)
    confirmed = asked(app, held)
    referenced = asked(app, held)
    taught = asked(
        app, held, knowledge_added=KnowledgeAdded(term="AU", meaning="활성", change_id="change-1")
    )
    plain = asked(app, held)
    example = VerifiedQuery(
        id="verified-1",
        project_id=project_id,
        question=confirmed.question,
        sql="SELECT 1",
        tables=["game_dw.sales_txn"],
        engine="direct",
        question_id=confirmed.id,
        confirmed_by="vera",
        confirmed_at=now(),
        knowledge_version=1,
    )
    app.state.question_runner.verified.put(example)
    app.state.questions.put(
        app.state.questions.get(project_id, confirmed.id).model_copy(
            update={"verified_id": example.id}
        )
    )
    case = ReferenceCase(
        id="case-1",
        project_id=project_id,
        title="7월 매출",
        question=referenced.question,
        checks=[{"kind": "status", "value": "answered"}],
        origin_question=referenced.id,
        created_by="vera",
        updated_at=now(),
    )
    app.state.evaluations.save_case(case, 0)

    said = delete(client, project_id, held.id, as_user("mia"))

    assert said.status_code == 200, said.text
    assert said.json()["kept"] == {
        "questions": sorted([confirmed.id, referenced.id]),
        "verified": ["verified-1"],
        "references": ["case-1"],
        "knowledge_changes": ["change-1"],
    }
    assert said.json()["questions_deleted"] == 2
    assert app.state.questions.get(project_id, plain.id) is None
    assert app.state.questions.get(project_id, taught.id) is None
    # The example and the case keep working, and the questions they name are still
    # there, taken out of the deleted conversation (no write of theirs fails on it).
    still = app.state.question_runner.verified.get(project_id, "verified-1")
    assert still == example.model_copy(update={"revision": still.revision})
    assert app.state.evaluations.case(project_id, "case-1") is not None
    for kept in (confirmed, referenced):
        found = app.state.questions.get(project_id, kept.id)
        assert found is not None and found.conversation_id == ""
        read = client.get(f"/projects/{project_id}/questions/{kept.id}", headers=as_user("mia"))
        assert read.status_code == 200
    examples = client.get(f"/projects/{project_id}/verified", headers=as_user("vera")).json()
    assert [v["id"] for v in examples["verified"]] == ["verified-1"]


def test_a_deletion_stopped_part_way_is_hidden_and_finished_by_a_retry(
    app, client, project_id, as_user, monkeypatch
):
    held = conversation(app, project_id)
    first, second = asked(app, held), asked(app, held)
    agent = turn(app, held)
    deletions = app.state.conversation_deletions
    dropped = deletions.drop_question

    def crash(*args):
        raise RuntimeError("stopped")

    monkeypatch.setattr(deletions, "drop_question", crash)
    stopped = TestClient(app, raise_server_exceptions=False)
    assert delete(stopped, project_id, held.id, as_user("mia")).status_code == 500
    # Hidden at once: listed nowhere, though its questions are not purged yet.
    assert listed(client, project_id, as_user("mia")) == []
    assert app.state.questions.get(project_id, first.id) is not None
    assert deletions.deleted(project_id, held.id) is not None

    monkeypatch.setattr(deletions, "drop_question", dropped)
    again = delete(client, project_id, held.id, as_user("mia"))
    assert again.status_code == 200, again.text
    assert again.json()["questions_deleted"] == 2 and again.json()["turns_deleted"] == 1
    for gone in (first, second):
        assert app.state.questions.get(project_id, gone.id) is None
    assert app.state.agent_service.turns.get(project_id, agent.id) is None
    # Done, it is done: a third time deletes nothing and says so.
    done = delete(client, project_id, held.id, as_user("mia"))
    assert done.status_code == 200
    assert done.json()["questions_deleted"] == 0 and done.json()["turns_deleted"] == 0
    assert delete(client, project_id, held.id, as_user("vera")).status_code == 403
