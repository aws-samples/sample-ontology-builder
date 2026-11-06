"""Private checkpoints avoid repeated writes without skipping public access changes."""

import pytest

from application.documents.source_knowledge import unit
from application.questions.question_store import AnsweredScope
from application.refusals import Refused
from core.query.firewall import DataScope
from core.query.spec import Clarification
from knoria_api.agent_run import validate_sources
from packages.apps.answerer.tests.test_agent import create
from packages.apps.answerer.tests.test_source_answer_continuity import document, project


def running(app, client, as_user):
    p = project(app, client, as_user)
    app.state.agent_chat = True
    receipt = create(client, as_user, p)
    service = app.state.agent_service
    return service, service.claim(service.get(p, receipt["turn"]["id"], "alice"))


def counted_questions(monkeypatch, questions):
    calls = {"get": 0, "put": 0}
    original_get, original_put = questions.get, questions.put

    def get(*args, **kwargs):
        calls["get"] += 1
        return original_get(*args, **kwargs)

    def put(*args, **kwargs):
        calls["put"] += 1
        return original_put(*args, **kwargs)

    monkeypatch.setattr(questions, "get", get)
    monkeypatch.setattr(questions, "put", put)
    return calls, original_get


def test_private_checkpoints_do_not_rewrite_the_unchanged_question(
    app, client, as_user, monkeypatch
):
    service, turn = running(app, client, as_user)
    before = service.questions.get(turn.project_id, turn.id)
    calls, read = counted_questions(monkeypatch, service.questions)
    for index in range(5):
        turn.draft = f"In-progress text {index}"
        turn.model_calls += 1
        turn.advance("documents", f"read-{index}")
        service.save(turn)
    assert calls == {"get": 5, "put": 0}
    assert read(turn.project_id, turn.id).rev == before.rev
    assert service.turns.get(turn.project_id, turn.id).model_calls == turn.model_calls
    # The child card is a real public change, still projected immediately.
    turn.question_ids = ["new-result-card"]
    service.save(turn)
    assert calls == {"get": 7, "put": 1}
    assert read(turn.project_id, turn.id).parts == ["new-result-card"]


@pytest.mark.parametrize("state", ["cancelled-by-user", "clarified-by-user"])
def test_unchanged_projection_preserves_user_cancellation_and_answered_clarification(
    app, client, as_user, monkeypatch, state
):
    service, turn = running(app, client, as_user)
    if state == "clarified-by-user":
        turn.status = "completed"
        turn.clarification = Clarification(term="period", question="Which period?")
        turn.text = turn.clarification.question
        service.project(turn)
    current = service.questions.get(turn.project_id, turn.id)
    changes = (
        {"cancel_requested": True} if state == "cancelled-by-user" else {"status": "clarified"}
    )
    service.questions.put(current.model_copy(update=changes))
    current = service.questions.get(turn.project_id, turn.id)
    calls, read = counted_questions(monkeypatch, service.questions)
    service.project(turn)
    assert calls == {"get": 1, "put": 0}
    kept = read(turn.project_id, turn.id)
    assert kept == current and kept.rev == current.rev


def test_scope_only_projection_changes_are_written_even_when_public_content_is_unchanged(
    app, client, as_user
):
    service, turn = running(app, client, as_user)
    before = service.questions.get(turn.project_id, turn.id)
    turn.scope = AnsweredScope.of(DataScope(tables=frozenset({"visible-table"})))
    service.project(turn)
    after = service.questions.get(turn.project_id, turn.id)
    # Public content is unchanged; the new write revision must still reach clients.
    assert after.model_dump() == before.model_dump() | {"revision": before.rev + 1}
    assert after.answered_within != before.answered_within
    assert after.answered_within == turn.scope and after.rev == before.rev + 1
    # Once the protected scope matches, another projection is genuinely unchanged.
    service.project(turn)
    repeated = service.questions.get(turn.project_id, turn.id)
    assert repeated == after and repeated.rev == after.rev


def test_a_checkpoint_repairs_a_missing_question_projection(app, client, as_user, monkeypatch):
    service, turn = running(app, client, as_user)
    service.questions.remove(turn.project_id, turn.id)
    calls, read = counted_questions(monkeypatch, service.questions)
    service.project(turn)
    assert calls == {"get": 1, "put": 1}
    assert read(turn.project_id, turn.id) == turn.display()


@pytest.mark.parametrize("block_kind", ["document", "unit"])
def test_source_validation_lists_block_keys_once_and_refreshes_them_on_the_next_check(
    app, client, as_user, monkeypatch, block_kind
):
    _service, turn = running(app, client, as_user)
    docs = [document(app, turn.project_id, id=f"source-{index}") for index in range(20)]
    turn.source_revisions = {
        doc.id: {"analysis_version": 1, "claims_withheld": False} for doc in docs
    }
    store = app.state.source_knowledge
    original_get, original_page = store.records.get, store.records.page
    calls = {"get": 0, "page": 0}

    def get(project_id, key):
        if key.startswith(("SOURCE_BLOCK#", "SOURCE_UNIT_BLOCK#")):
            calls["get"] += 1
        return original_get(project_id, key)

    def page(project_id, prefix, *args, **kwargs):
        if prefix in {"SOURCE_BLOCK#", "SOURCE_UNIT_BLOCK#"}:
            calls["page"] += 1
        return original_page(project_id, prefix, *args, **kwargs)

    monkeypatch.setattr(store.records, "get", get)
    monkeypatch.setattr(store.records, "page", page)
    validate_sources(app.state, turn)
    assert calls == {"get": 0, "page": 2}
    # No cross-check cache: a new document- or unit-level rejection fences the next
    # check, while a pin that already withheld derived claims may still use originals.
    doc = docs[0]
    key = "SOURCE_BLOCK#" + doc.id if block_kind == "document" else "SOURCE_UNIT_BLOCK#" + unit(doc)
    store.records.transact(turn.project_id, {key: None}, {key: {"reason": "withdrawn"}})
    with pytest.raises(Refused, match="버전이나 판단"):
        validate_sources(app.state, turn)
    assert calls == {"get": 0, "page": 4}
    turn.source_revisions[doc.id]["claims_withheld"] = True
    validate_sources(app.state, turn)
    assert calls == {"get": 0, "page": 6}
