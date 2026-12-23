"""The documents analysed before any table's knowledge was published, read on it once it
is, as they would have been read had the tables come first.

With no knowledge to read them on, a document's definitions are kept unread (application/
knowledge/document_definitions.register): no metric to compare them with, no catalog to
read them onto. A question meanwhile reads them on the knowledge it is asked of as the
documents' words, with the columns a formula names (core/knowledge/document_definitions.
read_unread). Once a table analysis publishes a version that changes the active knowledge
(application/analysis: its step after the publish, `documents`), a job in the worker
(`documents_before_tables`) registers each document holding a definition kept unread again
on it (DocumentPipeline.register_again): compared with the metrics and read onto the
catalog by the document's model, one differing from a metric made a decision card, as at a
document's publish over knowledge. Until the invocation has less than CALL_RESERVE_S left;
then the next round, an invocation of its own, goes on after the last document it looked
at (ROUNDS at most). One whose registration failed stays unread: registered again after
the next publish that changes the knowledge. One the time ran out on as it was read begins
the next round, with an invocation's whole time before it; where it had that, it is passed
over as one that failed.
"""

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field

from application.knowledge.document_definitions import OutOfTime, unread_documents
from application.knowledge.expansion_store import ExpansionRepository
from core.bedrock import LONG_CALL_READ_S

log = logging.getLogger(__name__)

# What an invocation keeps for a document it starts: each of its definitions is a model
# call (document_definitions.COMPARED_AT_ONCE at a time), a measure where one reads as a
# metric's figure. As long as one call may take (core.bedrock) and half a minute: cut off by
# the invocation's end, the document stays unread and no round goes on after it.
CALL_RESERVE_S = LONG_CALL_READ_S + 30
# Rounds a job runs in at most; past this the rest waits for the next publish.
ROUNDS = 20


class DocumentsRound(BaseModel):
    """What a round did: the documents it registered again, those whose registration
    failed, whether some are left for the next round, and the last one it looked at (the
    next round goes on after it)."""

    registered: int
    failed: int
    more: bool = False
    last: str = Field(default="", exclude_if=lambda value: not value)


@dataclass
class DocumentsBeforeTables:
    # The registry's records: the documents' definitions as kept (document_definitions).
    records: ExpansionRepository
    # Registers a document's definitions again on the active knowledge, within the seconds
    # left of the invocation, saying whether it did (DocumentPipeline.register_again).
    register_again: Callable[[str, str, Callable[[], float]], bool]

    def run(
        self,
        project_id: str,
        remaining_s: Callable[[], float] = lambda: math.inf,
        *,
        after: str = "",
    ) -> DocumentsRound:
        """One round: each document holding a definition kept unread, in order by id after
        `after`, while the invocation has CALL_RESERVE_S left."""
        registered = failed = 0
        last = after
        for document_id in unread_documents(self.records, project_id):
            if document_id <= after:
                continue
            if remaining_s() < CALL_RESERVE_S:
                return DocumentsRound(registered=registered, failed=failed, more=True, last=last)
            try:
                done = self.register_again(project_id, document_id, remaining_s)
            except OutOfTime:
                if registered or failed:
                    # The next round begins with it, an invocation's whole time before it.
                    return DocumentsRound(
                        registered=registered, failed=failed, more=True, last=last
                    )
                # It had that: passed over, or every round would begin with it.
                log.warning("documents_before_tables out_of_time document=%s", document_id)
                done = False
            if done:
                registered += 1
            else:
                failed += 1
            last = document_id
        if registered or failed:
            log.info(
                "documents_before_tables project=%s registered=%d failed=%d",
                project_id,
                registered,
                failed,
            )
        return DocumentsRound(registered=registered, failed=failed, last=last)
