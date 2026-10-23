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
