"""Documents analysed before any table's knowledge was published, registered again once it
is (application/documents/documents_before_tables.py): their definitions, kept unread,
compared with the metrics and read onto the catalog as they are had the tables come first,
a conflict made a card; a round out of time goes on after the last document it looked at;
one whose registration failed stays unread. The documents, the knowledge and the model's
readings are test_document_definitions' synthetic ones."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_document_definitions import (
    ACTIVE,
    BANDS_DOC,
    BANDS_READ,
    COMPARER,
    CONTEXT,
    POLICY_DOC,
    POLICY_READ,
    PROJECT,
    classes,
    knowledge_snapshot,
)

from application.artifacts import InMemoryArtifactStore
from application.documents.documents_before_tables import CALL_RESERVE_S, DocumentsBeforeTables
from application.knowledge.document_definitions import compared_in, pending, unread_documents
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.bedrock import LONG_CALL_READ_S

DOCUMENTS = {d.id: (d, read) for d, read in ((POLICY_DOC, POLICY_READ), (BANDS_DOC, BANDS_READ))}


def project(*, tables_first: bool):
    """The two documents registered, the tables' knowledge published before them or after;
    and how a document is registered again on the active knowledge (with the model's
    readings: register_again)."""
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
    intake = ExpansionIntake(
        registry, identifiers=InMemoryIdentifierRepository(), knowledge=versions
    )

    def publish():
        publish_version(
            artifacts,
            versions,
            knowledge_snapshot(),
            origin="tables",
            applied="automatic",
            replaces=None,
        )

    if tables_first:
        publish()
    for document, read in DOCUMENTS.values():
        intake.document(document, read, comparer=COMPARER)
    if not tables_first:
        publish()

    def register_again(project_id, document_id, _remaining_s):
        # As DocumentPipeline.register_again does: a registration run of its own.
        document, read = DOCUMENTS[document_id]
        intake.document(document, read, comparer=COMPARER, again=True)
        return True

    return registry, register_again


def as_read(registry) -> tuple[list, dict, list]:
    """What questions read of the documents' definitions, how each case is classed, and
    the words the decision cards are of."""
    held = sorted(
        (
            d.document_id,
            d.word,
            d.meaning,
            json.dumps(d.structure, sort_keys=True),
            d.metrics,
            d.pending,
            d.read_as_words,
            d.named,
        )
        for d in pending(registry.records, PROJECT)
    )
    cards = sorted(
        row.data["definition"]["word"]
        for row in registry.records.page(PROJECT, CONTEXT)[0]
        if "definition" in row.data
    )
    return held, classes(registry), cards


def compared(registry, document) -> dict[str, tuple[list, list, list]]:
    """Each definition of the document as its screen shows it compared with the metrics."""
    return {
        item["definition"].word: (
            item["definition"].metrics,
            item["definition"].equivalent,
            item["definition"].pending,
        )
        for item in compared_in(registry, document)
    }


def test_documents_analysed_first_are_read_as_had_the_tables_come_first():
    registry, register_again = project(tables_first=False)
    # Before: kept unread, every case source knowledge, no card.
    assert unread_documents(registry.records, PROJECT) == ["doc-bands", "doc-policy"]
    assert set(classes(registry).values()) == {"source"}
    done = DocumentsBeforeTables(registry.records, register_again).run(PROJECT)
    assert (done.registered, done.failed, done.more) == (2, 0, False)
    assert unread_documents(registry.records, PROJECT) == []
    tables_first, _ = project(tables_first=True)
    assert as_read(registry) == as_read(tables_first)
    assert as_read(registry)[2] == ["Active vendor"]  # the policy's, against the metric's
    # The documents' screens show them as compared on it (compared_in): as read again,
    # not as first kept with nothing to compare them with.
    for document in (POLICY_DOC, BANDS_DOC):
        assert compared(registry, document) == compared(tables_first, document)
    assert compared(registry, POLICY_DOC)["Active vendor"] == ([ACTIVE.id], [], [])
    # Read once: the next publish's job has nothing to read again.
    again = DocumentsBeforeTables(registry.records, register_again).run(PROJECT)
    assert (again.registered, again.failed) == (0, 0)


def test_a_round_out_of_time_goes_on_after_the_last_document_it_looked_at():
    registry, register_again = project(tables_first=False)
    left = iter([CALL_RESERVE_S + 1, CALL_RESERVE_S - 1])
    job = DocumentsBeforeTables(registry.records, register_again)
    first = job.run(PROJECT, lambda: next(left))
    assert (first.registered, first.more, first.last) == (1, True, "doc-bands")
    assert unread_documents(registry.records, PROJECT) == ["doc-policy"]
    second = job.run(PROJECT, after=first.last)
    assert (second.registered, second.more, second.last) == (1, False, "doc-policy")
    assert unread_documents(registry.records, PROJECT) == []


def test_a_document_is_begun_with_the_time_one_call_may_take_and_told_what_is_left():
    registry, _ = project(tables_first=False)
    told = []

    def register_again(_project, document_id, remaining_s):
        told.append((document_id, remaining_s()))
        return True

    job = DocumentsBeforeTables(registry.records, register_again)
    # A call waits LONG_CALL_READ_S for its answer: with less left the invocation's end would
    # cut the document off, and no round go on after it.
    assert job.run(PROJECT, lambda: float(LONG_CALL_READ_S)).last == ""
    assert told == []
    assert job.run(PROJECT, lambda: 500.0).registered == 2
    assert told == [("doc-bands", 500.0), ("doc-policy", 500.0)]


def test_a_document_whose_registration_failed_stays_unread():
    registry, register_again = project(tables_first=False)

    def failing_for_bands(project_id, document_id, remaining_s):
        return document_id != "doc-bands" and register_again(project_id, document_id, remaining_s)

    done = DocumentsBeforeTables(registry.records, failing_for_bands).run(PROJECT)
    assert (done.registered, done.failed, done.more) == (1, 1, False)
    assert unread_documents(registry.records, PROJECT) == ["doc-bands"]


def test_documents_registered_over_the_knowledge_hold_nothing_unread():
    registry, _ = project(tables_first=True)
    assert unread_documents(registry.records, PROJECT) == []
