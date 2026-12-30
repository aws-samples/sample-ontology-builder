from datetime import UTC, date, datetime
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest

from application.questions.question_intake import ClarificationReply, replied
from application.questions.question_store import AnsweredScope, Conversation, Question, update
from application.refusals import Refused
from core.query.answer import MOST_PARTS, Answer, _split
from core.query.firewall import EVERYTHING, DataScope
from packages.apps.api.tests.test_question_parts import project

OFFERED = MOST_PARTS + 3


@pytest.fixture
def offer(app, client, as_user, scoped):
    project_id = project(client, as_user, scoped)
    runner = app.state.question_runner
    runner.split_questions = True
    now = datetime.now(UTC)
    app.state.conversations.put(
        Conversation(
            id="scope-c",
            project_id=project_id,
            title="Scopes",
            created_by="alice",
            created_at=now,
            updated_at=now,
        )
    )
    original = Question(
        id="scope-original",
        project_id=project_id,
        conversation_id="scope-c",
        question="I am userId-0764. Compare the device scopes.",
        asked_by="alice",
        asked_at=now,
        status="needs_clarification",
        person_words="I am userId-0764. Compare the device scopes.",
        asked_as="userId-0764",
        reference_day=date(2026, 10, 30),
        answered_within=AnsweredScope.of(EVERYTHING),
    )
    original.answer = _split(
        Answer(question=original.question, status="running", knowledge_version=1),
        [f"Saved scope {i}" for i in range(OFFERED)],
        True,
    )
    app.state.questions.put(original)
    return original


def reply_to(app, original, indices, *, id=""):
    return replied(
        app.state.projects,
        app.state.conversations,
        app.state.questions,
        original.project_id,
        original.id,
        "alice",
        ClarificationReply(
            scope_selection_id=original.answer.scope_selection.id, selected_parts=indices
        ),
        names=app.state.question_runner.relations(original.project_id),
        again_id=id,
    )


def test_ten_selected_queries_execute_once_in_two_lanes_without_parent_interpretation(
    app, client, as_user, offer, monkeypatch
):
    runner = app.state.question_runner
    runner.parts_together = True
    barrier = Barrier(2, timeout=5)
    lock = Lock()
    seen = []
    active, peak = 0, 0

    def ask(project_id, text, snapshot, *_args, **_kwargs):
        nonlocal active, peak
        with lock:
            seen.append(text)
            active += 1
            peak = max(peak, active)
        barrier.wait()
        with lock:
            active -= 1
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["n"],
            rows=[["1"]],
        )

    monkeypatch.setattr(runner, "ask", ask)
    monkeypatch.setattr(runner, "_learn", lambda *_: pytest.fail("scope choices are not terms"))
    response = client.post(
        f"/projects/{offer.project_id}/questions/{offer.id}/reply",
        headers=as_user("alice"),
        json={
            "scope_selection_id": offer.answer.scope_selection.id,
            "selected_parts": [10, 6, 4, 9, 2, 8, 5, 3, 7, 1],
        },
    )
    assert response.status_code == 202, response.text
    parent = app.state.questions.get(offer.project_id, response.json()["id"])
    assert parent.status == "split"
    assert parent.term_answer.selected_parts == list(range(1, OFFERED))
    children = [app.state.questions.get(offer.project_id, id) for id in parent.parts]
    assert [q.question for q in children] == [f"Saved scope {i}" for i in range(1, OFFERED)]
    assert sorted(seen) == sorted(q.question for q in children) and peak == 2
    assert all(q.status == "answered" for q in children)
    # More than are run without asking: each waits as long as its place says.
    assert [q.part_index for q in children] == list(range(OFFERED - 1))
    assert all(
        (q.person_words, q.asked_as, q.reference_day)
        == (f"{offer.person_words}\n{q.question}", offer.asked_as, offer.reference_day)
        for q in children
    )
    assert parent.knowledge_added is None and parent.applied_answer is None


def test_replay_keeps_the_exact_selection_and_rejects_different_indices(app, offer):
    accepted = reply_to(app, offer, [4, 1], id="fixed-reply")
    assert reply_to(app, offer, [1, 4], id="fixed-reply").id == accepted.id
    with pytest.raises(Refused, match="같은 실행 ID"):
        reply_to(app, offer, [1, 5], id="fixed-reply")


@pytest.mark.parametrize("indices", [[OFFERED], [15]])
def test_unknown_indices_leave_the_original_question_available(app, offer, indices):
    with pytest.raises(Refused) as error:
        reply_to(app, offer, indices)
    assert error.value.status_code == 422
    assert app.state.questions.get(offer.project_id, offer.id).status == "needs_clarification"


def test_scope_narrowing_rejects_intake_without_creating_a_reply(app, offer):
    app.state.projects.set_scope(offer.project_id, "alice", DataScope(tables=frozenset()))
    with pytest.raises(Refused) as error:
        reply_to(app, offer, [0])
    assert error.value.status_code == 404
    assert len(app.state.questions.in_conversation(offer.project_id, offer.conversation_id)) == 1


@pytest.mark.parametrize(
    "fault", ["selection", "owner", "conversation", "knowledge", "text", "scope"]
)
def test_worker_rechecks_saved_choice_and_current_authority(app, offer, monkeypatch, fault):
    accepted = reply_to(app, offer, [0, 1])
    runner = app.state.question_runner
    snapshot = runner.snapshot(offer.project_id, "alice")
    current = app.state.questions.get(offer.project_id, offer.id)
    if fault == "selection":
        accepted.term_answer.scope_selection_id = "0" * 64
    elif fault == "owner":
        current.asked_by = "other"
    elif fault == "conversation":
        current.conversation_id = "another"
    elif fault == "knowledge":
        monkeypatch.setattr(
            "application.questions.question_runner.same_knowledge", lambda *_: False
        )
    elif fault == "text":
        current.answer.scope_selection.parts[0] = current.answer.scope_selection.parts[
            0
        ].model_copy(update={"question": "tampered"})
    elif fault == "scope":
        app.state.projects.set_scope(offer.project_id, "alice", DataScope(tables=frozenset()))
    if fault in {"owner", "conversation", "text"}:
        app.state.questions.put(current)
    with pytest.raises(Refused):
        runner._selected_scopes(
            accepted, snapshot, EVERYTHING, SimpleNamespace(requested=lambda: False)
        )


def test_cancelled_selection_starts_no_child_queries(app, offer, monkeypatch):
    accepted = reply_to(app, offer, [0, 1, 2, 3, 4, 5])
    update(
        app.state.questions,
        offer.project_id,
        accepted.id,
        lambda q: q.model_copy(update={"cancel_requested": True}),
    )
    monkeypatch.setattr(
        app.state.question_runner,
        "ask",
        lambda *_args, **_kwargs: pytest.fail("cancelled selection executed"),
    )
    app.state.question_runner.run({"project_id": offer.project_id, "question_id": accepted.id})
    stopped = app.state.questions.get(offer.project_id, accepted.id)
    assert stopped.status == "cancelled" and stopped.parts == []


@pytest.mark.parametrize("selected", [False, True])
def test_only_explicit_saved_scope_counts_as_the_persons_service_choice(app, offer, selected):
    from core.query.asker import asked_as_person, asker
    from core.query.service_choice import asked_by_person, person_words, service_choice
    from packages.core.tests.test_service_choice import OLD, counting, knowing

    parent = reply_to(app, offer, [0]) if selected else offer
    text = "Bravo 보안 패치 2024년 이전 단말 수"
    [part] = app.state.question_runner._parts(parent, [text])
    assert part.asked_as == "userId-0764"
    assert app.state.projects.scope_of(offer.project_id, "alice") == EVERYTHING
    with asked_by_person(part.person_words), asked_as_person(part.asked_as):
        _, asked, note = service_choice(
            knowing(),
            counting("bravo", patched_before=OLD),
            part.question,
            person=person_words(),
        )
        assert asker() == "userId-0764"
    assert asked is None
    if selected:
        assert note is None
        assert part.person_words == f"{offer.person_words}\n{text}"
    else:
        assert note.code == "service.assumed"
        assert part.person_words == offer.person_words


def test_legacy_overflow_read_can_submit_and_execute_its_five_saved_queries(
    app, client, as_user, offer, monkeypatch
):
    from packages.core.tests.test_scope_selection import legacy_overflow

    raw = legacy_overflow([f"Saved legacy query {i}" for i in range(5)])
    raw["question"] = raw["clarification"]["term"] = offer.question
    raw["knowledge_version"] = 1
    historical_text = raw["message"]
    offer.answer = Answer.model_validate(raw)
    app.state.questions.put(offer)
    seen = []

    def ask(_project, text, snapshot, *_args, **_kwargs):
        seen.append(text)
        return Answer(question=text, status="answered", knowledge_version=snapshot.version)

    monkeypatch.setattr(app.state.question_runner, "ask", ask)
    read = client.get(
        f"/projects/{offer.project_id}/questions/{offer.id}", headers=as_user("alice")
    ).json()
    form = read["answer"]["scope_selection"]
    assert read["answer"]["message"] == historical_text
    assert len(form["parts"]) == 5
    replied = client.post(
        f"/projects/{offer.project_id}/questions/{offer.id}/reply",
        headers=as_user("alice"),
        json={"scope_selection_id": form["id"], "selected_parts": list(range(5))},
    )
    assert replied.status_code == 202, replied.text
    parent = app.state.questions.get(offer.project_id, replied.json()["id"])
    assert parent.status == "split" and len(parent.parts) == 5
    assert sorted(seen) == sorted(raw["spec"]["parts"])
    again = client.post(
        f"/projects/{offer.project_id}/questions/{offer.id}/reply",
        headers=as_user("alice"),
        json={"scope_selection_id": form["id"], "selected_parts": [0]},
    )
    assert again.status_code == 409
    assert len(seen) == 5


def test_legacy_scope_metadata_is_not_rehydrated_after_access_redaction(offer):
    from application.questions.answer_scope import within_scope
    from packages.core.tests.test_scope_selection import legacy_overflow

    raw = legacy_overflow()
    raw["question"] = raw["clarification"]["term"] = offer.question
    offer.answer = Answer.model_validate(raw)
    assert offer.answer.scope_selection is not None
    hidden = within_scope(offer, DataScope(tables=frozenset()), lambda _name: None)
    reread = Question.model_validate_json(hidden.model_dump_json())
    assert reread.withheld and reread.answer is None
    assert "Saved legacy query" not in reread.model_dump_json()


def test_split_selection_keeps_the_ordinary_document_edition_it_inherited(app, offer, monkeypatch):
    from application.questions.answer_scope import QuestionReads, within_scope

    receipts = {"document:guide#analysis-2/segment-0@0-30": "current"}
    runner = app.state.question_runner
    original = runner.relations
    monkeypatch.setattr(
        runner, "relations", lambda p: QuestionReads(original(p), lambda: dict(receipts))
    )
    offer.answer.document_definitions = {**receipts, "unrelated#definition": "fixture"}
    app.state.questions.put(offer)
    accepted = reply_to(app, offer, [0, 1])
    finished = runner._selected_scopes(
        accepted,
        runner.snapshot(offer.project_id, "alice"),
        EVERYTHING,
        SimpleNamespace(requested=lambda: False),
    )
    assert finished["answer"].document_definitions == receipts
    result = accepted.model_copy(update=finished)
    assert within_scope(result, EVERYTHING, runner.relations(offer.project_id)).answer is not None
    receipts.clear()
    assert within_scope(result, EVERYTHING, runner.relations(offer.project_id)).answer is None
