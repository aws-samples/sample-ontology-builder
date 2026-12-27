"""The question runner as it is deployed (adapters/execution/deployed_runner.py)."""

import sys
from pathlib import Path

from adapters.execution import deployed_runner as module
from application.documents.collection_store import InMemoryCollectionRepository
from application.documents.document_store import InMemoryDocumentRepository
from application.settings import Settings
from core.documents.model import DocumentSource

sys.path.insert(0, str(Path(__file__).parents[2] / "application" / "tests"))
from test_calculation_readings import published, registered, said


def test_a_question_is_given_no_definition_of_a_page_nobody_is_shown(monkeypatch):
    """A page that a later import of its collection replaced is stored as it was, analysed; its
    people see it no more, and what it defined is no one's."""
    documents = InMemoryDocumentRepository()
    documents.put_new(published("guide"))
    of = DocumentSource(collection_id="wiki", import_id="first", path="memo.md", title="Memo")
    documents.put_new(published("replaced").model_copy(update={"source": of}))
    definitions = [
        said("Takings", f"As {each} says.", document_id=each, candidate_id=f"c-{each}")
        for each in ("guide", "replaced")
    ]
    records = registered(definitions)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name, stored in (
        ("DynamoDocumentRepository", documents),
        ("DynamoCollectionReader", InMemoryCollectionRepository()),
        ("DynamoExpansionReader", records),
    ):
        monkeypatch.setattr(module, name, lambda _table, stored=stored: stored)
    runner = module.deployed_runner(
        Settings(auth_mode="dev", table_name="t", artifact_bucket="a"),
        query_factory=lambda *_: None,
        scoped_query=None,
        start_part=None,
        project_open=lambda _project: True,
    )
    assert [d.document_id for d in runner.definitions("p")] == ["guide"]
