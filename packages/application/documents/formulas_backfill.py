"""The formulas a document's published analysis made before 2026-12-08 did not keep, read
from its segments by code and carried onto its registered definitions, once (knoria_ops
formulas-backfill): each analyzed document's statements of a definition or a metric given
the formula their own segment writes (core.documents.extract.with_written_formulas), and
its cards and pending notes the formula of theirs (document_definitions.with_formulas).
No model is asked anything, the analysis is not written again (an analysis is as it was
published), no candidate is made. Counted first, without --apply: nothing is written."""

from collections.abc import Callable, Iterable
from typing import Any

from application.documents.document_store import (
    DocumentRepository,
    JsonFiles,
    load_analysis,
    load_segment,
)
from application.knowledge.document_definitions import with_formulas
from application.knowledge.expansion_store import ExpansionRepository
from core.documents.extract import with_written_formulas
from core.documents.model import Document, Segment
from core.knowledge.model import KnowledgeSnapshot
from core.outside_errors import answered


def backfill(
    projects: Iterable[str],
    documents: DocumentRepository,
    files: JsonFiles,
    records: ExpansionRepository,
    knowledge: Callable[[str], KnowledgeSnapshot | None],
    *,
    apply: bool,
    say: Callable[[str], None] = print,
) -> dict[str, dict[str, Any]]:
    """Per project: its analyzed documents, the statements of a word a formula is found
    for, the definition rows that would take one (`due`), and with `apply` those written
    (`knowledge`: the project's active knowledge, what a formula's columns are named on).
    A document unread is counted and left: run again, it is read again; a row written
    already is not written twice."""
    found: dict[str, dict[str, Any]] = {}
    for project in projects:
        counts = {
            "documents": 0, "statements": 0, "formulas": 0, "due": 0, "written": 0, "failed": 0
        }  # fmt: skip
        current = knowledge(project) if apply else None
        for document in documents.list(project):
            if document.status != "analyzed" or document.analysis_version is None:
                continue
            counts["documents"] += 1
            try:
                analysis = load_analysis(files, project, document.id, document.analysis_version)

                def segment(index: int, document: Document = document) -> Segment | None:
                    try:
                        return load_segment(
                            files, document.project_id, document.id, index, document.content_version
                        )
                    except Exception as error:
                        if isinstance(error, KeyError | FileNotFoundError) or answered(error):
                            return None
                        raise

                statements = with_written_formulas(analysis.statements, segment)
            except Exception as error:
                counts["failed"] += 1
                say(f"{project} {document.id}: unread ({type(error).__name__})")
                continue
            words = [s for s in analysis.statements if s.kind in {"definition", "metric"}]
            counts["statements"] += len(words)
            counts["formulas"] += sum(1 for s in statements if s.formula)
            if apply:
                counts["written"] += with_formulas(records, document, statements, current)
            else:
                counts["due"] += with_formulas(records, document, statements, None, apply=False)
        found[project] = counts
        say(f"{project} {counts}")
    return found
