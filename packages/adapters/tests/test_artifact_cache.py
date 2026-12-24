"""Repeated immutable catalog reads reuse bytes, while S3 still validates each read."""

import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from botocore.exceptions import ClientError

from adapters.persistence.artifacts import S3ArtifactStore
from application.artifacts import ArtifactNotFound, InMemoryArtifactStore

SNAPSHOT = "projects/p/knowledge/v0175/snapshot.json"
REVISION = f"projects/p/sources/s/context/{'a' * 64}/revision.json"


def error(status, code):
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject"
    )


class Storage:
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.transferred = 0
        self.denied = set()
        self.streams = []
        self.etags = True

    def get_object(self, *, Bucket, Key, **options):
        self.calls.append({"Bucket": Bucket, "Key": Key, **options})
        if (Bucket, Key) in self.denied:
            raise error(403, "AccessDenied")
        if (Bucket, Key) not in self.objects:
            raise error(404, "NoSuchKey")
        payload = self.objects[Bucket, Key]
        etag = '"' + hashlib.sha256(payload).hexdigest() + '"'
        if self.etags and options.get("IfNoneMatch") == etag:
            raise error(304, "304")
        stream = io.BytesIO(payload)
        self.streams.append(stream)
        self.transferred += len(payload)
        return {"Body": stream, **({"ETag": etag} if self.etags else {})}

    def put_object(self, *, Bucket, Key, Body, **_kwargs):
        self.objects[Bucket, Key] = Body

    def delete_object(self, *, Bucket, Key):
        self.objects.pop((Bucket, Key), None)


@pytest.fixture
def storage(monkeypatch):
    fake = Storage()
    monkeypatch.setattr("adapters.persistence.artifacts.boto3.client", lambda _service, **_: fake)
    return fake


@pytest.mark.parametrize("code", ["NoSuchKey", "NotFound", "404"])
def test_missing_provider_objects_have_one_port_error(storage, monkeypatch, code):
    store = S3ArtifactStore("bucket")
    monkeypatch.setattr(storage, "get_object", lambda **_: (_ for _ in ()).throw(error(404, code)))
    with pytest.raises(ArtifactNotFound) as raised:
        store.get_json("missing.json")
    assert raised.value.args == ("missing.json",)


def test_memory_and_document_json_stores_share_missing_contract(storage):
    from adapters.persistence.document_store import S3DocumentFiles
    from application.documents.document_store import InMemoryDocumentFiles

    for store in (InMemoryArtifactStore(), InMemoryDocumentFiles(), S3DocumentFiles("bucket")):
        with pytest.raises(ArtifactNotFound):
            store.get_json("missing.json")


@pytest.mark.parametrize("key", [SNAPSHOT, REVISION])
def test_unchanged_immutable_body_is_revalidated_without_downloading_again(storage, key):
    store = S3ArtifactStore("bucket")
    store.put_json(key, '{"지식": "one"}')
    assert store.get_json(key) == store.get_json(key) == '{"지식": "one"}'
    assert len(storage.calls) == 2
    assert "IfNoneMatch" not in storage.calls[0]
    assert storage.calls[1]["IfNoneMatch"]
    assert storage.transferred == len('{"지식": "one"}'.encode())
    assert all(stream.closed for stream in storage.streams)


@pytest.mark.parametrize(
    "key",
    [
        "projects/p/knowledge/newest.json",
        "projects/p/questions/q/body.json",
        "projects/p/sources/s/capture.json",
    ],
)
def test_mutable_clocks_question_rows_and_other_artifacts_are_never_cached(storage, key):
    store = S3ArtifactStore("bucket")
    store.put_json(key, "one")
    assert store.get_json(key) == store.get_json(key) == "one"
    assert all("IfNoneMatch" not in call for call in storage.calls)
    assert storage.transferred == 6 and store._cached_bytes == 0


def test_replacement_by_another_writer_returns_the_new_body(storage):
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "one")
    assert store.get_json(SNAPSHOT) == "one"
    storage.objects["bucket", SNAPSHOT] = b"newer body"
    assert store.get_json(SNAPSHOT) == "newer body"
    assert store.get_json(SNAPSHOT) == "newer body"
    assert storage.transferred == 13


@pytest.mark.parametrize("status", [403, 404, 503])
def test_cached_data_never_hides_access_deletion_or_storage_errors(storage, monkeypatch, status):
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "one")
    store.get_json(SNAPSHOT)
    original = storage.get_object
    monkeypatch.setattr(
        storage, "get_object", lambda **_: (_ for _ in ()).throw(error(status, str(status)))
    )
    expected = ArtifactNotFound if status == 404 else ClientError
    with pytest.raises(expected) as raised:
        store.get_json(SNAPSHOT)
    if status != 404:
        assert raised.value.response["ResponseMetadata"]["HTTPStatusCode"] == status
    assert store._cached_bytes == 0
    monkeypatch.setattr(storage, "get_object", original)
    assert store.get_json(SNAPSHOT) == "one"
    assert "IfNoneMatch" not in storage.calls[-1]


def test_local_write_and_delete_invalidate_before_the_next_read(storage):
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "one")
    store.get_json(SNAPSHOT)
    store.put_json(SNAPSHOT, "two")
    assert store.get_json(SNAPSHOT) == "two"
    assert "IfNoneMatch" not in storage.calls[-1]
    store.delete(SNAPSHOT)
    with pytest.raises(ArtifactNotFound):
        store.get_json(SNAPSHOT)
    assert store._cached_bytes == 0


def test_object_version_project_and_bucket_are_separate_cache_identities(storage):
    one, two = S3ArtifactStore("one"), S3ArtifactStore("two")
    keys = [SNAPSHOT, SNAPSHOT.replace("v0175", "v0176"), SNAPSHOT.replace("/p/", "/other/")]
    for index, key in enumerate(keys):
        one.put_json(key, str(index))
    two.put_json(SNAPSHOT, "other bucket")
    assert [one.get_json(key) for key in keys] == ["0", "1", "2"]
    assert two.get_json(SNAPSHOT) == "other bucket"
    assert all("IfNoneMatch" not in call for call in storage.calls)


def test_memory_bound_counts_unicode_allocation_and_evicts_least_recently_read(storage):
    store = S3ArtifactStore("bucket", cache_bytes=1500)
    keys = [SNAPSHOT.replace("v0175", f"v{i:04}") for i in range(3)]
    for key in keys:
        store.put_json(key, "한" * 100)
    store.get_json(keys[0])
    store.get_json(keys[1])
    store.get_json(keys[0])
    store.get_json(keys[2])
    assert keys[0] in store._cache and keys[1] not in store._cache
    assert store._cached_bytes <= 1500
    assert store._cached_bytes == sum(entry.size for entry in store._cache.values())
    store.put_json(keys[0], "한" * 1000)
    assert store.get_json(keys[0]) == "한" * 1000
    assert keys[0] not in store._cache and store._cached_bytes <= 1500


def test_entry_count_is_bounded_even_for_small_bodies(storage):
    store = S3ArtifactStore("bucket")
    for index in range(40):
        key = SNAPSHOT.replace("v0175", f"v{index:04}")
        store.put_json(key, "x")
        store.get_json(key)
    assert len(store._cache) == 16


def test_missing_etag_and_disabled_cache_do_not_reuse_a_body(storage):
    storage.etags = False
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "x")
    assert store.get_json(SNAPSHOT) == store.get_json(SNAPSHOT) == "x"
    assert store._cached_bytes == 0
    storage.etags = True
    disabled = S3ArtifactStore("bucket", cache_bytes=0)
    assert disabled.get_json(SNAPSHOT) == disabled.get_json(SNAPSHOT) == "x"
    assert disabled._cached_bytes == 0
    assert all("IfNoneMatch" not in call for call in storage.calls)


def test_independent_cold_reads_are_not_serialized_behind_the_cache_lock(storage, monkeypatch):
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "snapshot")
    store.put_json(REVISION, "revision")
    barrier = Barrier(2, timeout=3)
    original = storage.get_object

    def concurrently(**kwargs):
        barrier.wait()
        return original(**kwargs)

    monkeypatch.setattr(storage, "get_object", concurrently)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(store.get_json, [SNAPSHOT, REVISION])) == ["snapshot", "revision"]
    assert store._cached_bytes == sum(entry.size for entry in store._cache.values())


def test_concurrent_revalidations_keep_one_accounted_entry(storage):
    store = S3ArtifactStore("bucket")
    store.put_json(SNAPSHOT, "same body")
    store.get_json(SNAPSHOT)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(store.get_json, [SNAPSHOT] * 32)) == ["same body"] * 32
    assert len(store._cache) == 1
    assert store._cached_bytes == store._cache[SNAPSHOT].size
    assert storage.transferred == len("same body")


def test_active_version_permissions_and_mutable_models_are_not_cached(storage):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from application.knowledge.knowledge_store import KnowledgeVersion
    from application.questions.question_runner import QuestionRunner
    from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
    from core.query.firewall import EVERYTHING, DataScope

    store = S3ArtifactStore("bucket")
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        analysis_runs=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        tables=[
            TableKnowledge(
                id=f"dw.{name}",
                source_id="s",
                database="dw",
                name=name,
                columns=[ColumnKnowledge(name="id", type="string")],
            )
            for name in ("a", "b")
        ],
    )
    versions = [
        KnowledgeVersion(
            project_id="p",
            version=number,
            created_at=known.created_at,
            origin="test",
            applied="approved",
            snapshot_key=f"projects/p/knowledge/v{number:04}/snapshot.json",
            ontology_key="",
            mapping_key="",
            tables=2,
            joins=0,
            metrics=0,
            valid_metrics=0,
        )
        for number in (1, 2)
    ]
    for version in versions:
        store.put_json(
            version.snapshot_key,
            known.model_copy(update={"version": version.version}).model_dump_json(),
        )
    current = {"version": versions[0], "scope": EVERYTHING}
    reads = []

    def active(_project):
        reads.append("active")
        return current["version"]

    def scope(_project, _user):
        reads.append("scope")
        return current["scope"]

    runner = QuestionRunner(
        questions=None,
        knowledge=SimpleNamespace(active=active),
        artifacts=store,
        sources=None,
        model_id="fake",
        model_client=lambda: pytest.fail("No model"),
        query_factory=lambda *_: pytest.fail("No queries"),
        scopes=scope,
    )
    first = runner.snapshot("p", "alice")
    first.tables[0].label = "changed by this request"
    second = runner.snapshot("p", "alice")
    assert second.tables[0].label == "" and first is not second
    current["scope"] = DataScope(tables=frozenset({"dw.a"}))
    assert [table.id for table in runner.snapshot("p", "alice").tables] == ["dw.a"]
    current["version"] = versions[1]
    assert runner.snapshot("p", "alice").version == 2
    assert reads == ["active", "scope"] * 4
    # A new version's knowledge is read, never one kept; for a person of part of the data,
    # with what of it is a document's.
    asked = [call for call in storage.calls if call["Key"] == versions[1].snapshot_key]
    assert len(asked) == 1 and "IfNoneMatch" not in asked[0]
    assert storage.calls[-1]["Key"] == "projects/p/knowledge/v0002/evidence.json"
