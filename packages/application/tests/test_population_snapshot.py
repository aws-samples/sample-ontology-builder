from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import KnowledgeVersion
from application.questions.population_presentation import population_snapshot
from core.query.firewall import EVERYTHING, DataScope
from core.tests.test_read_population import CHILD, known


def version(number=1):
    return KnowledgeVersion(
        project_id="p",
        version=number,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        origin="history",
        applied="approved",
        snapshot_key=f"history-{number}",
        ontology_key="",
        mapping_key="",
        tables=2,
        joins=1,
        metrics=0,
        valid_metrics=0,
    )


def test_loader_reads_exact_history_without_active_pointer_personal_terms_or_definitions():
    reads = []
    artifact = InMemoryArtifactStore()
    artifact.put_json("history-1", known().model_dump_json())

    def get(project, number):
        reads.append((project, number))
        return version(number)

    repository = SimpleNamespace(get=get, active=lambda *_: pytest.fail("No active version read"))
    loaded = population_snapshot(repository, artifact, "p", 1, EVERYTHING)
    assert loaded.version == 1 and loaded.project_id == "p"
    assert reads == [("p", 1)]
    assert loaded.terms == known().terms


def test_source_lineage_is_loaded_after_current_visibility_is_applied(monkeypatch):
    import application.questions.population_presentation as module

    artifact = InMemoryArtifactStore()
    snapshot = known().model_copy(update={"source_context": {"s": "a" * 64}})
    artifact.put_json("history-1", snapshot.model_dump_json())
    repository = SimpleNamespace(get=lambda *_: version())
    seen = []

    def revisions(store, visible):
        assert store is artifact
        seen.append(("revisions", [table.id for table in visible.tables]))
        return []

    def runtime(visible, found, *, whole):
        seen.append(("runtime", [table.id for table in visible.tables], whole))
        return {"tables": {}, "terms": [], "collections": []}

    monkeypatch.setattr(module, "load_revisions", revisions)
    monkeypatch.setattr(module, "runtime_view", runtime)
    loaded = population_snapshot(repository, artifact, "p", 1, DataScope(tables=frozenset({CHILD})))
    assert [table.id for table in loaded.tables] == [CHILD]
    assert seen == [("revisions", [CHILD]), ("runtime", [CHILD], False)]
    assert loaded._source_context == {"tables": {}, "terms": [], "collections": []}


@pytest.mark.parametrize("fault", ["missing", "wrong-project", "wrong-version"])
def test_missing_or_mismatched_history_never_substitutes_current_knowledge(fault):
    artifact = InMemoryArtifactStore()
    snapshot = known(2 if fault == "wrong-version" else 1)
    if fault == "wrong-project":
        snapshot.project_id = "other"
    artifact.put_json("history-1", snapshot.model_dump_json())
    repository = SimpleNamespace(
        get=lambda *_: None if fault == "missing" else version(),
        active=lambda *_: pytest.fail("No current-version fallback"),
    )
    with pytest.raises(LookupError):
        population_snapshot(repository, artifact, "p", 1, EVERYTHING)
