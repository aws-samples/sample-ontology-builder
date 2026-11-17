"""The worker's knowledge_index: the project's index brought to its active version once,
nothing done when it is there already or the search is off; a question worker asks the
analysis worker for it by name, never runs it itself."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_search import KnowledgeSearch
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, KnowledgeVersion
from application.search.search_index import KNOWLEDGE, InMemorySearchIndex
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_worker import analysis_worker, question_worker

WHEN = datetime(2026, 11, 17, tzinfo=UTC)


@pytest.fixture
def wired(monkeypatch):
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=WHEN,
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="dw.visits",
                source_id="s",
                database="dw",
                name="visits",
                columns=[ColumnKnowledge(name="uid", type="string")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    key = "projects/p/knowledge/v0001/snapshot.json"
    artifacts.put_json(key, snapshot.model_dump_json())
    version = KnowledgeVersion(
        project_id="p",
        version=1,
        created_at=WHEN,
        origin="analysis",
        applied="automatic",
        snapshot_key=key,
        ontology_key="",
        mapping_key="",
        tables=1,
        joins=0,
        metrics=0,
        valid_metrics=0,
    )
    knowledge.claim(version)
    knowledge.activate(version, None)
    memory = InMemorySearchIndex(4)
    search = KnowledgeSearch(artifacts, memory.index(), lambda *_: [1.0, 0, 0, 0], "m")
    settings = SimpleNamespace(
        knowledge_search=True, search_endpoint="https://x", search_backend="opensearch"
    )
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(analysis_worker, "_knowledge", lambda: knowledge)
    monkeypatch.setattr(analysis_worker, "_knowledge_search", lambda: search)
    monkeypatch.setattr(analysis_worker, "project_open", lambda _: True)
    return settings, memory


def test_the_index_is_brought_to_the_active_version_once(wired):
    _, memory = wired
    done = analysis_worker._handle({"action": "knowledge_index", "project_id": "p"}, None)
    assert done["version"] == 1 and done["put"] == len(memory.items[KNOWLEDGE]) == 2
    again = analysis_worker._handle({"action": "knowledge_index", "project_id": "p"}, None)
    assert again == {"skipped": "indexed", "version": 1}


def test_nothing_is_indexed_when_the_search_is_off(wired):
    settings, memory = wired
    settings.knowledge_search = False
    done = analysis_worker._handle({"action": "knowledge_index", "project_id": "p"}, None)
    assert done == {"skipped": "knowledge_search.off"} and memory.items[KNOWLEDGE] == {}


def test_a_question_worker_asks_the_analysis_worker_by_name(monkeypatch):
    started = []
    monkeypatch.setattr(
        analysis_worker, "start", lambda name, payload: started.append((name, payload))
    )
    request = analysis_worker._index_requester("Knoria-App-AnalysisWorker")
    assert request is not None
    request("p")
    assert started == [
        ("Knoria-App-AnalysisWorker", {"action": "knowledge_index", "project_id": "p"})
    ]
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    assert analysis_worker._index_requester("") is None
    with pytest.raises(ValueError, match="only stored question IDs"):
        question_worker.handler({"action": "knowledge_index", "project_id": "p"}, None)
