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


def test_two_publishes_of_one_number_cannot_write_over_each_others_files():
    import pytest

    from knoria_api.knowledge_store import VersionConflict

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()

    def publish(s: KnowledgeSnapshot, replaces: int | None):
        return publish_version(
            artifacts, knowledge, s, origin="x", applied="automatic", replaces=replaces
        )

    publish(snapshot(1, "run1"), None)
    word = TermKnowledge(
        term="term_01", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    other = TermKnowledge(
        term="로드", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    winner = publish(snapshot(2, "run2", word), 1)
    written = artifacts.get_json(winner.snapshot_key)
    # Another change started from v1 at the same time: it stops before writing a file.
    with pytest.raises(VersionConflict):
        publish(snapshot(2, "run3", other), 1)
    assert artifacts.get_json(winner.snapshot_key) == written
    assert knowledge.active("p").version == 2


def test_a_publish_that_fails_after_claiming_its_number_frees_it():
    import pytest

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    word = TermKnowledge(
        term="term_01", meaning="게임", refers=[], source="", added_by="", added_at=datetime.now(UTC)
    )
    real = artifacts.put_json
    artifacts.put_json = lambda key, body: (_ for _ in ()).throw(OSError("S3 down"))
    with pytest.raises(OSError):
        publish_version(
            artifacts, knowledge, snapshot(2, "r", word), origin="x", applied="a", replaces=1
        )
    artifacts.put_json = real
    assert [v.version for v in knowledge.list("p")] == [1]
    again = publish_version(
        artifacts, knowledge, snapshot(2, "r", word), origin="x", applied="a", replaces=1
    )
    assert again.version == 2


def test_fields_this_code_does_not_know_are_kept_when_it_writes_the_knowledge_again():
    import json

    from knoria_api.knowledge_store import load_snapshot

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    written = publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    # Written by a newer release: a field of its own at the top, and on a nested model.
    newer = json.loads(artifacts.get_json(written.snapshot_key))
    newer["future_list"] = [{"a": 1}]
    newer["terms"] = [
        {
            "term": "t",
            "meaning": "m",
            "source": "",
            "added_by": "",
            "added_at": "2026-09-27T00:00:00Z",
            "future_flag": True,
        }
    ]
    artifacts.put_json(written.snapshot_key, json.dumps(newer))
    read = load_snapshot(artifacts, written)
    again = json.loads(read.model_dump_json())
    assert again["future_list"] == [{"a": 1}] and again["terms"][0]["future_flag"] is True


def test_knowledge_a_newer_release_wrote_is_not_written_over_by_this_one():
    import pytest

    from knoria_api.knowledge_store import NewerKnowledge
    from knoria_core.knowledge.model import SNAPSHOT_SCHEMA

    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    first = publish_version(
        artifacts, knowledge, snapshot(1, "run1"), origin="x", applied="automatic", replaces=None
    )
    assert first.schema_version == SNAPSHOT_SCHEMA
    # A newer release published v2; this one, rolled back to, would drop what it added.
    newer = first.model_copy(update={"version": 2, "schema_version": SNAPSHOT_SCHEMA + 1})
    knowledge.claim(newer)
    knowledge.activate(newer, 1)
    with pytest.raises(NewerKnowledge):
        publish_version(
            artifacts, knowledge, snapshot(3, "run3"), origin="x", applied="automatic", replaces=2
        )
    assert knowledge.active("p").version == 2
