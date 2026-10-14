import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import (
    DecisionRefused,
    InMemoryKnowledgeRepository,
    NewerKnowledge,
    load_snapshot,
    mapping_form,
    promote_version,
    publish_version,
)
from packages.core.tests.test_identifier_readers import scoped_snapshot


def test_compatibility_release_publishes_legacy_and_refuses_new_identifier_writes():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    scoped = scoped_snapshot()
    with pytest.raises(NewerKnowledge):
        publish_version(
            artifacts, knowledge, scoped, origin="test", applied="approved", replaces=None
        )
    assert knowledge.list("p") == []
    legacy = scoped.model_copy(
        update={
            "schema_version": 1,
            "identifier_format": "legacy",
            "identifier_manifest": "",
            "identity_scopes": {},
            "table_aliases": {},
        }
    )
    version = publish_version(
        artifacts,
        knowledge,
        legacy,
        origin="test",
        applied="approved",
        replaces=None,
    )
    assert version.schema_version == 1 and mapping_form(artifacts, version) == 4
    # Read a future immutable version without deriving legacy entity IRIs from it.
    artifacts.put_json("future", scoped.model_dump_json())
    future = version.model_copy(
        update={"version": scoped.version, "snapshot_key": "future", "schema_version": 3}
    )
    restored = load_snapshot(artifacts, future)
    assert restored.identifier_format == "scoped-v1"
    assert restored.concepts[0].bindings == scoped.concepts[0].bindings
    assert restored.table_aliases == scoped.table_aliases
    future = future.model_copy(
        update={
            "version": version.version + 1,
            "base_version": version.version,
            "status": "candidate",
        }
    )
    knowledge.claim(future)
    with pytest.raises(DecisionRefused, match="이관"):
        promote_version(artifacts, knowledge, "p", future.version, by="operator", reason="test")
    assert knowledge.pointer("p") == version.version


def test_reference_sql_uses_explicit_internal_source_hint_before_legacy_sql_names():
    from application.knowledge.evaluation_runner import sql_base

    snapshot = scoped_snapshot()
    a, b = snapshot.tables
    sql = "SELECT id FROM public.users"
    assert sql_base(snapshot, sql, [b.id, "public.users"]) == b.id
    assert sql_base(snapshot, sql, ["public.users"]) == a.id
    with pytest.raises(ValueError, match="소스"):
        sql_base(snapshot, sql, [])
