"""REST reads use today's scope without rewriting the stored membership calculation."""

import pytest

from application.projects.access import Role
from application.questions.question_store import Conversation, Question, stored_json
from core.knowledge.model import STORED
from packages.application.tests.test_answer_membership_scope import (
    FULL_SQL,
    TABLES,
    B,
    C,
    membership_question,
)
from packages.application.tests.test_answer_scope import LEGACY, kept_to


@pytest.fixture
def saved(app, client, as_user, monkeypatch):
    repository = app.state.questions._repository
    monkeypatch.setattr(repository, "_membership_writes", True)
    project = client.post("/projects", json={"name": "synthetic"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    app.state.projects.set_scope(project, "vera", kept_to(*TABLES), actor="alice")
    # These contract fixtures use legacy SQL names. No analysis/model/source request is made.
    monkeypatch.setattr(app.state.question_runner, "relations", lambda project: LEGACY)
    question = membership_question().model_copy(update={"project_id": project})
    app.state.conversations.put(
        Conversation(
            id=question.conversation_id,
            project_id=project,
            title="분류별 건수",
            created_by="vera",
            created_at=question.asked_at,
            updated_at=question.asked_at,
        )
    )
    # Exercise the same stored JSON decoding, then the repository, not a ready-made REST body.
    restored = Question.model_validate_json(stored_json(question), context=STORED)
    app.state.questions.put(restored)
    monkeypatch.setattr(repository, "_membership_writes", False)
    return restored


def read(client, as_user, question, listing):
    tail = (
        f"conversations/{question.conversation_id}/questions"
        if listing
        else f"questions/{question.id}"
    )
    response = client.get(f"/projects/{question.project_id}/{tail}", headers=as_user("vera"))
    assert response.status_code == 200, response.text
    body = response.json()
    return body["questions"][0] if listing else body


@pytest.mark.parametrize("listing", [False, True], ids=["question", "conversation"])
def test_rest_rechecks_membership_metadata_and_never_saves_the_projected_answer(
    app, client, as_user, saved, listing
):
    original = stored_json(app.state.questions.get(saved.project_id, saved.id))
    allowed = read(client, as_user, saved, listing)
    assert allowed["answer"]["read"]["membership"]["version"] == 1
    assert allowed["answer"]["spec"]["dimensions"][0]["membership"]["bridge"]["table"] == B

    app.state.projects.set_scope(
        saved.project_id, "vera", kept_to(*(t for t in TABLES if t != C)), actor="alice"
    )
    narrowed = read(client, as_user, saved, listing)
    assert narrowed["withheld"] == ""
    assert narrowed["answer"]["rows"] == allowed["answer"]["rows"]
    assert narrowed["answer"]["read"] is None
    assert narrowed["answer"]["spec"] is None
    assert narrowed["answer"]["estimate"] is None
    assert narrowed["answer"]["notes"] == allowed["answer"]["notes"]
    assert C not in str(narrowed)
    assert stored_json(app.state.questions.get(saved.project_id, saved.id)) == original

    app.state.projects.set_scope(saved.project_id, "vera", kept_to(*TABLES), actor="alice")
    restored = read(client, as_user, saved, listing)
    assert restored["answer"]["read"] == allowed["answer"]["read"]
    assert restored["answer"]["spec"] == allowed["answer"]["spec"]


@pytest.mark.parametrize("listing", [False, True], ids=["question", "conversation"])
def test_rest_withholds_the_result_when_a_membership_input_is_no_longer_readable(
    app, client, as_user, saved, listing
):
    original = app.state.questions.get(saved.project_id, saved.id)
    original.answer = original.answer.model_copy(update={"sql": FULL_SQL})
    app.state.questions.put(original)
    app.state.projects.set_scope(
        saved.project_id, "vera", kept_to(*(t for t in TABLES if t != B)), actor="alice"
    )
    shown = read(client, as_user, saved, listing)
    assert shown["withheld"] == "access.narrowed"
    assert shown["answer"] is None
    assert app.state.questions.get(saved.project_id, saved.id).answer.read.membership is not None


@pytest.mark.parametrize("listing", [False, True], ids=["question", "conversation"])
def test_permission_change_during_response_preparation_still_removes_membership_references(
    app, client, as_user, saved, listing, monkeypatch
):
    from knoria_api import questions

    def narrowed(held, load):
        app.state.projects.set_scope(
            saved.project_id, "vera", kept_to(*(t for t in TABLES if t != B)), actor="alice"
        )
        return held

    monkeypatch.setattr(questions, "with_population", narrowed)
    shown = read(client, as_user, saved, listing)
    assert shown["answer"]["read"] is None
    assert shown["answer"]["spec"] is None
    assert shown["answer"]["estimate"] is None
    assert B not in str(shown)
    assert app.state.questions.get(saved.project_id, saved.id).answer.read.membership is not None
