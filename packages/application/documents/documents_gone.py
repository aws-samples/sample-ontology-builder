"""What is read again once a document is there no more: one deleted, or whose reading an owner
rejected, or a page that its collection's import replaced or left out, or that an import given up
had brought.

A definition is computed by the rules of other documents too (application/documents/
calculation_readings). Once one of those is gone nobody says its rule any more: a question is
given the definition's words from then on (application/knowledge/document_definitions.pending),
and its document's calculations are read again without that one, by the reading that follows a
publish (document_pipeline.bearings_round), each document's in an invocation of its own. What
its other definitions were read as is kept with its files, so that no model is asked of them.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from application.documents.collection_store import VisibleDocuments
from application.knowledge.document_definitions import read_with_one_gone, usable_documents
from application.knowledge.expansion_store import ExpansionRepository

log = logging.getLogger(__name__)


@dataclass
class DocumentsGone:
    # The registry's records, and the documents as the project's people see them.
    records: ExpansionRepository
    documents: VisibleDocuments
    # Starts the reading of a document's calculations (the worker's `document_bearings`).
    start: Callable[[str, str], None]

    def __call__(self, project_id: str) -> None:
        """Called once they are gone, which nothing here undoes: a reading that is not started is
        said, and is its document's next registration's."""
        try:
            usable = usable_documents(self.documents, self.records)
            left = read_with_one_gone(self.records, project_id, usable)
            for document_id in left:
                self.start(project_id, document_id)
        except Exception:
            log.exception("document.calculations_of_one_gone_unread project=%s", project_id)
            return
        if left:
            log.info("document.calculations_of_one_gone project=%s of=%d", project_id, len(left))
