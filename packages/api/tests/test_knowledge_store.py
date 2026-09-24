from datetime import UTC, datetime

from knoria_api.artifacts import InMemoryArtifactStore
from knoria_api.knowledge_store import InMemoryKnowledgeRepository, publish_version
from knoria_core.knowledge.model import KnowledgeSnapshot, TermKnowledge


def snapshot(version: int, run: str, *terms: TermKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[run],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=list(terms),
    )


def test_a_publish_that_changes_nothing_makes_no_version():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()

    def publish(s: KnowledgeSnapshot, replaces: int | None):
        return publish_version(
            artifacts, knowledge, s, origin="x", applied="automatic", replaces=replaces
        )

    first = publish(snapshot(1, "run1"), None)
    # The same knowledge again, even from another run, keeps v1 active.
    assert publish(snapshot(2, "run2"), 1) == first
    assert knowledge.active("p").version == 1
    word = TermKnowledge(
        term="term_01", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    assert publish(snapshot(2, "run2", word), 1).version == 2
    assert knowledge.active("p").version == 2
