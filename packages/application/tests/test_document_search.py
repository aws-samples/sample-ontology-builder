import base64
import json
from datetime import UTC, datetime

import pytest

import application.documents.document_search as module
from application.documents.document_search import INDEXED, DocumentSearch
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
    save_segment,
)
from application.search.search_index import (
    DOCUMENTS,
    InMemorySearchIndex,
    SearchHit,
    SearchIndex,
    SearchRecord,
    SearchResult,
)
from core.documents.model import Document, DocumentAnalysis, Segment


def service():
    def embedding(text, _purpose):
        return [0.0, 1.0] if "revenue" in text.casefold() else [1.0, 0.0]

    memory = InMemorySearchIndex(2)
    search = DocumentSearch(
        InMemoryDocumentRepository(), InMemoryDocumentFiles(), embedding, "test", memory.index(), 2
    )
    search.memory = memory
    search.items = memory.items[DOCUMENTS]
    return search


def _of_cards(query):
    """Whether a query is the one for the documents' cards (segment CARD)."""
    from application.search.search_index import Eq

    return Eq("segment", module.CARD) in query.filter.parts


def indexed(search, project, id, text, version=1, *, publish=True):
    document = Document(
        project_id=project,
        id=id,
        name=id + ".txt",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=version,
        content_version=version,
        processing_version=version,
        segments=1,
    )
    segment = Segment(index=0, kind="section", title=id, text=text)
    save_segment(search.files, project, id, segment, version)
    analysis = DocumentAnalysis(
        project_id=project,
        document_id=id,
        version=version,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        summary=id,
        content_version=version,
    )
    save_analysis(search.files, analysis)
    marker = search.index(document, analysis, [segment])
    assert marker == INDEXED
    if publish:
        search.documents.put(
            document.model_copy(update={"search_indexed": True, "search_index": marker})
        )
    return document


def test_semantic_matches_need_no_literal_word_overlap_and_return_real_source_offsets():
    search = service()
    source = "Devices may have a license assigned before their first enrollment."
    indexed(search, "project", "devices", source)
    indexed(search, "project", "revenue", "Monthly revenue is recorded on the invoice date.")
    result = search.search("project", "아직 등록하지 않은 기기", limit=2)
    hit = result["matches"][0]
    assert hit["document_id"] == "devices" and hit["analysis_version"] == 1
    evidence = hit["evidence"]
    assert source[evidence["start"] : evidence["end"]] == evidence["quote"]
    assert evidence["origin"] == "native"
    assert not result["incomplete"]
    assert set(result) == {"mode", "matches", "next_cursor", "incomplete", "unavailable_documents"}


def test_records_carry_their_ids_as_filters_their_place_and_their_words():
    search = service()
    indexed(search, "project", "document", "x" * 4000)
    keys = sorted(search.items)
    # Its three chunks, and its card last.
    assert keys == [f"project#document#1#{n}" for n in range(4)]
    card = search.items["project#document#1#3"]
    assert card.fields["segment"] == module.CARD
    # No source hash: a release before cards drops it as a hit it cannot place, never
    # reading a segment of it.
    assert "source_sha256" not in card.fields
    document = search.documents.get("project", "document")
    hit = SearchHit(card.key, 1.0, card.fields)
    assert module._placed("project", {"document": document}, hit) is None
    assert module._carded("project", {"document": document}, hit) == document
    stored = search.items["project#document#1#1"]
    assert {k: v for k, v in stored.fields.items() if k not in {"text", "context"}} == {
        "project_id": "project",
        "document_id": "document",
        "document_version": "document#1",
        "analysis_version": 1,
        "segment": 0,
        "start": 1800,
        "end": 3800,
        "source_sha256": module._hash("x" * 4000),
    }
    # The chunk's words are searched (BM25); a citation is still read from the segment.
    assert stored.fields["text"] == "x" * 2000 and len(stored.vector) == 2


def test_words_find_an_identifier_its_meaning_does_not():
    search = service()
    indexed(search, "project", "codes", "Error code KNX-4017 means the license expired.")
    indexed(search, "project", "other", "General device enrollment guide.")
    # The query's vector is the 'other' kind; only its words point at the code.
    [first, *_] = search.search("project", "KNX-4017", limit=2)["matches"]
    assert first["document_id"] == "codes"


def test_other_projects_and_changed_source_text_are_not_returned():
    search = service()
    indexed(search, "other", "private", "Private policy.")
    indexed(search, "project", "owned", "Published policy.")
    with pytest.raises(LookupError):
        search.search("project", "policy", document_id="private")
    assert all(m["document_id"] == "owned" for m in search.search("project", "policy")["matches"])
    save_segment(
        search.files,
        "project",
        "owned",
        Segment(
            index=0,
            kind="section",
            text="Different content",
        ),
        1,
    )
    result = search.search("project", "policy")
    assert not result["matches"]
    assert result["unavailable_documents"] == ["owned"]


def test_a_vector_of_another_project_under_an_allowed_documents_name_is_never_returned():
    search = service()
    indexed(search, "project", "shared-name", "Published policy.")
    indexed(search, "other", "shared-name", "Private policy.")
    found = search.search("project", "policy")
    assert [m["evidence"]["quote"] for m in found["matches"]] == ["Published policy."]
    # Every query names the project.
    from application.search.search_index import Eq

    assert all(q.filter.parts[0] == Eq("project_id", "project") for _, q in search.memory.queries)
    # Deleting one project's document leaves the other's of the same id.
    search.forget(search.documents.get("project", "shared-name"))
    assert set(search.items) == {"other#shared-name#1#0", "other#shared-name#1#1"}


def test_a_hit_the_index_returns_outside_its_filter_is_dropped(caplog):
    search = service()
    indexed(search, "project", "owned", "Published policy.")
    indexed(search, "other", "private", "Private policy.")
    leaked = [
        SearchHit("other#private#1#0", 1.0, search.items["other#private#1#0"].fields),
        # Allowed document and project, but a version the record does not publish.
        SearchHit(
            "project#owned#2#0",
            1.0,
            {**search.items["project#owned#1#0"].fields, "analysis_version": 2},
        ),
        SearchHit("project#owned#1#0", 0.9, search.items["project#owned#1#0"].fields),
    ]
    search.index_records = SearchIndex(
        search=lambda _, query: SearchResult() if _of_cards(query) else SearchResult(meaning=leaked)
    )
    [hit] = search.search("project", "policy")["matches"]
    assert hit["document_id"] == "owned" and hit["analysis_version"] == 1
    assert caplog.text.count("outside its query's filter") == 2


def test_a_version_indexed_before_it_is_published_is_not_searched_and_its_predecessor_goes_after():
    search = service()
    first = indexed(search, "project", "policy", "Old policy text.")
    # The next analysis indexes version 2 while the record still publishes version 1.
    indexed(search, "project", "policy", "New policy text.", version=2, publish=False)
    assert {"project#policy#1#0", "project#policy#2#0"} <= set(search.items)
    quotes = [m["evidence"]["quote"] for m in search.search("project", "policy")["matches"]]
    assert quotes == ["Old policy text."]
    published = first.model_copy(
        update={
            "analysis_version": 2,
            "content_version": 2,
            "processing_version": 2,
            "search_indexed": True,
            "search_index": INDEXED,
        }
    )
    search.documents.put(published)
    quotes = [m["evidence"]["quote"] for m in search.search("project", "policy")["matches"]]
    assert quotes == ["New policy text."]
    # Its one chunk and its card.
    assert search.retire(published, 2) == 2
    assert set(search.items) == {"project#policy#2#0", "project#policy#2#1"}
    # Again is free: the ledger says the version is retired.
    search.index_records = SearchIndex(search=search.memory.search)
    assert search.retire(published, 2) == 0


def test_retiring_never_touches_a_version_newer_than_the_one_published():
    search = service()
    document = indexed(search, "project", "policy", "Policy one.")
    # Version 3 is being indexed by a newer attempt while version 2 is published.
    indexed(search, "project", "policy", "Policy two.", version=2, publish=False)
    indexed(search, "project", "policy", "Policy three.", version=3, publish=False)
    attempt = document.model_copy(update={"processing_version": 3, "analysis_version": 2})
    assert search.retire(attempt, 2) == 2
    assert {k.rpartition("#")[0] for k in search.items} == {"project#policy#2", "project#policy#3"}


def test_forgetting_a_document_deletes_every_version_a_failed_attempt_included():
    search = service()
    document = indexed(search, "project", "policy", "Policy one.")
    # Attempt 2 put its vectors and failed before publishing; the record kept version 1.
    indexed(search, "project", "policy", "Policy two.", version=2, publish=False)
    indexed(search, "project", "other", "Another document.")
    failed = document.model_copy(update={"processing_version": 2})
    assert search.forget(failed) == 4
    assert set(search.items) == {"project#other#1#0", "project#other#1#1"}


def test_a_ledger_is_written_before_any_vector_so_a_stopped_run_is_deleted_too():
    search = service()
    put = search.memory.put

    def stops(name, records):
        put(name, records[:1])
        raise RuntimeError("worker timed out")

    search.index_records = SearchIndex(
        put=stops,
        delete=search.memory.delete,
        search=search.memory.search,
        visible=search.memory.visible,
    )
    with pytest.raises(RuntimeError):
        indexed(search, "project", "long", "record " * 1000)
    assert search.items
    document = Document(
        project_id="project",
        id="long",
        name="long.txt",
        media_type="text/plain",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        processing_version=1,
    )
    assert search.forget(document) > 0
    assert not search.items


def test_search_continuation_is_bound_to_the_document_versions():
    search = service()
    indexed(search, "project", "a", "record a")
    indexed(search, "project", "b", "record b")
    first = search.search("project", "record", limit=1)
    assert first["incomplete"] and first["next_cursor"]
    second = search.search("project", "record", limit=1, cursor=first["next_cursor"])
    assert {m["document_id"] for m in first["matches"] + second["matches"]} == {"a", "b"}
    document = search.documents.get("project", "a")
    search.documents.put(document.model_copy(update={"analysis_version": 2}))
    with pytest.raises(ValueError, match="sources changed"):
        search.search("project", "record", cursor=first["next_cursor"])


def test_pages_reuse_only_the_exact_query_vector_and_still_read_live_sources():
    search = service()
    indexed(search, "project", "a", "record a")
    indexed(search, "project", "b", "record b")
    calls = []
    original = search.embed

    def embed(text, purpose):
        calls.append((text, purpose))
        return original(text, purpose)

    search.embed = embed
    first = search.search("project", "record", limit=1)
    second = search.search("project", "record", limit=1, cursor=first["next_cursor"])
    assert {hit["document_id"] for hit in first["matches"] + second["matches"]} == {"a", "b"}
    assert calls == [("record", "TEXT_RETRIEVAL")]
    search.documents.delete("project", "b")
    with pytest.raises(ValueError, match="sources changed"):
        search.search("project", "record", cursor=first["next_cursor"])
    # A cached vector grants no visibility and carries no cached result set.
    assert [hit["document_id"] for hit in search.search("project", "record")["matches"]] == ["a"]


def test_query_vector_cache_is_bounded_and_expires_and_separates_models_and_projects(monkeypatch):
    monkeypatch.setattr(module, "QUERY_VECTOR_CACHE_SIZE", 2)
    now = [10.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    search = service()
    calls = []
    original = search.embed

    def embed(text, purpose):
        calls.append((text, purpose))
        return original(text, purpose)

    search.embed = embed
    first = search._query_vector("project", "record")
    first[0] = 99  # A consumer cannot corrupt the cached vector.
    assert search._query_vector("project", "record") == [1.0, 0.0]
    assert len(calls) == 1
    search._query_vector("other-project", "record")
    search.model = "new-model"
    search._query_vector("project", "record")
    assert len(calls) == 3
    assert len(search._query_vectors) == 2
    now[0] += module.QUERY_VECTOR_TTL_S + 1
    search._query_vector("project", "record")
    assert len(calls) == 4
    search.embed = lambda *_: [0.0, 1.0]
    assert search._query_vector("project", "record") == [0.0, 1.0]
    assert len(search._query_vectors) == 1


def test_final_source_validation_batches_current_documents_and_rejects_missing_versions(
    monkeypatch,
):
    search = service()
    indexed(search, "project", "a", "record a")
    indexed(search, "project", "b", "record b")
    calls = []
    original = search.documents.get_many

    def current(project, ids):
        calls.append((project, ids))
        return original(project, ids)

    monkeypatch.setattr(search.documents, "get_many", current)
    assert len(search.search("project", "record")["matches"]) == 2
    assert len(calls) == 1 and set(calls[0][1]) == {"a", "b"}
    monkeypatch.setattr(
        search.documents,
        "get_many",
        lambda project, ids: [d for d in original(project, ids) if d.id != "a"],
    )
    with pytest.raises(ValueError, match="changed during search"):
        search.search("project", "record")


def test_many_documents_are_one_query_both_retrievals_under_one_filter():
    search = service()
    for n in range(60):
        indexed(search, "project", f"doc-{n:03d}", f"policy {n}")
    search.memory.queries.clear()
    result = search.search("project", "policy", limit=20)
    # The passages, then the documents' cards, under the same documents.
    [(name, query), (_, cards)] = search.memory.queries
    assert name == DOCUMENTS and query.text == "policy" and query.vector is not None
    assert len(query.filter.parts[1].values) == 60
    assert _of_cards(cards) and not _of_cards(query) and cards.vector == query.vector
    assert cards.filter.parts[1] == query.filter.parts[1] and not cards.text
    assert len(result["matches"]) == 20


def test_fused_order_puts_a_chunk_both_retrievals_found_first():
    search = service()
    indexed(search, "project", "both", "Monthly revenue recognition policy.")
    indexed(search, "project", "words", "Revenue words only here, revenue revenue.")
    indexed(search, "project", "meaning", "Income recorded per invoice.")
    search.embed = lambda text, _p: (
        [0.0, 1.0]
        if "income" in text.casefold() or "monthly" in text.casefold() or text == "monthly revenue"
        else [1.0, 0.0]
    )
    matches = search.search("project", "monthly revenue", limit=3)["matches"]
    assert matches[0]["document_id"] == "both"


def test_a_version_is_said_searchable_only_once_a_search_finds_it(monkeypatch):
    search = service()
    seen = []

    def late(name, keys, scope):
        seen.append(len(seen))
        return len(seen) >= 3

    monkeypatch.setattr(module, "READY_POLL_S", 0)
    search.index_records = SearchIndex(
        put=search.memory.put,
        delete=search.memory.delete,
        search=search.memory.search,
        visible=late,
    )
    indexed(search, "project", "late", "Indexed late.")
    assert len(seen) == 3
    search.index_records = SearchIndex(
        put=search.memory.put,
        delete=search.memory.delete,
        search=search.memory.search,
        visible=lambda *_: False,
    )
    search.ready_wait_s = 0
    with pytest.raises(TimeoutError, match="not found by a search"):
        indexed(search, "project", "never", "Never found.")


def test_unindexed_documents_do_not_trigger_a_model_call():
    search = service()
    document = indexed(search, "project", "document", "Source.")
    search.documents.put(document.model_copy(update={"search_indexed": False}))
    search.embed = lambda *_: pytest.fail("No index exists, so there is no embedding work")
    result = search.search("project", "source")
    assert result["unavailable_documents"] == ["document"] and not result["matches"]


def test_a_document_indexed_only_in_the_earlier_shards_is_said_unavailable_until_loaded():
    search = service()
    document = indexed(search, "project", "document", "Policy source.")
    # As the release before left it: shards and manifest, no vectors, no index named.
    search.items.clear()
    search.documents.put(document.model_copy(update={"search_indexed": True}))
    search.embed = lambda *_: pytest.fail("Nothing searchable: no embedding")
    result = search.search("project", "policy")
    assert result["unavailable_documents"] == ["document"] and result["incomplete"]
    loaded = search.backfill(search.documents.get("project", "document"))
    assert loaded == 2 and set(search.items) == {"project#document#1#0", "project#document#1#1"}
    search.documents.put(
        document.model_copy(update={"search_indexed": True, "search_index": INDEXED})
    )
    search.embed = lambda *_: [1.0, 0.0]
    [hit] = search.search("project", "policy")["matches"]
    assert hit["evidence"]["quote"] == "Policy source."
    # Once in the index, there is nothing to load.
    assert search.backfill(search.documents.get("project", "document")) is None


def test_backfill_loads_the_stored_vectors_without_embedding_again():
    search = service()
    document = indexed(search, "project", "document", "x" * 5000)
    before = {k: (list(v.vector), dict(v.fields)) for k, v in search.items.items()}
    search.items.clear()
    search.embed = lambda *_: pytest.fail("The shards hold the vectors")
    assert search.backfill(document.model_copy(update={"search_indexed": True})) == 4
    assert {k: (list(v.vector), dict(v.fields)) for k, v in search.items.items()} == before
    # Its ledger was written: the loaded chunks are deleted with the document.
    assert search.forget(document) == 4 and not search.items


def test_backfill_refuses_shards_of_another_model():
    search = service()
    document = indexed(search, "project", "document", "Source.")
    search.model = "another-model"
    with pytest.raises(ValueError, match="another document, version or model"):
        search.backfill(document.model_copy(update={"search_indexed": True, "search_index": ""}))


def test_index_limit_stops_before_embedding_or_writing_a_vector(monkeypatch):
    monkeypatch.setattr(module, "MAX_CHUNKS", 1)
    search = service()
    search.embed = lambda *_: pytest.fail("Oversized input must not reach the model")
    with pytest.raises(ValueError, match="index bound"):
        indexed(search, "project", "long", "record " * 500)
    prefix = "projects/project/documents/long/content/v0001/search"
    assert search.files.stat(f"{prefix}/manifest.json") is None
    assert search.files.stat(f"{prefix}/vectors.json") is None
    assert not search.items


def test_the_shards_keep_each_chunk_with_its_vector():
    search = service()
    document = indexed(search, "project", "document", "x" * 5000)
    prefix = "projects/project/documents/document/content/v0001/search"
    manifest = json.loads(search.files.get_json(f"{prefix}/manifest.json"))
    assert manifest["format"] == "document-search-1" and manifest["chunks"] == 4
    [shard] = [json.loads(search.files.get_json(f"{prefix}/00000.json"))]
    assert len(shard) == 4 and all({"vector", "text", "context"} <= set(e) for e in shard)
    assert shard[-1]["segment"] == module.CARD and search.cards_current(document)


def test_the_index_refuses_what_the_service_refuses():
    from application.search.search_index import Eq, In, SearchQuery

    memory = InMemorySearchIndex(2)
    with pytest.raises(ValueError, match="vector"):
        memory.put(DOCUMENTS, [SearchRecord("k", {"project_id": "p"}, [1.0])])
    with pytest.raises(ValueError, match="1 to 200"):
        memory.search(DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), size=201))
    with pytest.raises(ValueError, match="more values"):
        memory.search(
            DOCUMENTS,
            SearchQuery(filter=In("document_version", tuple(str(n) for n in range(10_001)))),
        )
    with pytest.raises(ValueError, match="named fields"):
        memory.search(DOCUMENTS, SearchQuery(filter=Eq("project_id", "p"), text="x"))


def test_invalid_cursor_shape_is_rejected():
    search = service()
    indexed(search, "project", "document", "Source.")
    with pytest.raises(ValueError, match="cursor is invalid"):
        search.search("project", "source", cursor=base64.urlsafe_b64encode(b"[]").decode())
    old = base64.urlsafe_b64encode(
        json.dumps({"identity": "x", "document": 0, "shard": 1}).encode()
    )
    with pytest.raises(ValueError, match="cursor is invalid"):
        search.search("project", "source", cursor=old.decode())


def test_a_process_without_a_capability_is_refused_it():
    search = service()
    indexed(search, "project", "document", "Source.")
    search.index_records = SearchIndex(search=search.memory.search)
    with pytest.raises(PermissionError, match="does not delete"):
        search.forget(search.documents.get("project", "document"))


def test_erasing_a_project_deletes_its_documents_vectors_before_its_files_and_no_others():
    from application.projects.project_deletion import InMemoryRecords, ProjectEraser
    from application.projects.repository import InMemoryProjectRepository, Project
    from application.projects.source_store import InMemorySourceRepository

    search = service()
    now = datetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(
        Project(id="project", name="p", description="", created_at=now, updated_at=now),
        owner_sub="u",
    )
    indexed(search, "project", "one", "Policy one.")
    indexed(search, "project", "two", "Policy two.")
    indexed(search, "other", "kept", "Policy kept.")
    order = []

    class Files:
        def delete_prefix(self, prefix):
            order.append(("files", set(search.items)))

        def any(self, prefix):
            return False

    eraser = ProjectEraser(
        sources=InMemorySourceRepository(),
        documents=search.documents,
        records=InMemoryRecords(projects),
        files=[(Files(), "projects/")],
        drop_vectors=lambda documents: sum(search.forget(d) for d in documents),
    )
    projects.close("project")
    lines = eraser.erase("project")
    assert "document vectors: 4" in lines
    assert order == [("files", {"other#kept#1#0", "other#kept#1#1"})]


def test_a_page_is_found_by_what_its_analysis_read_and_the_concepts_in_it_cited_by_its_text():
    from core.documents.model import (
        DocumentEntity,
        DocumentStatement,
        Evidence,
        Figure,
        PageAnalysis,
    )

    search = service()
    text = "분기별 실적. 운영 담당은 라이브운영팀이다."
    page = Segment(
        index=0,
        kind="page",
        title="실적",
        text=text,
        analysis=PageAnalysis(
            summary="분기 매출 막대그래프",
            key_information=["4분기 최고"],
            figures=[
                Figure(kind="chart", title="분기 매출", description="막대", facts=["4분기 170억"])
            ],
        ),
    )
    document = Document(
        project_id="project",
        id="review",
        name="review.pptx",
        media_type="application/pdf",
        uploaded_by="author",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
        content_version=1,
        segments=1,
    )
    save_segment(search.files, "project", "review", page, 1)
    at = text.index("라이브운영팀")
    mention = Evidence(segment=0, start=at, end=at + 6, quote="라이브운영팀")
    analysis = DocumentAnalysis(
        project_id="project",
        document_id="review",
        version=1,
        created_at=datetime.now(UTC),
        model="test",
        prompt_version="test",
        summary="분기 실적 보고",
        content_version=1,
        entities=[
            DocumentEntity(
                id="e1",
                name="라이브운영팀",
                aliases=["LiveOps"],
                concept="team",
                mentions=[mention],
            )
        ],
        statements=[
            DocumentStatement(
                id="s1", kind="fact", text="운영 담당은 라이브운영팀이다.", evidence=mention
            )
        ],
    )
    marker = search.index(document, analysis, [page])
    search.documents.put(
        document.model_copy(update={"search_indexed": True, "search_index": marker})
    )
    [record, card] = search.items.values()
    # What the document is about: its name, its summary and the things it names.
    assert card.fields["text"] == f"{document.name}\n분기 실적 보고\n라이브운영팀"
    # What only the chart shows, and the team's other name, are what the page is found by.
    assert "4분기 170억" in record.fields["context"] and "LiveOps" in record.fields["context"]
    assert record.fields["text"] == text
    for query in ("170억", "LiveOps"):
        [hit] = search.search("project", query, limit=5)["matches"]
        # Cited by the page's own words, as any hit; why it was found beside them.
        assert hit["evidence"]["quote"] == text and hit["evidence"]["start"] == 0
        assert query in hit["read_as"]


def test_a_segment_is_cut_into_chunks_with_none_held_whole_in_the_one_before():
    search = service()
    step = module.CHUNK_SIZE - module.OVERLAP
    # Its end within the first chunk's overlap: one chunk, not one more of its tail.
    indexed(search, "project", "short", "가" * (step + module.OVERLAP // 2))
    # Past it: the tail is new words, a chunk of its own.
    indexed(search, "project", "long", "나" * (step + module.OVERLAP + 50))
    chunks = {}
    for record in search.items.values():
        if record.fields["segment"] == module.CARD:
            continue
        chunks.setdefault(record.fields["document_id"], []).append(
            (record.fields["start"], record.fields["end"])
        )
    assert chunks["short"] == [(0, step + module.OVERLAP // 2)]
    assert sorted(chunks["long"]) == [
        (0, module.CHUNK_SIZE),
        (step, step + module.OVERLAP + 50),
    ]


def test_a_document_is_found_by_what_it_is_about_beside_its_passages_words():
    """Three documents' passages say the same; the one whose card (what it is about, by
    meaning) is the question's moves up: the cards are an order joined with the passages'."""
    search = service()
    # Only the card of c (its name first, then its summary) is of the question's meaning.
    search.embed = lambda text, _purpose: (
        [0.0, 1.0] if text.startswith("c.txt\n") or "매출" in text else [1.0, 0.0]
    )
    for name in ("a", "b", "c"):
        indexed(search, "project", name, "See the policy page.")
    order = [m["document_id"] for m in search.search("project", "매출 policy")["matches"]]
    assert order == ["a", "c", "b"]
    # A version indexed before cards were is searched by its passages alone.
    for key in [k for k, r in search.items.items() if r.fields["segment"] == module.CARD]:
        del search.items[key]
    order = [m["document_id"] for m in search.search("project", "매출 policy")["matches"]]
    assert order == ["a", "b", "c"]


def test_a_card_search_that_does_not_answer_leaves_the_passages(caplog):
    search = service()
    indexed(search, "project", "guide", "Policy guide.")
    real = search.index_records.search

    def search_only_passages(name, query):
        if _of_cards(query):
            raise TimeoutError("cold")
        return real(name, query)

    search.index_records = SearchIndex(search=search_only_passages)
    [hit] = search.search("project", "policy")["matches"]
    assert hit["document_id"] == "guide" and "cards_unanswered" in caplog.text


def test_a_document_has_a_card_a_language_its_summary_is_said_in_now():
    """The base language's, then each other language whose form was written for the
    summary as it is now; a form for words changed since is no card."""
    from core.knowledge.forms import basis
    from core.knowledge.model import TextForm

    search = service()
    document = indexed(search, "project", "guide", "See the policy page.")
    analysis = module.load_analysis(search.files, "project", "guide", 1)
    now = basis("", analysis.summary, ())
    said = analysis.model_copy(
        update={
            "summary_i18n": {
                "en": TextForm(description="A guide", origin="generated", basis=now),
                "ja": TextForm(description="古い", origin="generated", basis="before"),
            }
        }
    )
    assert module._cards(document, said) == ["guide.txt\nguide", "guide.txt\nA guide"]
    # Its records hold the base card alone: not current until indexed again with both.
    assert search.cards_current(document)
    save_analysis(search.files, said)
    assert not search.cards_current(document)
    search.reindex(document)
    cards = [r for r in search.items.values() if r.fields["segment"] == module.CARD]
    assert sorted(r.fields["text"] for r in cards) == ["guide.txt\nA guide", "guide.txt\nguide"]
    assert search.cards_current(document)


def marked():
    """The search on an index whose filters are small and searched by `current` (S3 Vectors:
    SearchIndex.marks_current, at most 80 values compared)."""
    search = service()
    memory = InMemorySearchIndex(2, filter_values=80, marks_current=True)
    search.index_records = memory.index()
    search.memory = memory
    search.items = memory.items[DOCUMENTS]
    return search


def test_on_an_index_searched_by_current_a_new_version_is_found_once_promoted_and_published():
    search = marked()
    first = indexed(search, "project", "policy", "Old policy text.")
    assert search.items["project#policy#1#0"].fields["current"] is True
    # Version 2 is indexed while the record still publishes version 1: not current yet.
    pending = first.model_copy(update={"processing_version": 2})
    segment = Segment(index=0, kind="section", title="policy", text="New policy text.")
    save_segment(search.files, "project", "policy", segment, 2)
    analysis = DocumentAnalysis(
        project_id="project", document_id="policy", version=2, created_at=datetime.now(UTC),
        model="test", prompt_version="test", summary="policy", content_version=2,
    )  # fmt: skip
    save_analysis(search.files, analysis)
    search.index(pending, analysis, [segment])
    assert search.items["project#policy#2#0"].fields["current"] is False

    def quotes():
        return [m["evidence"]["quote"] for m in search.search("project", "policy")["matches"]]

    assert quotes() == ["Old policy text."]
    # Promoted just before the publish: both current a moment, the record's version read.
    assert search.promote(pending, 2) == 2
    assert search.items["project#policy#2#0"].fields["current"] is True
    assert quotes() == ["Old policy text."]
    published = pending.model_copy(
        update={"analysis_version": 2, "content_version": 2, "search_indexed": True,
                "search_index": INDEXED},
    )  # fmt: skip
    search.documents.put(published)
    assert quotes() == ["New policy text."]
    assert search.retire(published, 2) == 2
    # The searches named no version list: the project, `current` and the segment.
    for _, query in search.memory.queries:
        assert "document_version" not in repr(query.filter)


def test_on_an_index_searched_by_current_many_documents_are_one_small_filter():
    search = marked()
    for n in range(120):
        indexed(search, "project", f"doc{n:03d}", f"Policy number {n}.")
    found = search.search("project", "policy number", limit=5)["matches"]
    assert len(found) == 5
    # One document and one collection are held by their own field, not a list.
    assert (
        search.search("project", "policy", document_id="doc007")["matches"][0]["document_id"]
        == "doc007"
    )


def test_on_a_listed_index_promote_writes_nothing():
    search = service()
    document = indexed(search, "project", "policy", "Policy text.")
    before = dict(search.items)
    assert search.promote(document, 1) == 0
    assert search.items == before
    assert "current" not in search.items["project#policy#1#0"].fields
