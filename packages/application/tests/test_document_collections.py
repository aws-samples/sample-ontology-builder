import json
from datetime import UTC, datetime

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents.collection_store import (
    CollectionChanged,
    InMemoryCollectionRepository,
    VisibleDocuments,
)
from application.documents.collections import Collections, prefix
from application.documents.document_queue import InlineDocumentQueue
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
    save_segment,
)
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.model import DocumentAnalysis, DocumentStatement, Evidence, Segment


class Service(Collections):
    """Collections with the in-process queue, its documents "analyzed" by a stand-in that
    writes what the pipeline would (one segment, a definition), or fails those listed."""

    failing: set[str]
    analyses: list[str]
    search = None


def _analyze(service: Service, document):
    service.analyses.append(document.source.path)
    if document.source.path in service.failing:
        service.documents.put(document.model_copy(update={"status": "failed"}))
        return
    source = Segment(index=0, kind="section", text="A profile defines enrollment settings.")
    version = document.processing_version
    save_segment(service.files, "p", document.id, source, version)
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document.id,
        version=version,
        content_version=version,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        summary="Profile settings",
        statements=[
            DocumentStatement(
                id="s",
                kind="definition",
                term="Profile",
                text=source.text,
                evidence=Evidence(segment=0, start=0, end=len(source.text), quote=source.text),
            )
        ],
    )
    save_analysis(service.files, analysis)
    update = {"status": "analyzed", "analysis_version": version, "content_version": version}
    update["segments"] = 1
    if service.search is not None:
        update["search_index"] = service.search.index(document, analysis, [source])
        update["search_indexed"] = True
    service.documents.put(document.model_copy(update=update))


@pytest.fixture
def service():
    documents = InMemoryDocumentRepository()
    collections = Service(
        InMemoryCollectionRepository(),
        documents,
        InMemoryDocumentFiles(),
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemoryChangeRepository(),
    )
    collections.failing, collections.analyses = set(), []
    queue = InlineDocumentQueue(documents, lambda d: _analyze(collections, d))
    queue.turns.record = collections.record_document
    queue.turns.collection_current = collections.current_job
    queue.finish = collections.finish
    collections.queue = queue
    return collections


class Held:
    """A queue that keeps what it is sent: no turn is taken."""

    def __init__(self):
        self.jobs, self.issued = [], 0

    def tickets(self, count):
        self.issued += count
        return list(range(self.issued - count + 1, self.issued + 1))

    def send(self, jobs):
        self.jobs.extend(jobs)

    def serving(self):
        return 0


def uploaded(service, files, collection=""):
    """A folder picked (its name first in every path, as a browser gives it), each of
    its files put to its own upload key: the import, uploaded."""
    data = {p: b.encode() if isinstance(b, str) else b for p, b in files.items()}
    head, item, _ = service.create(
        "p", "Guides", "editor", collection, [(f"Guides/{p}", len(b)) for p, b in data.items()]
    )
    listed = json.loads(service.files.get_json(prefix("p", head.id, item.id) + "/listing.json"))[
        "files"
    ]
    for entry in listed:
        service.files.write(entry["key"], data[entry["path"]], "application/octet-stream")
    return head, service.imported("p", item.id)


def prepared(service, files, collection=""):
    head, item = uploaded(service, files, collection)
    item = service.uploaded("p", item.id, item.version)
    service.prepare({"project_id": "p", "import_id": item.id})
    return head, service.imported("p", item.id)


def analyzed(service, item, failed=(), removals=()):
    service.failing = set(failed)
    item = service.confirm("p", item.id, item.version, list(removals))
    event = {"project_id": "p", "import_id": item.id, "token": item.run_token}
    if service.enqueue(event)["finish"]:
        service.finish(event)
    return service.imported("p", item.id)


def test_changes_analyze_once_failed_replacements_keep_previous_sources(service):
    head, first = prepared(service, {"a.md": "# A\nFirst", "b.md": "# B\nKeep"})
    assert VisibleDocuments(service.documents, service.records).list("p") == []
    first = analyzed(service, first)
    before = {d.source.path: d.id for d in service.visible("p")}
    original = {k: tuple(v) for k, v in service.files.items.items() if "/analysis/" in k}
    _, second = prepared(service, {"a.md": "# A\nChanged"}, head.id)
    plan = service.manifest(second)
    assert plan["units"][0]["change"] == "changed"
    assert [u["path"] for u in plan["missing"]] == ["b.md"]
    second = analyzed(service, second, failed={"a.md"})
    assert second.failed == 1 and second.completed == 0
    assert {d.source.path: d.id for d in service.visible("p")} == before
    for key, versions in original.items():
        assert tuple(service.files.items[key]) == versions
    _, third = prepared(service, {"a.md": "# A\nChanged again"}, head.id)
    assert service.manifest(third)["units"][0]["previous_id"] == before["a.md"]


def test_identical_import_reuses_documents_and_never_starts_models(service):
    head, first = prepared(service, {"a.md": "# A\nOriginal"})
    analyzed(service, first)
    ids = [d.id for d in service.visible("p")]
    assert service.analyses == ["a.md"]
    _, second = prepared(service, {"a.md": "# A\nOriginal"}, head.id)
    assert second.unchanged == 1
    second = analyzed(service, second)
    assert service.analyses == ["a.md"]
    assert [d.id for d in service.visible("p")] == ids
    assert second.completed == 1 and second.phase == "review"


def test_import_pins_knowledge_on_confirmation_for_all_queued_documents(service):
    from application.artifacts import InMemoryArtifactStore
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.model import Concept, KnowledgeSnapshot

    service.artifacts = InMemoryArtifactStore()

    def publish(number):
        active = service.knowledge.active("p")
        publish_version(
            service.artifacts,
            service.knowledge,
            KnowledgeSnapshot(
                project_id="p",
                version=number,
                created_at=datetime.now(UTC),
                analysis_runs=[],
                tables=[],
                joins=[],
                code_domains=[],
                metrics=[],
                concepts=[Concept(name=f"epoch_{number}", label=f"Epoch {number}")],
            ),
            origin="test",
            applied="approved",
            replaces=active.version if active else None,
        )

    _, item = prepared(service, {"a.md": "# A\nFirst", "b.md": "# B\nSecond"})
    publish(1)
    item = service.confirm("p", item.id, item.version, [])
    assert item.knowledge_basis.version == 1
    publish(2)
    service.queue = Held()
    service.enqueue({"project_id": "p", "import_id": item.id, "token": item.run_token})
    queued_documents = [service.documents.get("p", j.document_id) for j in service.queue.jobs]
    assert len(queued_documents) == 2
    assert {d.knowledge_basis.version for d in queued_documents} == {1}


def test_explicit_removals_change_membership_without_erasing_history(service):
    head, first = prepared(service, {"a.md": "A", "b.md": "B"})
    analyzed(service, first)
    old = {d.source.path: d for d in service.visible("p")}
    _, second = prepared(service, {"a.md": "A"}, head.id)
    analyzed(service, second, removals=["b.md"])
    assert [d.source.path for d in service.visible("p")] == ["a.md"]
    assert service.documents.get("p", old["b.md"].id) is not None


def test_one_review_batch_retains_provenance_and_stale_writes_are_refused(service):
    _, item = prepared(service, {"a.md": "A", "b.md": "B"})
    item = analyzed(service, item)
    root = prefix("p", item.collection_id, item.id)
    groups = json.loads(service.files.get_json(root + "/proposals.json"))
    [group] = groups
    assert len(group["alternatives"]) == 1 and len(group["alternatives"][0]["evidence"]) == 2
    ids = service.propose("p", item.id, item.version, {group["id"]: group["alternatives"][0]["id"]})
    [change] = service.changes.pending("p")
    assert ids == [change.id] and change.status == "pending"
    assert len(change.evidence_by_change[0]) == 2
    with pytest.raises(CollectionChanged):
        service.propose("p", item.id, item.version, {})
    assert service.knowledge.active("p") is None


def _indexed(service, search, text_of):
    for document in service.visible("p"):
        segment = Segment(index=0, kind="section", text=text_of(document))
        save_segment(service.files, "p", document.id, segment, 1)
        analysis = DocumentAnalysis(
            project_id="p",
            document_id=document.id,
            version=1,
            content_version=1,
            created_at=datetime.now(UTC),
            model="test",
            prompt_version="test",
        )
        marker = search.index(document, analysis, [segment])
        service.documents.put(
            document.model_copy(update={"search_indexed": True, "search_index": marker})
        )


def _search(service, embedding):
    from application.documents.document_search import DocumentSearch
    from application.search.search_index import InMemorySearchIndex

    memory = InMemorySearchIndex(2)
    search = DocumentSearch(
        VisibleDocuments(service.documents, service.records),
        service.files,
        embedding,
        "test",
        memory.index(),
        2,
        collection_documents=service.searchable,
    )
    return search, memory


def test_a_collection_is_ranked_whole_by_one_filter_of_the_search_index(service):
    def embedding(text, purpose):
        # The devices document (its card too) is about enrolling.
        return [1.0, 0.0] if "enroll" in text.lower() or "devices" in text else [0.0, 1.0]

    head, item = prepared(
        service,
        {
            "a_revenue.md": "# Revenue\nRevenue details.",
            "z_devices.md": "# Devices\nEnrollment details.",
        },
    )
    item = analyzed(service, item)
    search, memory = _search(service, embedding)
    _indexed(
        service,
        search,
        lambda d: "Enrollment is pending." if "devices" in d.name else "Revenue information.",
    )
    found = search.search("p", "never enrolled", collection_id=head.id, limit=1)
    assert found["matches"][0]["name"] == "z_devices.md"
    assert found["matches"][0]["source"]["collection_id"] == head.id
    # One query, filtered to the project and the collection's current documents.
    current = {f"{d.id}#{d.analysis_version}" for d in service.visible("p")}
    # One query of its passages (and one of the same documents' cards).
    [(_, query), (_, cards)] = memory.queries
    assert query.filter.parts[0].value == "p" and set(query.filter.parts[1].values) == current
    assert cards.filter.parts[1] == query.filter.parts[1]
    # A project-wide search asks for the collection's documents beside its own.
    memory.queries.clear()
    assert search.search("p", "never enrolled", limit=1)["matches"][0]["name"] == "z_devices.md"
    [(_, query), _] = memory.queries
    assert current <= set(query.filter.parts[1].values)
    with pytest.raises(LookupError):
        search.search("p", "never enrolled", collection_id="different")


def test_a_replaced_collection_document_keeps_its_vectors_but_is_never_returned(service):
    def embedding(text, purpose):
        return [1.0, 0.0] if "enroll" in text.lower() else [0.0, 1.0]

    head, first = prepared(service, {"a.md": "# A\nEnrollment first."})
    analyzed(service, first)
    search, memory = _search(service, embedding)
    _indexed(service, search, lambda d: "Enrollment comes first.")
    [old] = service.visible("p")
    _, second = prepared(service, {"a.md": "# A\nEnrollment changed."}, head.id)
    analyzed(service, second)
    [new] = service.visible("p")
    assert new.id != old.id
    _indexed(service, search, lambda d: "Enrollment comes later.")
    assert any(key.startswith(f"p#{old.id}#") for key in memory.items["documents-v1"])
    found = search.search("p", "enrollment", collection_id=head.id)
    assert [m["document_id"] for m in found["matches"]] == [new.id]


def test_an_old_workflow_failure_cannot_fail_a_new_attempt(service):
    _, item = prepared(service, {"a.md": "A"})
    old = item.run_token
    current = service.confirm("p", item.id, item.version, [])
    assert current.run_token != old
    result = service.fail(
        {"project_id": "p", "import_id": item.id, "token": old, "error": "old failure"}
    )
    assert result == {"stale": True}
    assert service.imported("p", item.id).phase == "analyzing"


def test_overdue_collection_is_recoverable_and_does_not_publish_new_members(service):
    from datetime import timedelta

    from application.analysis.deadlines import QUEUE_TIMEOUT_SECONDS

    head, item = prepared(service, {"a.md": "A"})
    item = service.confirm("p", item.id, item.version, [])
    service.records.put_import(
        item.model_copy(
            update={
                "started_at": datetime.now(UTC) - timedelta(seconds=QUEUE_TIMEOUT_SECONDS + 601)
            }
        ),
        item.version,
    )
    assert service.imported("p", item.id).phase == "failed"
    assert service.head("p", head.id).document_ids == []


def test_proposal_submission_reuses_pending_changes_when_selection_expands(service):
    _, item = prepared(service, {"a.md": "A", "b.md": "B"})
    item = analyzed(service, item)
    root = prefix("p", item.collection_id, item.id)
    [group] = json.loads(service.files.get_json(root + "/proposals.json"))
    selection = {group["id"]: group["alternatives"][0]["id"]}
    first = service.propose("p", item.id, item.version, selection)
    current = service.imported("p", item.id)
    second = service.propose("p", item.id, current.version, selection)
    assert first == second
    assert len(service.changes.pending("p")) == 1


def relation_review(service, descriptions=("An employee",)):
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.model import KnowledgeSnapshot

    service.changes._knowledge = service.knowledge
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    publish_version(
        service.artifacts,
        service.knowledge,
        snapshot,
        origin="seed",
        applied="approved",
        replaces=None,
    )
    _, item = prepared(service, {"a.md": "A"})
    item = analyzed(service, item)
    [doc] = service.visible("p")
    source = {"document_id": doc.id, "path": "a.md", "fingerprint": "original"}
    groups = [
        {
            "id": "person",
            "kind": "concept",
            "name": "person",
            "alternatives": [
                {
                    "id": str(i),
                    "value": {"name": "person", "label": "Person", "description": text},
                    "evidence": [],
                    "sources": [source],
                }
                for i, text in enumerate(descriptions)
            ],
        },
        *[
            {
                "id": name,
                "kind": "relation",
                "name": name,
                "alternatives": [
                    {
                        "id": name,
                        "value": {
                            "name": name,
                            "label": name,
                            "domain": "person",
                            "range": "person",
                        },
                        "evidence": [],
                        "sources": [source],
                    },
                ],
            }
            for name in ("knows", "likes")
        ],
    ]
    service.files.put_json(
        prefix("p", item.collection_id, item.id) + "/proposals.json",
        json.dumps(groups),
    )
    return item, snapshot


def review_options(service, item):
    review = service.review("p", item.id)
    return review, {group["name"]: group for group in review["items"]}


def test_review_fetches_only_missing_source_metadata_and_keeps_prerequisite_evidence_in_token(
    service, monkeypatch
):
    item, _ = relation_review(service)
    key = prefix("p", item.collection_id, item.id) + "/proposals.json"
    raw = json.loads(service.files.get_json(key))
    document_id = raw[0]["alternatives"][0]["sources"][0]["document_id"]
    reads = []
    get_many = service.documents.get_many

    def read(project, ids):
        reads.append(ids)
        return get_many(project, ids)

    def no_listing(*args, **kwargs):
        pytest.fail("Review must not enumerate unrelated project documents")

    monkeypatch.setattr(service.documents, "get_many", read)
    monkeypatch.setattr(service.documents, "list", no_listing)
    first = service.review("p", item.id)
    assert reads == [[document_id]]
    for group in raw:
        for option in group["alternatives"]:
            for source in option["sources"]:
                source["original_family"] = "known-family"
    service.files.put_json(key, json.dumps(raw))
    reads.clear()
    current = service.review("p", item.id)
    assert reads == []
    relation = next(g for g in current["items"] if g["kind"] == "relation")
    dependency = relation["alternatives"][0]["requires"][0]["alternatives"][0]
    assert set(dependency) == {"id", "value", "state"}
    # A dependency's complete evidence still affects the token, even when it is
    # displayed in its own group rather than copied into each relation.
    raw[0]["alternatives"][0]["evidence"] = ["new prerequisite evidence"]
    service.files.put_json(key, json.dumps(raw))
    changed = service.review("p", item.id)
    assert current["review_token"] != changed["review_token"]
    assert first["counts"] == current["counts"] == changed["counts"]


def send_review(service, item, selected):
    review = service.review("p", item.id)
    return service.propose(
        "p",
        item.id,
        service.imported("p", item.id).version,
        selected,
        review["review_token"],
    )


def test_applying_shared_concept_keeps_remaining_relation_pending_and_reuses_it(service):
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.edit import apply_changes, recorded

    item, snapshot = relation_review(service)
    _, groups = review_options(service, item)
    selected = {g["id"]: g["alternatives"][0]["id"] for g in groups.values()}
    ids = send_review(service, item, selected)
    assert len(ids) == 2
    first, second = [service.changes.get("p", id) for id in ids]
    applied = recorded(snapshot, first.changes).model_copy(update={"version": 2})
    publish_version(
        service.artifacts,
        service.knowledge,
        applied,
        origin="change:" + first.id,
        applied="approved",
        replaces=1,
    )
    service.changes.put(first.model_copy(update={"status": "applied"}))
    _, groups = review_options(service, item)
    remaining = groups[second.changes[-1].relation.name]
    [option] = remaining["alternatives"]
    assert option["state"] == "pending" and option["change_id"] == second.id
    assert option["requires"] == []
    assert send_review(service, item, {remaining["id"]: option["id"]}) == [second.id]
    assert len(service.changes.pending("p")) == 1
    assert len(apply_changes(applied, second.changes).relation_types) == 2


@pytest.mark.parametrize("remember", [False, True])
def test_ambiguous_prerequisites_report_only_the_selected_pending_or_rejected_combination(
    service,
    remember,
):
    from application.knowledge.change_store import ReviewRejection

    item, _ = relation_review(service, ("An employee", "A customer"))
    _, groups = review_options(service, item)
    person, relation = groups["person"], groups["knows"]
    employee, customer = person["alternatives"]
    [option] = relation["alternatives"]
    selected = {person["id"]: employee["id"], relation["id"]: option["id"]}
    [id] = send_review(service, item, selected)
    if remember:
        stored = service.changes.get("p", id)
        receipt = ReviewRejection(
            project_id="p",
            scope=stored.review_scope,
            key=stored.review_key,
            change_id=id,
            title=stored.title,
            reason="Not this definition",
            by="editor",
            at=datetime.now(UTC),
            knowledge_version=1,
            source_revision=0,
        )
        service.changes.put(
            stored.model_copy(update={"status": "discarded", "rejection": receipt}),
            service.changes.claim("p", id),
        )
    _, updated = review_options(service, item)
    [shown] = updated["knows"]["alternatives"]
    assert shown["state"] == "choose"
    [combination] = shown["combinations"]
    assert combination["selection"] == {person["id"]: employee["id"]}
    assert combination["state"] == ("rejected" if remember else "pending")
    if remember:
        with pytest.raises(CollectionChanged):
            send_review(service, item, selected)
    else:
        assert send_review(service, item, selected) == [id]
    # A different definition is independently reviewable, even for the same relation.
    other = send_review(service, item, {**selected, person["id"]: customer["id"]})
    assert any(value != id for value in other)
    assert len(service.changes.pending("p")) == (1 if remember else 2)


def test_changed_sources_do_not_reuse_a_previous_pending_combination(service):
    item, _ = relation_review(service, ("An employee", "A customer"))
    _, groups = review_options(service, item)
    selected = {g["id"]: g["alternatives"][0]["id"] for g in groups.values()}
    send_review(service, item, selected)
    key = prefix("p", item.collection_id, item.id) + "/proposals.json"
    changed = json.loads(service.files.get_json(key))
    changed[0]["alternatives"][0]["sources"][0]["fingerprint"] = "changed-source"
    service.files.put_json(key, json.dumps(changed))
    _, groups = review_options(service, item)
    assert groups["knows"]["alternatives"][0]["combinations"] == []


def test_late_workflow_failure_keeps_an_already_published_collection(service):
    head, item = prepared(service, {"a.md": "A"})
    item = analyzed(service, item)
    before = service.head("p", head.id).document_ids
    assert service.fail(
        {"project_id": "p", "import_id": item.id, "token": item.run_token, "error": "late"}
    ) == {"kept": True}
    assert service.imported("p", item.id).phase == "review"
    assert service.head("p", head.id).document_ids == before


def test_a_prepared_collection_never_confirmed_does_not_keep_its_project_from_deletion(service):
    from application.analysis.analysis_store import InMemoryAnalysisRepository
    from application.projects.project_deletion import busy_with
    from application.projects.source_store import InMemorySourceRepository

    def busy():
        return busy_with(
            "p",
            InMemorySourceRepository(),
            InMemoryAnalysisRepository(),
            service.documents,
            service.records,
        )

    _, item = uploaded(service, {"a.md": "A"})
    item = service.uploaded("p", item.id, item.version)
    assert "Guides" in busy()  # its preparation runs
    service.prepare({"project_id": "p", "import_id": item.id})
    # Its documents wait as uploaded until the import is confirmed, or for good.
    assert {d.status for d in service.documents.list("p")} == {"uploaded"}
    assert busy() == ""
    item = service.imported("p", item.id)
    item = service.confirm("p", item.id, item.version, [])
    service.queue = Held()
    service.enqueue({"project_id": "p", "import_id": item.id})
    # Waiting their turn in the queue they run nothing: a deleted project's are never begun.
    [waiting] = service.documents.list("p")
    assert waiting.status == "processing" and waiting.queue_ticket == 1
    assert busy() == ""
    service.documents.put(waiting.model_copy(update={"queue_ticket": None}))
    assert "a.md" in busy()  # its turn began


def test_each_file_has_its_own_link_signed_for_its_size_and_one_not_uploaded_stops_preparing(
    service,
):
    head, item, listed = service.create(
        "p",
        "Guides",
        "editor",
        "",
        [("Guides/a.md", 3), ("Guides/sub/b.md", 5), ("Guides/pack.zip", 9)],
    )
    assert listed == {"uploads": 2, "skipped": [{"path": "pack.zip", "reason": "archive"}]}
    links = service.upload_links("p", item.id, 0, 200)
    assert links["total"] == 2
    assert [(link["path"], link["url"].rsplit("?", 1)[1]) for link in links["links"]] == [
        ("a.md", "length=3"),
        ("sub/b.md", "length=5"),
    ]
    # The keys are the server's, by place in the listing: never a path the browser chose.
    assert all("/files/0000" in link["url"] for link in links["links"])
    root = prefix("p", head.id, item.id)
    service.files.write(root + "/files/00000", b"# A", "application/octet-stream")
    item = service.uploaded("p", item.id, item.version)
    with pytest.raises(ValueError, match=r"sub/b\.md"):
        service.prepare({"project_id": "p", "import_id": item.id})


def test_a_table_is_read_once_into_pages_and_a_page_of_rows_reads_only_its_own(
    service, monkeypatch
):
    from application.documents import collection_tables

    monkeypatch.setattr(collection_tables, "PAGE_ROWS", 3)
    rows = "".join(f"R-{100 + i // 2},{i},{'' if i == 4 else i * 2}\n" for i in range(10))
    _, item = prepared(service, {"cases/events.csv": "Ref,Seq,Hours\n" + rows})
    [table] = service.manifest(item)["tables"]
    assert (table["rows"], table["pages"]) == (10, 4)
    assert table["grouping"]["grouped_by"] == "Ref"
    [unit] = service.manifest(item)["units"]
    assert unit["metadata"]["grouped_by"] == "Ref" and unit["document_type"] == "table"
    read = []
    original = service.files.get_json
    monkeypatch.setattr(service.files, "get_json", lambda key: read.append(key) or original(key))
    page = service.table("p", item.id, "cases/events.csv", offset=4, limit=2)
    assert [r["Seq"] for r in page["rows"]] == ["4", "5"] and page["total"] == 10
    assert [k.rsplit("/", 1)[1] for k in read if "/tables/" in k] == ["00001.json"]
    found = service.table(
        "p",
        item.id,
        "cases/events.csv",
        group_by="Ref",
        aggregate_as="average",
        value_column="Hours",
    )
    # A blank is no number: the group of rows 4 and 5 averages its one value.
    assert found["rows"][2] == {"Ref": "R-102", "average(Hours)": "10", "numeric_rows": 1}
    assert found["total"] == 5 and found["source_rows"] == 10


def _searched(service):
    from application.documents.document_search import DocumentSearch
    from application.search.search_index import InMemorySearchIndex

    memory = InMemorySearchIndex(2)
    service.search = DocumentSearch(
        VisibleDocuments(service.documents, service.records),
        service.files,
        lambda text, purpose: [1.0, 0.0] if "enroll" in text.lower() else [0.0, 1.0],
        "test",
        memory.index(),
        2,
        collection_documents=service.searchable,
    )
    service.drop_vectors = service.search.forget
    service.queue.turns.reindex = service.search.reindex
    return memory


def test_a_publish_deletes_the_vectors_of_the_documents_the_collection_no_longer_has(service):
    memory = _searched(service)
    head, first = prepared(service, {"a.md": "# A\nFirst", "b.md": "# B\nKeep"})
    analyzed(service, first)
    before = {d.source.path: d for d in service.visible("p")}
    assert {key.split("#")[1] for key in memory.items["documents-v1"]} == {
        d.id for d in before.values()
    }
    _, second = prepared(service, {"a.md": "# A\nChanged"}, head.id)
    analyzed(service, second, removals=["b.md"])
    [now] = service.visible("p")
    # The replaced version's and the removed path's vectors are gone, only once the new
    # members were published; their records and files stay.
    assert {key.split("#")[1] for key in memory.items["documents-v1"]} == {now.id}
    for old in before.values():
        kept = service.documents.get("p", old.id)
        assert kept.status == "analyzed" and kept.search_index == "retired"
    found = service.search.search("p", "enrollment", collection_id=head.id)
    assert [m["document_id"] for m in found["matches"]] == [now.id]


def test_a_vector_delete_that_fails_is_said_and_done_at_the_next_publish(service, caplog):
    memory = _searched(service)
    head, first = prepared(service, {"a.md": "# A\nFirst"})
    analyzed(service, first)
    [old] = service.visible("p")
    forget = service.drop_vectors

    def refused(document):
        raise RuntimeError("index unavailable")

    service.drop_vectors = refused
    _, second = prepared(service, {"a.md": "# A\nSecond"}, head.id)
    second = analyzed(service, second)
    assert second.phase == "review"  # the import is not failed for it
    assert "were not deleted" in caplog.text
    assert any(key.startswith(f"p#{old.id}#") for key in memory.items["documents-v1"])
    assert service.documents.get("p", old.id).search_index != "retired"
    service.drop_vectors = forget
    _, third = prepared(service, {"a.md": "# A\nThird"}, head.id)
    analyzed(service, third)
    assert not any(key.startswith(f"p#{old.id}#") for key in memory.items["documents-v1"])


def test_a_document_included_again_is_indexed_again_without_being_read_again(service):
    memory = _searched(service)
    head, first = prepared(service, {"a.md": "# A\nEnrollment", "b.md": "# B\nOther"})
    analyzed(service, first)
    b = next(d for d in service.visible("p") if d.source.path == "b.md")
    _, second = prepared(service, {"a.md": "# A\nEnrollment"}, head.id)
    analyzed(service, second, removals=["b.md"])
    assert not any(key.startswith(f"p#{b.id}#") for key in memory.items["documents-v1"])
    _, third = prepared(service, {"a.md": "# A\nEnrollment", "b.md": "# B\nOther"}, head.id)
    third = analyzed(service, third)
    assert sorted(service.analyses) == ["a.md", "b.md"]  # each read once, ever
    assert third.completed == 2
    back = service.documents.get("p", b.id)
    assert back.search_index == "opensearch-1" and back.search_indexed
    assert any(key.startswith(f"p#{b.id}#") for key in memory.items["documents-v1"])


def test_a_queued_document_s_turn_begins_it_again_and_a_stale_or_cancelled_one_runs_nothing(
    service,
):
    from application.analysis.deadlines import CANCELLED, DEADLINE_PASSED, START_FAILED
    from application.documents.document_queue import MOST_TURNS, QueueTurns

    _, item = prepared(service, {"a.md": "A", "b.md": "B", "c.md": "C"})
    item = service.confirm("p", item.id, item.version, [])
    held = service.queue = Held()
    service.enqueue({"project_id": "p", "import_id": item.id})
    assert [j.ticket for j in held.jobs] == [1, 2, 3]
    served = []
    turns = QueueTurns(
        service.documents, served.append, service.record_document, service.current_job
    )
    first, second, third = held.jobs
    claim = turns.claim(first)
    begun = service.documents.get("p", first.document_id)
    assert claim["run"] and served == [1]
    assert begun.queue_ticket is None and begun.started_at.isoformat() != first.started_at
    assert claim["input"]["started_at"] == begun.started_at.isoformat()
    assert turns.claim(first) == {"run": False, "skipped": "stale"}  # taken again
    # Its analysis ended writing no end: failed, and counted for its import.
    assert turns.done(first, claim) == {"finish": None}
    assert service.documents.get("p", first.document_id).error == DEADLINE_PASSED
    assert service.imported("p", item.id).failed == 1
    # Taken past MOST_TURNS without beginning: failed, never holding the queue.
    assert turns.claim(second, MOST_TURNS + 1) == {"run": False, "failed": START_FAILED}
    turns.done(second, {"run": False, "failed": START_FAILED})
    service.cancel("p", item.id, service.imported("p", item.id).version)
    assert service.documents.get("p", third.document_id).error == CANCELLED
    assert turns.claim(third)["run"] is False


def test_documents_wait_one_behind_another_in_the_order_asked(service):
    from application.analysis.deadlines import document
    from application.documents.document_queue import job_of, queued
    from core.documents.model import Document

    order, running = [], []

    def run(doc):
        running.append(doc.id)
        assert len(running) == 1, "two documents were analyzed at once"
        # A document asked for while another is analyzed waits behind it.
        if doc.id == "d1":
            later = queued(make("d3"), queue.tickets(1)[0])
            service.documents.put(later)
            queue.send([job_of(later)])
        order.append(doc.id)
        running.remove(doc.id)
        service.documents.put(doc.model_copy(update={"status": "analyzed", "queue_ticket": None}))

    def make(id):
        return Document(
            id=id,
            project_id="p",
            name=f"{id}.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=datetime.now(UTC),
        )

    queue = InlineDocumentQueue(service.documents, run)
    jobs = []
    for id, ticket in zip(["d1", "d2"], queue.tickets(2), strict=True):
        waiting = queued(make(id), ticket)
        service.documents.put(waiting)
        jobs.append(job_of(waiting))
    # Waiting days behind a large collection is no deadline passed; its turn's is.
    from datetime import timedelta

    late = datetime.now(UTC) + timedelta(days=3)
    assert document(service.documents.get("p", "d2"), late).status == "processing"
    queue.send(jobs)
    assert order == ["d1", "d2", "d3"] and queue.serving() == 3


def test_lanes_share_the_stage_s_model_calls_so_no_more_are_made_at_once():
    from application.documents.document_queue import MODEL_CALLS_AT_ONCE, pages_at_once

    assert MODEL_CALLS_AT_ONCE == 30
    assert [pages_at_once(n) for n in (1, 2, 4, 8, 30, 40)] == [30, 15, 7, 3, 1, 1]
    for lanes in range(1, 31):
        assert lanes * pages_at_once(lanes) <= MODEL_CALLS_AT_ONCE


def test_a_long_document_widens_as_other_lanes_finish_and_narrows_as_they_fill():
    from application.documents.document_queue import (
        MODEL_CALLS_AT_ONCE,
        InMemoryModelCalls,
        pages_at_once,
    )

    calls, floor = InMemoryModelCalls(), pages_at_once(8)
    assert floor == 3
    assert calls.reserve("long", floor) == 30  # alone: the whole budget
    # Seven more turns begin: each gets what is left, at least its floor.
    others = [calls.reserve(f"d{i}", floor) for i in range(7)]
    assert others == [3] * 7
    # The long one's next wave narrows to what they leave.
    assert calls.reserve("long", floor) == MODEL_CALLS_AT_ONCE - 21
    held = sum(w for w, _ in calls.held.values())
    assert held == MODEL_CALLS_AT_ONCE
    # As they finish, the long one widens again, wave by wave.
    for i in range(7):
        calls.release(f"d{i}")
    assert calls.reserve("long", floor) == 30


def test_a_wave_is_twice_its_width_and_says_where_the_next_begins():
    from application.documents.document_pipeline import DocumentPipeline
    from application.documents.document_queue import InMemoryModelCalls
    from application.documents.document_store import InMemoryDocumentRepository
    from core.documents.model import Document

    documents = InMemoryDocumentRepository()
    documents.put(
        Document(
            id="d",
            project_id="p",
            name="d.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=datetime.now(UTC),
        )
    )
    pipeline = DocumentPipeline(
        documents, None, None, None, "m", query_factory=None, model_client=None
    )
    pipeline.calls = InMemoryModelCalls()
    pipeline.calls.reserve("another", 3)
    pipeline.calls.held["another"] = (20, 9e12)
    items = list(range(50))
    event = {"project_id": "p", "document_id": "d", "items": items, "request": {"pages_at_once": 3}}
    first = pipeline.wave({**event, "cursor": 0})
    assert (first["width"], first["items"], first["cursor"], first["done"]) == (
        10,
        items[:20],
        20,
        False,
    )
    pipeline.calls.release("another")
    second = pipeline.wave({**event, "cursor": 20})
    assert (second["width"], second["cursor"], second["done"]) == (30, 50, True)


def test_a_collection_finishes_under_review_mode_over_documents_with_entities(service):
    """The finish observes each document's reading again for the knowledge's new
    candidates: with its entities and relations, as its publish registered it (a
    reading stripped of them reads as a different analysis, which review mode refuses)."""
    from application.knowledge.expansion_intake import ExpansionIntake, observe_document
    from application.knowledge.expansion_registry import ExpansionRegistry
    from application.knowledge.expansion_store import InMemoryExpansionRepository
    from core.documents.model import DocumentEntity, DocumentRelation

    service.expansion = ExpansionIntake(
        ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore()), mode="review"
    )
    text = "A profile defines enrollment settings."
    evidence = Evidence(segment=0, start=0, end=len(text), quote=text)

    def analyze(document):
        service.analyses.append(document.source.path)
        version = document.processing_version
        save_segment(
            service.files, "p", document.id, Segment(index=0, kind="section", text=text), version
        )
        analysis = DocumentAnalysis(
            project_id="p",
            document_id=document.id,
            version=version,
            content_version=version,
            created_at=datetime.now(UTC),
            model="test",
            prompt_version="test",
            summary="Profile settings",
            entities=[
                DocumentEntity(id="e1", name="Profile", concept="policy", mentions=[evidence]),
                DocumentEntity(id="e2", name="Enrollment", concept="process", mentions=[evidence]),
            ],
            relations=[
                DocumentRelation(
                    id="r1", subject="e1", predicate="defines", object="e2", evidence=evidence
                )
            ],
            statements=[
                DocumentStatement(
                    id="s", kind="definition", term="Profile", text=text, evidence=evidence
                )
            ],
        )
        save_analysis(service.files, analysis)
        analyzed = document.model_copy(
            update={
                "status": "analyzed",
                "analysis_version": version,
                "content_version": version,
                "segments": 1,
            }
        )
        service.documents.put(analyzed)
        # As the pipeline's publish does: the reading registered whole.
        observe_document(service.expansion, analyzed, analysis)

    service.queue.run = analyze
    _, item = prepared(service, {"a.md": "# A\n\nProfiles.", "b.md": "# B\n\nEnrollment."})
    item = analyzed(service, item)
    assert item.phase == "review" and item.failed == 0
    assert len(service.head("p", item.collection_id).document_ids) == 2
