"""What a published document's rules bear on (core.documents.bearings), read once by the
document's model as it is published, and kept beside its analysis.

A question reads it with the document's statements (adapters.execution.evidence.KeptSheets), and
a definition's calculation is read with the rules that bear on it. Nothing waits for it: a
document whose rules were not read is given to a question as one analysed before this was, and
the next registration of its definitions reads those left (`read_bearings`).
"""

import json
import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from application.documents.document_store import JsonFiles, document_prefix, outline_key
from application.projects.source_context_objects import missing
from core.documents.bearings import PROMPT_VERSION, DocumentBearings, parts_of, read
from core.documents.model import DocumentAnalysis, Outline

log = logging.getLogger(__name__)

# The parts of one document read at once, each its own model call.
READ_AT_ONCE = 4


def bearings_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.bearings.json"


def load_bearings(
    files: JsonFiles, project_id: str, document_id: str, version: int
) -> DocumentBearings | None:
    """What was kept for a document version; None when nothing was (yet), or what was is not
    read by this release: the document is then given to a question as one never read so."""
    try:
        kept = files.get_json(bearings_key(project_id, document_id, version))
    except Exception as error:
        if missing(error):
            return None
        raise
    try:
        return DocumentBearings.model_validate_json(kept)
    except ValueError:
        log.warning("document.bearings_unreadable document=%s v%d", document_id, version)
        return None


def sections_of(files: JsonFiles, analysis: DocumentAnalysis) -> Mapping[int, str]:
    """The heading each segment of the content it was read on stands under."""
    key = outline_key(analysis.project_id, analysis.document_id, analysis.content_version)
    try:
        outline = Outline.model_validate_json(files.get_json(key))
    except Exception as error:
        if missing(error):
            return {}
        raise
    return {item.index: item.title for item in outline.items}


def read_bearings(
    files: JsonFiles, analysis: DocumentAnalysis, client: Callable[[], Any], model: str
) -> DocumentBearings | None:
    """What the rules of `analysis` bear on, read and kept: as it is kept already where every
    rule was read, None for a document defining nothing or stating no rule. A read where no
    call answered is not kept. `client`: the model client, opened where there is something
    to ask."""
    at = (analysis.project_id, analysis.document_id, analysis.version)
    asked = parts_of(analysis.statements)
    if not asked:
        return None
    before = load_bearings(files, *at)
    if before is not None and not before.unread and before.prompt_version == PROMPT_VERSION:
        return before
    failed: list[Exception] = []
    with ThreadPoolExecutor(min(READ_AT_ONCE, len(asked))) as pool:
        bearings, unread = read(
            analysis.statements,
            sections_of(files, analysis),
            client().converse,
            model,
            at_once=pool.map,
            failed=failed.append,
        )
    log.info(
        "document.bearings %s",
        json.dumps(
            {
                "document": analysis.document_id,
                "read": len(bearings),
                "of_none": sum(not b.on and not b.every for b in bearings),
                "of_every": sum(b.every for b in bearings),
                "unread": len(unread),
                "failed": sorted({type(e).__name__ for e in failed}),
            }
        ),
    )
    if not bearings:
        return before
    found = DocumentBearings(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        model=model,
        created_at=datetime.now(UTC),
        bearings=bearings,
        unread=unread,
    )
    files.put_json(bearings_key(*at), found.model_dump_json())
    return found
