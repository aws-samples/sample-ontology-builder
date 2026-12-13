import json
from datetime import UTC, datetime

import pytest

from application.documents.collection_store import InMemoryCollectionRepository, VisibleDocuments
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    original_key,
    save_segment,
)
from application.documents.field_dictionaries import FieldDictionaries, backfill, forget, publish
from application.documents.source_knowledge import SourceKnowledgeStore
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.access import Role
from application.projects.document_access import DocumentAccess
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions.answer_scope import QuestionReads, batch_reads, within_scope
from application.tests.test_answer_scope import answered
from core.documents.model import Document, GeneratedSpan
from core.documents.prepare import prepare
from core.knowledge.json_columns import with_field_columns
from core.query import intent
from core.query.definitions_read import field_sources, read_with
from core.query.firewall import EVERYTHING, DataScope, visible
from core.source_context.field_descriptions import with_field_descriptions
from core.tests.test_json_field_descriptions import COLUMN, TABLE, known

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PROJECT = "project"
SCOPE = DataScope(tables=frozenset({TABLE}))


@pytest.fixture
def resources():
    docs, files, records = (
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryExpansionRepository(),
    )
    projects = InMemoryProjectRepository()
    projects.create(Project(PROJECT, "Fields", "", NOW, NOW), "owner")
    projects.add_member(PROJECT, "viewer", Role.VIEWER)
    projects.set_scope(PROJECT, "viewer", SCOPE)
    access = DocumentAccess(projects, records)
    reader = FieldDictionaries(
        records, VisibleDocuments(docs, InMemoryCollectionRepository()), access
    )
    return docs, files, records, access, reader


def add(resources, word="Session event", *, id="guide", version=1, skip=False, generated=False):
    docs, files, records, _, _ = resources
    raw = (
        word
        if "\n" in word
        else f"registry.{COLUMN}: " + json.dumps({"fields_meaning": {"level": word}})
    )
    doc = Document(
        project_id=PROJECT,
        id=id,
        name=id + ".txt",
        media_type="text/plain",
        uploaded_by="owner",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=version,
    )
    files.write(original_key(doc), raw.encode(), doc.media_type)
    doc.file_version = files.stat(original_key(doc)).version
    docs.put(doc)
    segments = prepare(doc.name, doc.media_type, raw.encode()).segments
    doc.segments = len(segments)
    doc.content_version = version
    docs.put(doc)
    if generated:
        segments[0].generated = [GeneratedSpan(start=0, end=len(raw))]
    for segment in segments:
        save_segment(files, PROJECT, id, segment, version)
    if not skip:
        publish(records, files, doc, version, segments)
    return doc, raw


def read(resources, *, user="owner", scope=EVERYTHING, shot=None, revisions=(), edits=()):
    if shot is None:
        shot = known()
        shot.tables[0].columns[1].source_description = ""
    view = visible(shot, scope)
    ordinary = resources[4](shot, view, user, scope)
    view = with_field_descriptions(view, revisions, edits, ordinary=ordinary)
    return view, {
        c["name"]: c
        for t in intent.catalog(with_field_columns(view))["tables"]
        if t["id"] == TABLE
        for c in t["columns"]
    }.get(COLUMN + ".level", {})


def test_ordinary_document_needs_no_tables_at_publish_and_respects_the_question_source_scope(
    resources,
):
    doc, words = add(resources)
    view, shown = read(resources)
    assert shown["description"] == "Session event"
    citation = f"document:guide#analysis-1/segment-0@0-{len(words)}"
    assert shown["source_document"] == citation
    assert citation in read_with(view, [], "average?", 'SELECT COUNT(*) FROM "db"."registry"')
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    access = resources[3]
    access.set_grant(PROJECT, "owner", "document:guide", ["viewer"], "Source reader", None)
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    hidden = DataScope(denied_columns=frozenset({TABLE + "." + COLUMN}))
    assert read(resources, user="viewer", scope=hidden)[1] == {}
    access.set_grant(PROJECT, "owner", "document:guide", [], "Retired", 1)
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    records = resources[2]
    records.transact(
        PROJECT, {"SOURCE_BLOCK#guide": None}, {"SOURCE_BLOCK#guide": {"reason": "rejected"}}
    )
    assert "description" not in read(resources)[1]
    forget(records, doc)


def test_changed_publications_absent_editions_and_conflicting_docs_do_not_silently_win(resources):
    add(resources)
    # An unrelated draft has not published declarations. It cannot suppress an
    # existing field on a different active document.
    add(resources, "At dispatch", id="second", skip=True)
    assert read(resources)[1]["description"] == "Session event"
    two, _ = add(resources, "At dispatch", id="second")
    assert "description" not in read(resources)[1]
    resources[0].delete(PROJECT, two.id)
    assert read(resources)[1]["description"] == "Session event"
    add(resources, "At delivery", version=2, skip=True)
    assert "description" not in read(resources)[1]
    add(resources, "At delivery", version=2)
    assert read(resources)[1]["description"] == "At delivery"
    # An unrelated, higher-priority source is never reinterpreted from this heading.
    assert read(resources, shot=known())[1]["description"] == "Physical catalog"


def test_a_stored_answer_loses_its_numbers_and_source_words_when_edition_or_scope_changes(
    resources,
):
    add(resources)
    view, _ = read(resources)
    sources = field_sources(view)
    question = answered('SELECT COUNT(*) FROM "db"."registry"', document_definitions=sources)
    reads = QuestionReads(lambda name: name, lambda: field_sources(read(resources)[0]))
    assert within_scope(question, EVERYTHING, reads).answer is not None
    assert within_scope(question, SCOPE, reads).withheld == "source.access"
    add(resources, "Replaced", version=2)
    withheld = within_scope(question, EVERYTHING, reads)
    assert withheld.withheld == "source.access" and withheld.answer is None
    assert not withheld.parts and not withheld.error


def test_generated_code_or_fragment_is_not_an_original_field_declaration(resources):
    _, line = add(resources, generated=True)
    assert "description" not in read(resources)[1]
    add(resources, "~~~\n" + line + "\n~~~", version=2)
    assert "description" not in read(resources)[1]


def test_a_hidden_table_with_the_same_physical_name_blocks_a_scoped_dictionary_match(resources):
    add(resources)
    shot = known()
    t = shot.tables[0]
    t.columns[1].source_description = ""
    shot.tables.append(t.model_copy(update={"id": "private.registry", "source_id": "elsewhere"}))
    access = resources[3]
    access.set_grant(PROJECT, "owner", "document:guide", ["viewer"], "Granted", None)
    assert "description" not in read(resources, user="viewer", scope=SCOPE, shot=shot)[1]
    assert "description" not in read(resources, shot=shot)[1]


def test_large_dictionaries_and_many_unrelated_documents_do_not_hide_the_requested_parent(
    resources,
):
    lines = [
        f"elsewhere.c{i}: " + json.dumps({"fields_meaning": {"a": "ordinary field " * 25}})
        for i in range(100)
    ]
    lines.append(f"registry.{COLUMN}: " + json.dumps({"fields_meaning": {"level": "Session"}}))
    add(resources, "\n\n".join(lines))
    for i in range(25):
        add(resources, "notes.other: no structured definitions\n", id=f"unrelated-{i}")
    assert read(resources)[1]["description"] == "Session"


def test_a_publication_with_itself_as_the_only_conflicting_source_does_not_bind(resources):
    _, words = add(resources)
    add(resources, words + "\n" + words.replace("Session event", "After dispatch"), version=2)
    assert "description" not in read(resources)[1]


def test_preexisting_editions_are_indexed_once_and_resume_after_the_last_complete_document(
    resources,
):
    docs, files, records, _, reader = resources
    a, _ = add(resources, id="a", skip=True)
    b, _ = add(resources, id="b", skip=True)
    store = SourceKnowledgeStore(
        records, files, docs, reader.documents.collections, InMemoryKnowledgeRepository()
    )
    seconds = iter([100, 1])
    first = backfill(store, PROJECT, lambda: next(seconds))
    assert first == {"indexed": 1, "skipped": 0, "more": True, "after": a.id}
    second = backfill(store, PROJECT, after=first["after"])
    assert second == {"indexed": 1, "skipped": 0, "more": False, "after": b.id}
    assert read(resources)[1]["description"] == "Session event"
    assert backfill(store, PROJECT) == {"indexed": 0, "skipped": 2, "more": False, "after": b.id}


def test_empty_and_small_indexes_read_one_page_for_many_observed_parents(resources, monkeypatch):
    from application.documents.field_dictionaries import PREFIX

    records = resources[2]
    shot = known()
    parent = shot.tables[0].columns[1]
    parent.source_description = ""
    shot.tables[0].columns.extend(
        parent.model_copy(update={"name": f"json{i}"}) for i in range(120)
    )
    queried = []
    page = records.page

    def counted(project, prefix, limit=50, after=""):
        queried.append(prefix)
        return page(project, prefix, limit, after)

    monkeypatch.setattr(records, "page", counted)
    assert "description" not in read(resources, shot=shot)[1]
    assert queried == [PREFIX]
    add(resources)
    queried.clear()
    assert read(resources, shot=shot)[1]["description"] == "Session event"
    assert queried == [PREFIX]


def test_a_disagreement_on_the_second_page_of_a_parent_prefix_prevents_selection(resources):
    for i in range(100):
        add(resources, id=f"guide-{i:03d}")
    add(resources, "Competing definition", id="guide-100")
    assert "description" not in read(resources)[1]


def test_each_batch_reads_once_and_a_new_batch_can_see_a_changed_edition():
    calls = []

    def source():
        calls.append(1)
        return {"edition": str(len(calls))}

    names = QuestionReads(lambda name: name, source)
    first = batch_reads(names)
    assert first.field_sources() == first.field_sources() == {"edition": "1"}
    assert batch_reads(names).field_sources() == {"edition": "2"}
