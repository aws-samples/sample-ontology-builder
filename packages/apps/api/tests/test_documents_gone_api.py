"""A document deleted, or its reading rejected, or a page an import takes away: what other
documents' definitions are computed by of its words is read again
(application/documents/documents_gone.py), in this process where the documents are analysed
here, and by the worker where there is one."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "application" / "tests"))
from test_calculation_readings import published, said

from application.knowledge.document_definitions import _keep_pending
from application.projects.repository import Project
from core.knowledge.document_definitions import ReadCalculation
from core.knowledge.translate import Batch
from knoria_api.app import create_app
from packages.apps.api.tests.conftest import HeaderAuthenticator

DOCUMENTS = "/projects/p/documents"


def guided(app) -> None:
    """A guide whose figure is computed by what a memo says too, and a note that says nothing of
    it."""
    at = datetime(2026, 12, 27, tzinfo=UTC)
    app.state.projects.create(Project("p", "Repairs", "", at, at), "alice")
    for document in ("guide", "memo", "note"):
        app.state.documents.put_new(published(document))
    read = ReadCalculation(
        held={"id": "x"}, rules_of={"guide": 1, "memo": 1, "note": 1}, taken_from=["memo"]
    )
    of = {"document_id": "guide", "candidate_id": "c-guide", "kind": "metric"}
    takings = said("Takings", "What the customers paid.", calculation=read, **of)
    _keep_pending(app.state.expansion_records, "p", takings)


def test_a_document_deleted_has_what_was_computed_by_its_words_read_again(
    app, client, as_user, monkeypatch
):
    guided(app)
    started: list[tuple[str, str]] = []
    pipeline = app.state.document_starter._pipeline
    monkeypatch.setattr(pipeline, "bearings_round", lambda *of: started.append(of))
    assert client.delete(f"{DOCUMENTS}/note", headers=as_user("alice")).status_code == 204
    assert started == []
    assert client.delete(f"{DOCUMENTS}/memo", headers=as_user("alice")).status_code == 204
    assert started == [("p", "guide")]
    # An import that takes a page away asks for the same.
    assert app.state.document_collections.documents_gone is app.state.documents_gone


def test_a_deletion_stands_though_the_reading_cannot_be_started(app, client, as_user, monkeypatch):
    guided(app)

    def refused(*_):
        raise TimeoutError("no answer")

    monkeypatch.setattr(app.state.document_starter._pipeline, "bearings_round", refused)
    assert client.delete(f"{DOCUMENTS}/memo", headers=as_user("alice")).status_code == 204
    assert client.get(f"{DOCUMENTS}/memo", headers=as_user("alice")).status_code == 404


@pytest.mark.parametrize("analysed_by", ["", "documents"])
def test_where_there_is_a_worker_it_reads_them(settings, warehouse, monkeypatch, analysed_by):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    asked: list[tuple[str, dict]] = []
    monkeypatch.setattr("adapters.execution.lambdas.start", lambda *of: asked.append(of))
    functions = {"question_function_name": "worker", "source_function_name": analysed_by}
    built = create_app(
        settings=settings.model_copy(update=functions),
        authenticator=HeaderAuthenticator(),
        csv_warehouse=warehouse,
        translate_fn=lambda _items, _base: Batch(),
    )
    guided(built)
    built.state.documents.withdraw(built.state.documents.get("p", "memo"))
    built.state.documents_gone("p")
    read = {"action": "document_bearings", "project_id": "p", "document_id": "guide"}
    assert asked == [("worker", read)]
