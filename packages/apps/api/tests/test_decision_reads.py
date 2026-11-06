from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest

from application.artifacts import ArtifactNotFound, InMemoryArtifactStore
from application.knowledge.expansion_store import InMemoryExpansionRepository
from knoria_api.decision_reads import DecisionArtifacts, DecisionRecords


class CountingRecords(InMemoryExpansionRepository):
    def __init__(self):
        super().__init__()
        self.gets = 0
        self.pages = 0

    def get(self, project, key):
        self.gets += 1
        return super().get(project, key)

    def page(self, project, prefix, limit=50, after=""):
        self.pages += 1
        # Simulate DynamoDB ending a page at its byte boundary before the requested limit.
        return super().page(project, prefix, min(limit, 2), after)


def test_request_reads_are_batched_paginated_project_scoped_and_fresh_next_request():
    source = CountingRecords()
    rows = {f"MEMBER#case-a#{n}": {"id": str(n)} for n in range(5)}
    rows.update({"MEMBER#case-ab#0": {"id": "other-case"}, "DECISION_STATE#d": {"state": "open"}})
    source.transact("p", dict.fromkeys(rows), rows)
    source.transact("other", {"DECISION_STATE#d": None}, {"DECISION_STATE#d": {"state": "other"}})
    view = DecisionRecords(source, "p")
    remote_pages = source.pages
    first, after = view.page("p", "MEMBER#case-a#", limit=3)
    rest, last = view.page("p", "MEMBER#case-a#", limit=3, after=after)
    assert [r.data["id"] for r in first + rest] == [str(n) for n in range(5)]
    assert last is None and source.pages == remote_pages
    assert view.get("p", "DECISION_STATE#d").data == {"state": "open"}
    assert view.get("p", "DECISION_STATE#absent") is None
    assert source.gets == 0
    assert view.get("other", "DECISION_STATE#d").data == {"state": "other"}
    with pytest.raises(ValueError):
        view.page("p", "MEMBER#case-a#", after="MEMBER#case-ab#0")
    source.transact("p", {"DECISION_STATE#d": 1}, {"DECISION_STATE#d": {"state": "deferred"}})
    assert DecisionRecords(source, "p").get("p", "DECISION_STATE#d").data == {"state": "deferred"}
    with pytest.raises(PermissionError):
        view.transact("p", {}, {})


class CountingArtifacts(InMemoryArtifactStore):
    def __init__(self):
        super().__init__()
        self.reads = []

    def get_json(self, key):
        self.reads.append(key)
        return super().get_json(key)


def key(char):
    return f"projects/p/expansion/content/{char * 64}.json"


def test_only_immutable_content_is_cached_and_cache_is_bounded():
    source = CountingArtifacts()
    source.put_json(key("a"), "aaaa")
    source.put_json(key("b"), "bbbb")
    source.put_json("mutable", "before")
    reader = DecisionArtifacts(source, max_bytes=6)
    assert reader.get_json(key("a")) == reader.get_json(key("a")) == "aaaa"
    assert source.reads == [key("a")]
    assert reader.get_json("mutable") == "before"
    source.put_json("mutable", "after")
    assert reader.get_json("mutable") == "after"
    reader.get_json(key("b"))
    reader.get_json(key("a"))
    assert source.reads.count(key("a")) == 2
    with pytest.raises(ArtifactNotFound):
        reader.get_json(key("c"))
    source.put_json(key("c"), "cc")
    assert reader.get_json(key("c")) == "cc"


def test_simultaneous_evidence_readers_share_one_download():
    entered, release = Event(), Event()
    start = Barrier(3)

    class SlowArtifacts(CountingArtifacts):
        def get_json(self, name):
            entered.set()
            assert release.wait(2)
            return super().get_json(name)

    source = SlowArtifacts()
    source.put_json(key("a"), "immutable")
    reader = DecisionArtifacts(source)

    def read():
        start.wait()
        return reader.get_json(key("a"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(read), pool.submit(read)
        start.wait()
        assert entered.wait(2)
        release.set()
        assert first.result() == second.result() == "immutable"
    assert source.reads == [key("a")]


def test_snapshot_bytes_follow_the_complete_version_and_return_fresh_validated_models(app):
    from datetime import UTC, datetime

    from application.knowledge.knowledge_store import load_snapshot, publish_version
    from core.knowledge.model import Concept, KnowledgeSnapshot

    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        metrics=[],
        concepts=[],
        joins=[],
        code_domains=[],
    )
    version = publish_version(
        app.state.artifacts,
        app.state.knowledge,
        known,
        origin="test",
        applied="automatic",
        replaces=None,
    )
    reader = DecisionArtifacts(app.state.artifacts)
    view = reader.for_snapshot(app.state.artifacts, version)
    first = load_snapshot(view, version)
    first.analysis_runs.append("must-not-leak")
    assert load_snapshot(view, version).analysis_runs == []
    revised = known.model_copy(
        update={
            "version": 2,
            "analysis_runs": ["changed"],
            "concepts": [Concept(name="Order", label="주문")],
        }
    )
    latest = publish_version(
        app.state.artifacts,
        app.state.knowledge,
        revised,
        origin="test",
        applied="approved",
        replaces=1,
    )
    assert load_snapshot(
        reader.for_snapshot(app.state.artifacts, latest), latest
    ).analysis_runs == ["changed"]

    # A replaced record at a reused key must not inherit the old version's bytes.
    source = CountingArtifacts()
    source.put_json(version.snapshot_key, "before")
    assert reader.for_snapshot(source, version).get_json(version.snapshot_key) == "before"
    source.put_json(version.snapshot_key, "after")
    changed = version.model_copy(update={"origin": "replaced"})
    assert reader.for_snapshot(source, changed).get_json(version.snapshot_key) == "after"
