"""Collection lifecycle regressions using production preparation and queue completion."""

from application.documents.source_knowledge import PREFIX, SourceKnowledgeStore, unit
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.tests import test_document_collections as f
from core.knowledge.edit import ConceptAdd


def setup(publish=True):
    service = f.service.__wrapped__()
    f._searched(service)
    store = SourceKnowledgeStore(
        InMemoryExpansionRepository(),
        service.files,
        service.documents,
        service.records,
        service.knowledge,
    )
    service.source_knowledge = store
    original = service.queue.run

    def run(doc):
        original(doc)
        current = service.documents.get(doc.project_id, doc.id)
        if current.status == "analyzed":
            store.reindex(current)

    if publish:
        service.queue.run = run
    return service, store, run


def graph_documents(store):
    result, cursor = set(), ""
    while True:
        page = store.page("p", cursor)
        result.update(s["document_id"] for s in page["source_revisions"])
        cursor = page["next"]
        if not cursor:
            return sorted(result)


def restore_retired_document():
    service, store, _ = setup()
    head, first = f.prepared(service, {"a.md": "# A\nEnrollment", "b.md": "# B\nOther"})
    f.analyzed(service, first)
    b = next(d for d in service.visible("p") if d.source.path == "b.md")
    assert b.id in graph_documents(store)
    _, second = f.prepared(service, {"a.md": "# A\nEnrollment"}, head.id)
    f.analyzed(service, second, removals=["b.md"])
    assert b.id not in graph_documents(store)
    _, third = f.prepared(service, {"a.md": "# A\nEnrollment", "b.md": "# B\nOther"}, head.id)
    f.analyzed(service, third)
    restored = service.documents.get("p", b.id)
    result = {
        "collection_members": [d.id for d in service.visible("p")],
        "restored_document_id": b.id,
        "restored_status": restored.status,
        "restored_search_index": restored.search_index,
        "graph_documents": graph_documents(store),
        "analyses": service.analyses,
        "restored_graph_missing": b.id not in graph_documents(store),
    }
    return result


def failed_then_cancelled_replacement():
    service, store, _ = setup()
    head, first = f.prepared(service, {"a.md": "# A\nOriginal"})
    f.analyzed(service, first)
    original_doc = service.visible("p")[0]
    queue = service.queue
    held = f.Held()
    service.queue = held
    _, second = f.prepared(service, {"a.md": "# A\nReplacement 1", "b.md": "# B"}, head.id)
    second = service.confirm("p", second.id, second.version, [])
    service.enqueue({"project_id": "p", "import_id": second.id, "token": second.run_token})
    a_job = next(
        j for j in held.jobs if service.documents.get("p", j.document_id).source.path == "a.md"
    )
    queue._turn(a_job)
    service.fail(
        {
            "project_id": "p",
            "import_id": second.id,
            "token": second.run_token,
            "error": "workflow died before remaining page finished",
        }
    )
    after_failure = graph_documents(store)
    assert after_failure == [original_doc.id]
    held.jobs = []
    _, third = f.prepared(service, {"a.md": "# A\nReplacement 2", "c.md": "# C"}, head.id)
    third = service.confirm("p", third.id, third.version, [])
    service.enqueue({"project_id": "p", "import_id": third.id, "token": third.run_token})
    a_job = next(
        j for j in held.jobs if service.documents.get("p", j.document_id).source.path == "a.md"
    )
    queue._turn(a_job)
    old = store.records.get("p", PREFIX + unit(original_doc))
    previous_before_cancel = old.data.get("previous", {}).get("document_id")
    service.cancel("p", third.id, service.imported("p", third.id).version)
    return {
        "original_document_id": original_doc.id,
        "graph_after_first_failure": after_failure,
        "previous_before_second_cancel": previous_before_cancel,
        "collection_members_after_cancel": [d.id for d in service.visible("p")],
        "graph_documents_after_cancel": graph_documents(store),
        "original_graph_missing": original_doc.id not in graph_documents(store),
    }


def legacy_rejection_new_content():
    service, store, run = setup(publish=False)
    head, first = f.prepared(service, {"a.md": "# A\nOriginal"})
    f.analyzed(service, first)
    original_doc = service.visible("p")[0]
    registry = ExpansionRegistry(store.records, service.artifacts)
    candidate = registry.observe(
        "p",
        ConceptAdd(name="profile", label="Profile", source="document:" + original_doc.id),
        source_kind="document",
        source_id=original_doc.id,
        content_version="1",
        locator="concept",
        extractor="old",
        run_id="old",
        knowledge_version=0,
        references=[],
    )
    row = store.records.get("p", "CANDIDATE#" + candidate.id)
    store.records.transact(
        "p", {row.key: row.revision}, {row.key: {**row.data, "status": "rejected"}}
    )
    assert not store.blocked(original_doc)
    service.queue.run = run
    _, second = f.prepared(service, {"a.md": "# A\nOriginal with small update"}, head.id)
    f.analyzed(service, second)
    replacement = service.visible("p")[0]
    return {
        "prior_rejected_document_id": original_doc.id,
        "new_document_id": replacement.id,
        "same_source_unit": unit(original_doc) == unit(replacement),
        "rejection_still_rejected": registry.candidate("p", candidate.id).status,
        "replacement_blocked": bool(store.blocked(replacement)),
        "graph_documents": graph_documents(store),
        "rejected_unit_published": replacement.id in graph_documents(store),
    }


def test_readding_identical_removed_page_restores_search_and_graph_without_model_calls():
    result = restore_retired_document()
    assert not result["restored_graph_missing"]
    assert result["restored_search_index"] != "retired"
    assert result["analyses"] == ["a.md", "b.md"]


def test_failed_then_cancelled_replacement_preserves_last_accepted_graph():
    result = failed_then_cancelled_replacement()
    assert not result["original_graph_missing"]
    assert result["previous_before_second_cancel"] == result["original_document_id"]


def test_rejection_follows_source_path_across_changed_document_ids():
    result = legacy_rejection_new_content()
    assert result["replacement_blocked"]
    assert not result["rejected_unit_published"]


def test_failed_first_import_keeps_completed_pages_until_explicit_cancellation():
    from application.documents.collection_store import VisibleDocuments

    service, store, _ = setup()
    queue = service.queue
    held = f.Held()
    service.queue = held
    _, first = f.prepared(service, {"a.md": "# A\nComplete", "b.md": "# B\nWaiting"})
    first = service.confirm("p", first.id, first.version, [])
    event = {"project_id": "p", "import_id": first.id, "token": first.run_token}
    service.enqueue(event)
    job = held.jobs[0]
    queue._turn(job)
    before = graph_documents(store)
    assert before == [job.document_id]
    service.fail({**event, "error": "remaining workflow failed"})
    assert graph_documents(store) == before
    reader = VisibleDocuments(service.documents, service.records)
    assert reader.get("p", job.document_id)
    assert job.document_id in {d.id for d in reader.list("p")}
    service.cancel("p", first.id, service.imported("p", first.id).version)
    assert graph_documents(store) == []
    assert reader.get("p", job.document_id) is None


def lifecycle_snapshot(s, store):
    from application.documents.collection_store import VisibleDocuments

    reader = VisibleDocuments(s.documents, s.records)
    return {"graph": graph_documents(store), "visible": [d.id for d in reader.list("p")]}


def failed_initial_then_retry():
    s, store, _ = setup()
    queue = s.queue
    held = f.Held()
    s.queue = held
    head, first = f.prepared(s, {"a.md": "A complete", "b.md": "B waiting"})
    first = s.confirm("p", first.id, first.version, [])
    event = {"project_id": "p", "import_id": first.id, "token": first.run_token}
    s.enqueue(event)
    a_job = next(j for j in held.jobs if s.documents.get("p", j.document_id).source.path == "a.md")
    queue._turn(a_job)
    s.fail({**event, "error": "Workflow failed after A complete"})
    before = lifecycle_snapshot(s, store)
    _, second = f.prepared(
        s, {"a.md": "A complete", "b.md": "B waiting", "c.md": "C waiting"}, head.id
    )
    after_prepared = lifecycle_snapshot(s, store)
    second = s.confirm("p", second.id, second.version, [])
    held.jobs = []
    s.enqueue({"project_id": "p", "import_id": second.id, "token": second.run_token})
    after_enqueued = lifecycle_snapshot(s, store)
    b_job = next(j for j in held.jobs if s.documents.get("p", j.document_id).source.path == "b.md")
    error = ""
    try:
        queue._turn(b_job)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    after_b = lifecycle_snapshot(s, store)
    s.fail(
        {
            "project_id": "p",
            "import_id": second.id,
            "token": second.run_token,
            "error": "retry failed before C completed",
        }
    )
    after_retry_failure = lifecycle_snapshot(s, store)
    return {
        "case": "retry after failed first import",
        "a_id": a_job.document_id,
        "b_id": b_job.document_id,
        "before_retry": before,
        "after_prepared": after_prepared,
        "after_enqueued": after_enqueued,
        "b_complete_error": error,
        "after_b_complete": after_b,
        "after_retry_failure": after_retry_failure,
    }


def retired_page_readded_partial():
    s, store, _ = setup()
    head, first = f.prepared(s, {"a.md": "A complete", "b.md": "B complete"})
    f.analyzed(s, first)
    b = next(d for d in s.visible("p") if d.source.path == "b.md")
    _, second = f.prepared(s, {"a.md": "A complete"}, head.id)
    f.analyzed(s, second, removals=["b.md"])
    queue = s.queue
    held = f.Held()
    s.queue = held
    _, third = f.prepared(
        s, {"a.md": "A complete", "b.md": "B complete", "c.md": "C waiting"}, head.id
    )
    third = s.confirm("p", third.id, third.version, [])
    event = {"project_id": "p", "import_id": third.id, "token": third.run_token}
    s.enqueue(event)
    before_reindex = lifecycle_snapshot(s, store)
    b_job = next(j for j in held.jobs if j.document_id == b.id)
    queue._turn(b_job)
    after_reindex = lifecycle_snapshot(s, store)
    return {
        "case": "readd identical retired B while C waits",
        "b_id": b.id,
        "job_kind": b_job.kind,
        "search_index": s.documents.get("p", b.id).search_index,
        "phase": s.imported("p", third.id).phase,
        "before_reindex": before_reindex,
        "after_reindex": after_reindex,
    }


def test_failed_initial_import_remains_usable_through_another_failed_attempt():
    result = failed_initial_then_retry()
    for stage in ("before_retry", "after_prepared", "after_enqueued"):
        assert result["a_id"] in result[stage]["graph"]
        assert result["a_id"] in result[stage]["visible"]
    assert result["b_complete_error"] == ""
    for stage in ("after_b_complete", "after_retry_failure"):
        assert set(result[stage]["graph"]) == {result["a_id"], result["b_id"]}
        assert set(result[stage]["visible"]) == {result["a_id"], result["b_id"]}


def test_retired_page_is_restored_before_remaining_pages_finish():
    result = retired_page_readded_partial()
    assert result["phase"] == "analyzing"
    assert result["b_id"] in result["after_reindex"]["graph"]
    assert result["b_id"] in result["after_reindex"]["visible"]


def test_two_maximum_size_memberships_fit_one_collection_record():
    from datetime import UTC, datetime

    from application.documents.collection_store import Collection

    head = Collection(
        id="c",
        project_id="p",
        name="Files",
        created_by="u",
        created_at=datetime.now(UTC),
        document_ids=["bundle-document-" + f"{i:028x}" for i in range(5000)],
        pending_document_ids=[f"{i + 5000:028x}" for i in range(5000)],
    )
    assert len(head.model_dump_json().encode()) < 400_000
    assert head.contains_pending("bundle-document-" + f"{7000:028x}")
    assert len(head.pending_ids()) == 5000
