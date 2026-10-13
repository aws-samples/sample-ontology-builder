import io
import json
import zipfile
from datetime import UTC, datetime

import pytest

from application.documents.collection_store import (
    CollectionChanged,
    InMemoryCollectionRepository,
    VisibleDocuments,
)
from application.documents.collections import Collections, prefix
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
    save_segment,
)
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.model import DocumentAnalysis, DocumentStatement, Evidence, Segment


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for path, data in files.items():
            z.writestr(path, data)
    return out.getvalue()


@pytest.fixture
def service():
    return Collections(
        InMemoryCollectionRepository(),
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryKnowledgeRepository(),
        None,
        InMemoryChangeRepository(),
    )


def prepared(service, files, collection=""):
    head, item, _ = service.create("p", "Guides", "editor", collection)
    service.files.write(
        prefix("p", head.id, item.id) + "/archive.zip", archive(files), "application/zip"
    )
    item = service.uploaded("p", item.id, item.version)
    service.prepare({"project_id": "p", "import_id": item.id})
    return head, service.imported("p", item.id)


def analyzed(service, item, failed=()):
    item = service.confirm("p", item.id, item.version, [])
    event = {"project_id": "p", "import_id": item.id}
    while not (batch := service.batch(event))["done"]:
        for id in batch["documents"]:
            doc = service.documents.get("p", id)
            service.start_document({**event, "document_id": id})
            if doc.source.path in failed:
                service.documents.put(doc.model_copy(update={"status": "failed"}))
            else:
                doc = service.documents.get("p", id)
                source = Segment(
                    index=0, kind="section", text="A profile defines enrollment settings."
                )
                save_segment(service.files, "p", id, source, 1)
                save_analysis(
                    service.files,
                    DocumentAnalysis(
                        project_id="p",
                        document_id=id,
                        version=1,
                        content_version=1,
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
                                evidence=Evidence(
                                    segment=0, start=0, end=len(source.text), quote=source.text
                                ),
                            )
                        ],
                    ),
                )
                service.documents.put(
                    doc.model_copy(
                        update={"status": "analyzed", "analysis_version": 1, "content_version": 1}
                    )
                )
            service.record_document({**event, "document_id": id, "attempt": item.attempt})
            service.record_document({**event, "document_id": id, "attempt": item.attempt})
        service.record_batch(batch)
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
    _, second = prepared(service, {"a.md": "# A\nOriginal"}, head.id)
    assert second.unchanged == 1
    second = service.confirm("p", second.id, second.version, [])
    batch = service.batch({"project_id": "p", "import_id": second.id})
    assert batch["documents"] == [] and not batch["done"]
    service.record_batch(batch)
    service.finish({"project_id": "p", "import_id": second.id})
    assert [d.id for d in service.visible("p")] == ids
    assert service.imported("p", second.id).completed == 1


def test_explicit_removals_change_membership_without_erasing_history(service):
    head, first = prepared(service, {"a.md": "A", "b.md": "B"})
    analyzed(service, first)
    old = {d.source.path: d for d in service.visible("p")}
    _, second = prepared(service, {"a.md": "A"}, head.id)
    second = service.confirm("p", second.id, second.version, ["b.md"])
    event = {"project_id": "p", "import_id": second.id}
    service.record_batch(service.batch(event))
    service.finish(event)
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
    from application.documents.document_vectors import InMemoryDocumentVectors

    memory = InMemoryDocumentVectors(2)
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


def test_a_collection_is_ranked_whole_by_one_query_of_the_vector_index(service):
    def embedding(text, purpose):
        return [1.0, 0.0] if "enroll" in text.lower() else [0.0, 1.0]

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
    assert not found["next_cursor"] and not found["incomplete"]
    # One query, filtered to the project and the collection, not a page of document ids.
    assert memory.queries == [{"$and": [{"project_id": "p"}, {"collection_id": head.id}]}]
    # A project-wide search asks the collection the same way, beside its own documents.
    memory.queries.clear()
    assert search.search("p", "never enrolled", limit=1)["matches"][0]["name"] == "z_devices.md"
    assert memory.queries == [{"$and": [{"project_id": "p"}, {"collection_id": head.id}]}]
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
    assert any(key.startswith(f"p#{old.id}#") for key in memory.items)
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

    from application.analysis.deadlines import COLLECTION_TIMEOUT_SECONDS

    head, item = prepared(service, {"a.md": "A"})
    item = service.confirm("p", item.id, item.version, [])
    service.records.put_import(
        item.model_copy(
            update={
                "started_at": datetime.now(UTC) - timedelta(seconds=COLLECTION_TIMEOUT_SECONDS + 61)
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

    _, item = prepared(service, {"a.md": "A"})
    # Its documents wait as uploaded until the import is confirmed, or for good.
    assert {d.status for d in service.documents.list("p")} == {"uploaded"}
    assert busy() == ""
    item = service.confirm("p", item.id, item.version, [])
    assert "Guides" in busy()
