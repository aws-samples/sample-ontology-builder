from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from application.questions.agent_models import TurnInput
from application.questions.question_store import AnsweredScope, Conversation, Question
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import Clarification, Option
from packages.apps.api.tests.test_question_parts import project


@pytest.fixture
def batch_pending(app, client, as_user, scoped):
    project_id = project(client, as_user, scoped)
    app.state.agent_chat = True
    now = datetime.now(UTC)
    app.state.conversations.put(
        Conversation(
            id="batch-conversation",
            project_id=project_id,
            title="Batch choices",
            created_by="alice",
            created_at=now,
            updated_at=now,
        )
    )
    found = []
    for index in range(2):
        clarification = Clarification(
            kind="choice",
            term=f"Scope {index}",
            question=f"Choose scope {index}",
            options=[
                Option(label="Default", meaning="Keep default"),
                Option(label="Available records", meaning="Read available records"),
            ],
        )
        q = Question(
            id=f"batch-child-{index}",
            project_id=project_id,
            conversation_id="batch-conversation",
            question=f"Read records {index}",
            asked_by="alice",
            asked_at=now,
            parent_id="batch-parent",
            agent_turn_id="previous-agent",
            status="needs_clarification",
            answered_within=AnsweredScope.of(EVERYTHING),
            answer=Answer(
                question=f"Read records {index}",
                status="needs_clarification",
                clarification=clarification,
                knowledge_version=1,
            ),
        )
        app.state.questions.put(q)
        found.append(q)
    return project_id, found


def payload(questions):
    items = [
        {
            "question_id": q.id,
            "knowledge_version": q.answer.knowledge_version,
            "clarification": q.answer.clarification.model_dump(),
            "scope_selection": None,
            "reply": {"option": index},
        }
        for index, q in enumerate(questions)
    ]
    return {
        "request_id": "batch-request-id-0001",
        "question": "Read selected records",
        "conversation_id": "batch-conversation",
        "reply_to": questions[0].id,
        "reply": items[0]["reply"],
        "reply_batch": items,
    }


def test_all_choices_are_validated_before_one_turn_is_reserved(app, client, as_user, batch_pending):
    p, questions = batch_pending
    body = payload(questions)
    body["reply_batch"][1]["clarification"]["question"] = "Stale choice"
    bad = client.post(f"/projects/{p}/chat/turns", headers=as_user("alice"), json=body)
    assert bad.status_code == 409, bad.text
    assert app.state.agent_service.turns.list(p, "batch-conversation", "alice") == []
    assert all(app.state.questions.get(p, q.id).status == "needs_clarification" for q in questions)

    accepted = client.post(
        f"/projects/{p}/chat/turns", headers=as_user("alice"), json=payload(questions)
    )
    assert accepted.status_code == 202, accepted.text
    turn = app.state.agent_service.get(p, accepted.json()["turn"]["id"], "alice")
    assert [item.question_id for item in turn.reply_batch] == [q.id for q in questions]
    assert all(app.state.questions.get(p, q.id).status == "needs_clarification" for q in questions)
    again = client.post(
        f"/projects/{p}/chat/turns", headers=as_user("alice"), json=payload(questions)
    )
    assert again.status_code == 202 and again.json()["turn"]["id"] == turn.id
    different = payload(questions)
    different["reply_batch"][1]["reply"] = {"option": 0}
    conflict = client.post(f"/projects/{p}/chat/turns", headers=as_user("alice"), json=different)
    assert conflict.status_code == 409


@pytest.mark.parametrize(
    "change", ["wrong-family", "wrong-owner", "already-answered", "scope-narrowed"]
)
def test_invalid_batch_never_accepts_its_first_item(app, client, as_user, batch_pending, change):
    p, questions = batch_pending
    q = app.state.questions.get(p, questions[1].id)
    if change == "wrong-family":
        q.agent_turn_id = "another-agent"
    elif change == "wrong-owner":
        q.asked_by = "other-user"
    elif change == "already-answered":
        q.status = "clarified"
    else:
        app.state.projects.set_scope(p, "alice", DataScope(tables=frozenset()))
    app.state.questions.put(q)
    result = client.post(
        f"/projects/{p}/chat/turns", headers=as_user("alice"), json=payload(questions)
    )
    assert result.status_code in {403, 404, 409, 422}, result.text
    assert app.state.agent_service.turns.list(p, "batch-conversation", "alice") == []
    assert app.state.questions.get(p, questions[0].id).status == "needs_clarification"


def test_batch_validation_is_strict_without_changing_single_reply(batch_pending):
    _, questions = batch_pending
    body = payload(questions)
    for mutate in (
        lambda b: b.update(reply_batch=b["reply_batch"][:1]),
        lambda b: b.update(reply_batch=[b["reply_batch"][0], b["reply_batch"][0]]),
        lambda b: b.update(reply={"option": 1}),
    ):
        import copy

        changed = copy.deepcopy(body)
        mutate(changed)
        with pytest.raises(ValidationError):
            TurnInput.model_validate(changed)
    assert not TurnInput.model_validate(
        {k: v for k, v in body.items() if k != "reply_batch"}
    ).reply_batch


def test_changed_active_knowledge_rejects_the_batch_before_any_reply(
    app, client, as_user, batch_pending, monkeypatch
):
    p, questions = batch_pending
    monkeypatch.setattr("application.questions.agent_service.same_knowledge", lambda *_: False)
    result = client.post(
        f"/projects/{p}/chat/turns", headers=as_user("alice"), json=payload(questions)
    )
    assert result.status_code == 409
    assert app.state.agent_service.turns.list(p, "batch-conversation", "alice") == []
    assert all(app.state.questions.get(p, q.id).status == "needs_clarification" for q in questions)
