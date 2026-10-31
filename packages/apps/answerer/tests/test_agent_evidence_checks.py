"""A fresh complete evidence check is shared by one execution boundary, never cached."""

import asyncio

import pytest

from application.questions.agent_loop import AgentLoop
from application.questions.agent_models import PublishedSection
from application.refusals import Refused
from core.query.firewall import DataScope
from packages.apps.answerer.tests.test_agent import Model, create


@pytest.fixture
def prepared(app, client, as_user, connected):
    app.state.agent_chat = True
    receipt = create(client, as_user, connected)
    service = app.state.agent_service
    turn = service.claim(service.get(connected, receipt["turn"]["id"], "alice"))
    assert turn is not None
    turn.source_scope = turn.scope
    turn.published_sections = [
        PublishedSection(
            id="section", index=0, text="Verified passage", kinds=["source"], references=[]
        )
    ]
    return service, turn


def test_complete_check_does_not_repeat_source_and_section_reads(prepared):
    service, turn = prepared
    checks = []
    service.source_readable = lambda _: pytest.fail("complete check already covers document access")
    service.sections_readable = lambda _: pytest.fail("complete check already covers section pins")

    async def complete(value):
        checks.append(value.id)

    loop = AgentLoop(service, Model(), object(), validate_sources=complete)
    asyncio.run(loop.check(turn))
    asyncio.run(loop.check(turn))
    assert checks == [turn.id, turn.id]


def test_changed_evidence_is_rejected_at_the_very_next_boundary(prepared):
    service, turn = prepared
    checks = []

    async def complete(value):
        checks.append(value.id)
        if len(checks) == 2:
            raise Refused(409, "Document withdrawn")

    loop = AgentLoop(service, Model(), object(), validate_sources=complete)
    asyncio.run(loop.check(turn))
    with pytest.raises(Refused, match="Document withdrawn"):
        asyncio.run(loop.check(turn))
    assert len(checks) == 2


@pytest.mark.parametrize("denied", ["source", "section"])
def test_without_complete_check_both_original_evidence_guards_remain(prepared, denied):
    service, turn = prepared
    service.source_readable = lambda _: denied != "source"
    service.sections_readable = lambda _: denied != "section"
    loop = AgentLoop(service, Model(), object())
    with pytest.raises(Refused, match="데이터 접근 범위"):
        asyncio.run(loop.check(turn))


def test_data_scope_narrowing_is_not_hidden_by_a_successful_evidence_check(prepared, monkeypatch):
    service, turn = prepared
    monkeypatch.setattr(service.projects, "scope_of", lambda *_: DataScope(tables=frozenset()))

    async def complete(_):
        pass

    loop = AgentLoop(service, Model(), object(), validate_sources=complete)
    with pytest.raises(Refused, match="데이터 접근 범위"):
        asyncio.run(loop.check(turn))


def test_public_readability_still_checks_evidence_by_default(prepared):
    service, turn = prepared
    service.source_readable = lambda _: False
    service.sections_readable = lambda _: True
    assert not service.readable(turn)
    assert not service.rescoped(turn)


def test_real_document_grant_revocation_still_fences_an_already_published_section(
    app, prepared, monkeypatch
):
    from application.projects.document_access import PREFIX
    from application.questions.question_store import AnsweredScope
    from knoria_api.agent_run import validate_sources
    from packages.apps.answerer.tests.test_source_answer_continuity import document

    service, turn = prepared
    doc = document(app, turn.project_id, id="explicitly-shared-source")
    scope = DataScope(tables=frozenset())
    app.state.projects.set_scope(turn.project_id, turn.user, scope)
    turn.scope = AnsweredScope.of(scope)
    turn.source_scope = turn.scope.model_copy(deep=True)
    turn.source_revisions = {doc.id: {"analysis_version": doc.analysis_version}}
    turn.published_sections[0].references = [
        {"id": doc.id, "kind": "source", "document_id": doc.id}
    ]
    access = app.state.document_access
    target = f"document:{doc.id}"
    access.set_grant(turn.project_id, turn.user, target, [turn.user], "Explicit sharing", None)
    service.save(turn)
    assert service.readable(turn), "The original public source and section guards allow the grant"

    reads = []
    original = app.state.documents.get_many

    def documents(project, ids):
        reads.append(tuple(ids))
        return original(project, ids)

    monkeypatch.setattr(app.state.documents, "get_many", documents)

    async def complete(current):
        await asyncio.to_thread(validate_sources, app.state, current)

    loop = AgentLoop(service, Model(), object(), validate_sources=complete)
    asyncio.run(loop.check(turn))
    assert reads == [(doc.id,)], "One complete guard replaces both duplicate evidence guards"
    grant = access.records.get(turn.project_id, PREFIX + target)
    access.set_grant(turn.project_id, turn.user, target, [], "Sharing revoked", grant.revision)
    assert not service.readable(turn), "The unchanged public guard now refuses the same section"
    reads.clear()
    with pytest.raises(Refused, match="읽기 권한"):
        asyncio.run(loop.check(turn))
    assert reads == [(doc.id,)]
