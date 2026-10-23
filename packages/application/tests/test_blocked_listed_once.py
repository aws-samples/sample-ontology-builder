"""Whether a listed document's derived claims are withheld, from one listing of the
project's block records (SourceKnowledgeStore.blocking), as each document's own reads
say (blocked): list_documents' answer view read two records a document (2026-10-23 eval S
review: 5-14 s a call)."""

from datetime import UTC, datetime

from application.documents.source_knowledge import SourceKnowledgeStore, unit
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.documents.model import Document

NOW = datetime(2026, 10, 23, tzinfo=UTC)


def document(id: str) -> Document:
    return Document(
        id=id,
        project_id="p",
        name=f"{id}.md",
        media_type="text/markdown",
        uploaded_by="a",
        uploaded_at=NOW,
        status="analyzed",
    )


class Counted(InMemoryExpansionRepository):
    gets = 0

    def get(self, project, key):
        self.gets += 1
        return super().get(project, key)


def test_one_listing_says_what_each_documents_own_reads_say():
    records = Counted()
    documents = [document(f"d{i}") for i in range(6)]
    records.transact("p", {"SOURCE_BLOCK#d1": None}, {"SOURCE_BLOCK#d1": {"by": "x"}})
    unit_key = "SOURCE_UNIT_BLOCK#" + unit(documents[4])
    records.transact("p", {unit_key: None}, {unit_key: {"by": "x"}})
    records.transact("q", {"SOURCE_BLOCK#d2": None}, {"SOURCE_BLOCK#d2": {"by": "x"}})
    store = SourceKnowledgeStore(records, None, None, None, None)

    each = [bool(store.blocked(d)) for d in documents]
    records.gets = 0
    listed = store.blocking("p")
    once = [bool(listed.blocked(d)) for d in documents]

    assert once == each == [False, True, False, False, True, False]
    assert records.gets == 0
