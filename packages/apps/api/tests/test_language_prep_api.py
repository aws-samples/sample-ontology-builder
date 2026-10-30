"""Words prepared in the project's languages as a document is analyzed and its definitions
registered, read back through the API as they are kept: the analysis, the review list and
its detail. No read asks the translator; one reading in another language reads the same
stored words."""

import sys
from pathlib import Path

import pytest

from adapters.models.document_pipeline import document_client
from adapters.warehouse.analysis import source_query
from application.documents.document_pipeline import DocumentPipeline, InlineDocumentStarter
from application.knowledge.candidate_texts import CandidateTexts
from application.knowledge.display_texts import TextPreparer
from application.knowledge.expansion_intake import ExpansionIntake
from application.projects.repository import knowledge_languages
from core.documents.model import PageAnalysis
from core.knowledge.forms import Generated
from core.knowledge.translate import Batch

sys.path.insert(0, str(Path(__file__).parent))
from test_documents import CONFIG, fake_invoke, upload


@pytest.fixture
def asked():
    """Every batch the translator was asked, (kind, id, languages) per item."""
    return []


@pytest.fixture
def worded_app(app, reading_fake, asked, monkeypatch):
    def translate(items, base):
        asked.append([(item.kind, item.id, tuple(langs)) for item, langs in items])
        return Batch(
            forms=[
                Generated(
                    item.kind,
                    item.id,
                    lang,
                    item.basis,
                    f"{item.label}[{lang}]" if item.label else "",
                    f"{item.description}[{lang}]" if item.description else "",
                    (),
                )
                for item, langs in items
                for lang in langs
            ]
        )

    preparer = TextPreparer(translate, "test-model")
    monkeypatch.setattr(
        app.state,
        "connection_settings",
        app.state.connection_settings.model_copy(update={"knowledge_review_mode": "review"}),
    )
    app.state.expansion_intake = ExpansionIntake(
        app.state.expansion_registry,
        "observe",
        app.state.identifiers,
        app.state.knowledge,
        texts=CandidateTexts(
            preparer, lambda project_id: knowledge_languages(app.state.projects, project_id)
        ),
    )
    pipeline = DocumentPipeline(
        app.state.documents,
        app.state.document_files,
        app.state.artifacts,
        app.state.knowledge,
        "test-model",
        read_fn=lambda png, reference: "",
        invoke=fake_invoke,
        page_fn=lambda segment, image: PageAnalysis(summary=f"{segment.index}쪽 요약"),
        query_factory=source_query,
        model_client=document_client,
        source_knowledge=app.state.source_knowledge,
        expansion=app.state.expansion_intake,
        languages=lambda project_id: knowledge_languages(app.state.projects, project_id),
        texts=preparer,
    )
    pipeline.read_text = reading_fake(pipeline)
    app.state.document_starter = InlineDocumentStarter(pipeline)
    return app


def test_the_words_prepared_with_the_analysis_are_read_on_every_screen_none_asked(
    worded_app, client, as_user, asked
):
    alice = as_user("alice")
    project = client.post(
        "/projects", json={"name": "p", "knowledge_languages": ["ko", "en", "ja"]}, headers=alice
    ).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    document_id = upload(worded_app, client, project, as_user)
    done = client.post(f"/projects/{project}/documents/{document_id}/complete", headers=alice)
    assert done.json()["status"] == "analyzed"
    # Prepared once, as the analysis was published: its words, never its quotes or ids.
    kinds = {kind for batch in asked for kind, _, _ in batch}
    assert "statement" in kinds and {lang for b in asked for *_, ls in b for lang in ls} == {
        "en",
        "ja",
    }
    calls = len(asked)

    analysis = client.get(f"/projects/{project}/documents/{document_id}/analysis", headers=alice)
    [statement] = analysis.json()["statements"]
    assert statement["text"] == "NPU는 첫 결제일이 기준일인 유저다."
    assert statement["i18n"]["en"]["description"] == "NPU는 첫 결제일이 기준일인 유저다.[en]"
    assert statement["i18n"]["ja"]["label"] == "NPU[ja]"
    assert analysis.json()["texts"] == {"base": "ko", "languages": {"en": "ready", "ja": "ready"}}

    review = f"/projects/{project}/knowledge/review"
    listed = client.get(
        f"{review}/cases", params={"include_observations": True}, headers=alice
    ).json()
    [case] = [c for c in listed["items"] if c["kind"] == "term"]
    assert case["texts"]["forms"]["en"]["label"] == "NPU[en]"
    assert case["texts"]["languages"] == {"en": "ready", "ja": "ready"}
    detail = client.get(f"{review}/cases/{case['id']}", headers=alice).json()
    [candidate] = detail["candidates"]
    assert candidate["value"]["meaning"] == "NPU는 첫 결제일이 기준일인 유저다."
    # The same words from the analysis to the list and the detail.
    assert (
        candidate["texts"]["forms"]["en"]["description"] == statement["i18n"]["en"]["description"]
    )
    assert detail["case"]["texts"]["forms"]["ja"]["label"] == "NPU[ja]"
    # Reading in another language is reading the same: nothing was asked of the model.
    for _ in range(2):
        client.get(f"{review}/cases/{case['id']}", headers=alice)
        client.get(f"/projects/{project}/documents/{document_id}/analysis", headers=alice)
        client.get(f"/projects/{project}/knowledge/decisions", headers=alice)
    assert len(asked) == calls


def test_a_project_of_one_language_asks_nothing_and_shows_the_base_words(
    worded_app, client, as_user, asked
):
    alice = as_user("alice")
    project = client.post(
        "/projects", json={"name": "p", "knowledge_languages": ["ko"]}, headers=alice
    ).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    document_id = upload(worded_app, client, project, as_user)
    client.post(f"/projects/{project}/documents/{document_id}/complete", headers=alice)
    assert asked == []
    analysis = client.get(
        f"/projects/{project}/documents/{document_id}/analysis", headers=alice
    ).json()
    assert analysis["texts"] == {"base": "ko", "languages": {}}
    assert "i18n" not in analysis["statements"][0]


def test_a_turn_pinned_on_an_analysis_goes_on_after_its_words_are_prepared():
    """Review db2943084 #8: an agent's citation pins an analysis version by its digest;
    preparing its words in more languages (the same version, the same meaning) moves no
    pin, any other change still refuses it."""
    import asyncio
    from datetime import timedelta
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
    from mcp_contract.agent import ModelTools
    from mcp_contract.documents import evidence
    from test_language_prep import NOW, PROJECT, document, stored_document

    from application.documents.document_store import load_analysis, save_analysis
    from application.questions.agent_models import AgentTurn, ToolCall
    from application.questions.question_store import AnsweredScope
    from application.refusals import Refused
    from core.query.firewall import EVERYTHING
    from knoria_api.agent_run import validate_sources

    documents, files, pipeline, _, _ = stored_document()
    doc = document()
    before = load_analysis(files, PROJECT, doc.id, 1)
    turn = AgentTurn(
        id="turn",
        project_id=PROJECT,
        user="alice",
        request_id="request",
        conversation_id="conversation",
        question="이 문서의 첫 분석에서 정한 활성 거래처는?",
        model_id="fake",
        created_at=NOW,
        deadline=NOW + timedelta(minutes=15),
        scope=AnsweredScope.of(EVERYTHING),
    )

    class Api:
        async def get(self, path, params=None):
            if path.endswith("/analysis"):
                return load_analysis(files, PROJECT, doc.id, 1).model_dump(mode="json")
            if path.endswith("/segments"):
                return {
                    "segments": [{"index": 0, "kind": "text", "text": before.summary}],
                    "total": 1,
                }
            return documents.get(PROJECT, doc.id).model_dump(mode="json")

    class Client:
        async def call(self, name, **args):
            return await evidence(Api(), PROJECT, doc.id, 0, 0, 1000, "", args["analysis_version"])

    async def noop(*_):
        return None

    tools = ModelTools(Client(), lambda _: None, noop, noop)
    tools._specs = {
        "get_document_evidence": {
            "toolSpec": {"name": "get_document_evidence", "inputSchema": {"json": {}}}
        }
    }
    asyncio.run(
        tools.execute(
            turn,
            ToolCall(
                id="read",
                name="get_document_evidence",
                arguments={"document_id": doc.id, "analysis_version": 1},
            ),
        )
    )
    assert turn.source_revisions[doc.id]["historical"]
    state = SimpleNamespace(
        documents=documents,
        document_files=files,
        source_knowledge=SimpleNamespace(
            blocking=lambda _: SimpleNamespace(blocked=lambda _: False)
        ),
    )
    validate_sources(state, turn)
    pipeline.prepare_texts(PROJECT, doc.id)
    prepared = load_analysis(files, PROJECT, doc.id, 1)
    assert prepared.statements[0].i18n and prepared != before
    validate_sources(state, turn)  # the same analysis, in more languages
    # What it says changed: refused, as before.
    changed = prepared.model_copy(
        update={
            "statements": [
                prepared.statements[0].model_copy(update={"text": "다른 정의다."}),
                *prepared.statements[1:],
            ]
        }
    )
    save_analysis(files, changed)
    with pytest.raises(Refused):
        validate_sources(state, turn)


def test_a_pin_a_release_before_made_by_the_whole_analysis_reads_the_same_analysis():
    """Review 2b385c754 #4: a release before pinned a translated analysis by its whole
    JSON's digest; resumed on this release, nothing changed since, it is the same
    analysis. Its meaning changed, it is refused as before."""
    from datetime import timedelta
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
    from test_language_prep import NOW, PROJECT, document, stored_document

    from application.documents.document_store import load_analysis, save_analysis
    from application.questions.agent_models import AgentTurn
    from application.questions.question_store import AnsweredScope
    from application.refusals import Refused
    from core.knowledge.proposal_identity import fingerprint
    from core.query.firewall import EVERYTHING
    from knoria_api.agent_run import validate_sources

    documents, files, pipeline, _, _ = stored_document()
    doc = document()
    pipeline.prepare_texts(PROJECT, doc.id)
    translated = load_analysis(files, PROJECT, doc.id, 1)
    assert translated.statements[0].i18n
    record = documents.get(PROJECT, doc.id)
    assert record is not None
    turn = AgentTurn(
        id="turn",
        project_id=PROJECT,
        user="alice",
        request_id="request",
        conversation_id="conversation",
        question="이 문서의 첫 분석에서 정한 활성 거래처는?",
        model_id="fake",
        created_at=NOW,
        deadline=NOW + timedelta(minutes=15),
        scope=AnsweredScope.of(EVERYTHING),
    )
    # The pin as the release before stored it: the whole analysis's digest.
    turn.source_revisions[doc.id] = {
        "historical": True,
        "analysis_version": 1,
        "analysis_revision": fingerprint(translated.model_dump(mode="json")),
    }
    state = SimpleNamespace(
        documents=documents,
        document_files=files,
        source_knowledge=SimpleNamespace(
            blocking=lambda _: SimpleNamespace(blocked=lambda _: False)
        ),
    )
    validate_sources(state, turn)
    changed = translated.model_copy(
        update={
            "statements": [
                translated.statements[0].model_copy(update={"text": "다른 정의다."}),
                *translated.statements[1:],
            ]
        }
    )
    save_analysis(files, changed)
    with pytest.raises(Refused):
        validate_sources(state, turn)
