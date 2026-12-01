"""The documents' words in the project's other languages, filled where they are missing: a
person's retry from the documents screen, as the knowledge's is from its own
(application.knowledge.translation), or after a language is added to the project.

A document's analysis prepares its words in the project's languages when it is published
(core.documents.texts); a language added since, or a batch the model did not answer, leaves
it `preparing` in that language, said on its record (Document.texts) so the project's counts
read no analysis. A job runs in the worker (`translate_documents`): each document not ready
in every language has its missing words written (DocumentPipeline.prepare_texts, which also
indexes its search cards again when its summary's forms changed), until the invocation has
less than CALL_RESERVE_S left; then the next round, an invocation of its own, goes on
(ROUNDS at most). What the last round did is kept for the screen (DocumentTranslationRecord).
"""

import logging
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from application.artifacts import ArtifactStore
from core.documents.model import Document

log = logging.getLogger(__name__)

# What an invocation keeps for a document it starts: its words are a few model calls.
CALL_RESERVE_S = 180
# Rounds a job runs in at most; past this the rest waits for the next retry.
ROUNDS = 20

# Starts a job for a project (its first round), without waiting for it.
DocumentTranslationStarter = Callable[[str], None]


def record_key(project_id: str) -> str:
    return f"projects/{project_id}/documents/translation.json"


class DocumentTranslationRecord(BaseModel):
    """What the project's last document translation round did: how many documents it
    prepared, how many it could not, and what is still missing per language after it."""

    at: datetime
    round: int
    prepared: int
    failed: int
    missing: dict[str, int]
    error: str = ""
    more: bool = False
    # The last document the round looked at (a retry of every document goes on after it).
    last: str = Field(default="", exclude_if=lambda value: not value)


def others(languages: Sequence[str]) -> list[str]:
    """The project's languages but its base (the first)."""
    return [lang for lang in dict.fromkeys(languages[1:]) if lang != languages[0]]


def unready(document: Document, languages: Sequence[str]) -> list[str]:
    """The languages but the base an analyzed document is not said ready in: `preparing`,
    or not said at all (published before its record said it)."""
    if document.status != "analyzed" or not document.analysis_version:
        return []
    return [lang for lang in others(languages) if document.texts.get(lang) != "ready"]


def counts(documents: Iterable[Document], languages: Sequence[str]) -> dict[str, dict[str, int]]:
    """Per language but the base: how many analyzed documents are ready in it (`done`) and
    how many are not (`missing`)."""
    wanted = others(languages) if languages else []
    found = {lang: {"done": 0, "missing": 0} for lang in wanted}
    for document in documents:
        if document.status != "analyzed" or not document.analysis_version:
            continue
        short = set(unready(document, languages))
        for lang in wanted:
            found[lang]["missing" if lang in short else "done"] += 1
    return found


def last_record(artifacts: ArtifactStore, project_id: str) -> DocumentTranslationRecord | None:
    try:
        return DocumentTranslationRecord.model_validate_json(
            artifacts.get_json(record_key(project_id))
        )
    except Exception:  # none yet (or unreadable): no round said anything
        return None


@dataclass
class DocumentTranslation:
    # The project's documents as a person sees them (collection_store.VisibleDocuments).
    documents: Any
    artifacts: ArtifactStore
    languages: Callable[[str], Sequence[str]]
    # Writes a document's missing words (DocumentPipeline.prepare_texts).
    prepare: Callable[[str, str], dict[str, Any]]

    def run(
        self,
        project_id: str,
        round_: int = 0,
        remaining_s: Callable[[], float] = lambda: math.inf,
        *,
        every: bool = False,
        after: str = "",
    ) -> DocumentTranslationRecord:
        """One round: the documents not ready in a language; `every` (a person's retry),
        each analyzed one after `after` by id, in order (a document whose record says ready
        may miss words a release added since: its preparation writes only those, and none
        when none is missing). Where the round stopped is `last`, the next one's `after`."""
        languages = self.languages(project_id)
        listed = self.documents.list(project_id)
        if every:
            todo = sorted(
                (
                    d
                    for d in listed
                    if d.status == "analyzed" and d.analysis_version and d.id > after
                ),
                key=lambda d: d.id,
            )
        else:
            todo = [d for d in listed if unready(d, languages)]
        last = after
        prepared = failed = 0
        errors: list[str] = []
        more = False
        for document in todo:
            if remaining_s() < CALL_RESERVE_S:
                more = True
                break
            try:
                said = self.prepare(project_id, document.id)
            except Exception as error:
                log.warning(
                    "translate_documents.failed document=%s error=%s",
                    document.id,
                    type(error).__name__,
                )
                failed += 1
                errors.append(type(error).__name__)
                continue
            last = document.id
            if said.get("failed"):
                failed += 1
            elif said.get("written") or not every:
                prepared += 1
        left = counts(self.documents.list(project_id), languages)
        record = DocumentTranslationRecord(
            at=datetime.now(UTC),
            round=round_,
            prepared=prepared,
            failed=failed,
            missing={lang: c["missing"] for lang, c in left.items()},
            error="; ".join(dict.fromkeys(errors))[:500],
            more=more,
            last=last,
        )
        self.artifacts.put_json(record_key(project_id), record.model_dump_json())
        return record


class InlineDocumentTranslationStarter:
    """Every round of a job in this process: local runs and tests."""

    def __init__(self, translation: DocumentTranslation) -> None:
        self._translation = translation

    def __call__(self, project_id: str, *, every: bool = False) -> None:
        after = ""
        for round_ in range(ROUNDS):
            record = self._translation.run(project_id, round_, every=every, after=after)
            if not record.more:
                return
            after = record.last
