"""What a published document's rules bear on (core.documents.bearings), read by the
document's model once it is published, twice at once, and kept beside its analysis.

A question reads it with the document's statements (adapters.execution.evidence.KeptSheets),
and a definition's calculation is read with the rules that bear on it (application/documents/
calculation_readings): read after it, and carried onto the definitions already registered
(document_pipeline). Nothing else waits for it: a document whose rules were not read is given
to a question as one analysed before this was. It is read after the document's definitions are
registered and its links started, a call begun only with the time one may take left of the
invocation (CALL_RESERVE_S). What was read stays: the next registration asks only of what is
left, a call that did not answer or was not begun, and adds to it (`read_bearings`); of
statements that are others now, everything.
"""

import json
import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, NamedTuple

from application.documents.document_store import JsonFiles, document_prefix, outline_key
from application.documents.in_time import in_time
from application.projects.source_context_objects import missing
from core.bedrock import LONG_CALL_READ_S
from core.documents.bearings import (
    PROMPT_VERSION,
    READINGS,
    DocumentBearings,
    Part,
    parts_of,
    read,
)
from core.documents.model import DocumentAnalysis, DocumentStatement, Outline
from core.knowledge.proposal_identity import fingerprint

log = logging.getLogger(__name__)

# The parts of one document read at once, each its own model call in each of its READINGS: two
# take no longer than one.
READ_AT_ONCE = 4
# What an invocation keeps for a call it begins: a call's read timeout (core.bedrock,
# adapters/models/document_pipeline.py) and half a minute.
CALL_RESERVE_S = LONG_CALL_READ_S + 30
# What it keeps to write what was read: a call throttled past it is let go.
WRITE_RESERVE_S = 20
# The invocations one document's reading takes at most: MOST_CALLS parts, READ_AT_ONCE at a
# time and each asked twice at most, are six calls one after another, two to an invocation
# where each takes all the time it has; one for what they say of rows that repeat (statement_
# repeats: all at once, each told once of what does not hold); one for its calculations and those
# it may change, read after them; and one for the rows they leave out of every figure
# (statement_uncounted), read after those. What is left then waits for its next registration.
ROUNDS = 6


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


def basis_of(statements: Sequence[DocumentStatement]) -> str:
    """What of the statements the reader was shown, and the ids it is kept by."""
    return fingerprint([[s.id, s.kind, s.term, s.text, s.formula] for s in statements])


class Left(NamedTuple):
    """What is left to read of a document's rules, and what was read of them before."""

    before: DocumentBearings | None
    # The ids of the statements asked of no more.
    known: frozenset[str]
    parts: list[Part]


def left_of(files: JsonFiles, analysis: DocumentAnalysis) -> Left:
    """Of the statements as they are now: what was kept of others is none of theirs, and what
    another release asked otherwise is asked again, kept until it is answered."""
    statements = analysis.statements
    if not parts_of(statements):
        return Left(None, frozenset(), [])
    before = load_bearings(files, analysis.project_id, analysis.document_id, analysis.version)
    if before is not None and before.basis not in ("", basis_of(statements)):
        before = None
    known: frozenset[str] = frozenset()
    if before is not None and before.prompt_version == PROMPT_VERSION:
        # Kept before its basis was, only the rules are told of as unread, not the facts of
        # a call that did not answer: where any was, what it placed alone is known.
        told = before.basis or not before.unread
        known = (
            frozenset(s.id for s in statements) - frozenset(before.unread)
            if told
            else frozenset(b.statement for b in before.bearings)
        )
    return Left(before, known, parts_of(statements, known))


def read_bearings(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    client: Callable[[], Any],
    model: str,
    remaining_s: Callable[[], float] = lambda: math.inf,
    current: Callable[[], bool] = lambda: True,
) -> DocumentBearings | None:
    """What the rules of `analysis` bear on, what is left of it read and kept with what was:
    as it is kept already where nothing is left or no call answered, None for a document
    asked nothing. `client`: the model client, opened where there is something to ask and the
    time to; `remaining_s`: the seconds left of the invocation; `current`: whether the
    document still is this analysis, asked before anything is kept (deleted meanwhile, it is
    left no file)."""
    before, known, parts = left_of(files, analysis)

    def begin() -> bool:
        return remaining_s() >= CALL_RESERVE_S

    if not parts or not begin():
        return before
    failed: list[Exception] = []
    apart: Counter[str] = Counter()
    pool = ThreadPoolExecutor(READINGS * min(READ_AT_ONCE, len(parts)))

    def at_once(one: Callable[[Part], Any], asked: Iterable[Part]) -> Iterator[Any]:
        calls = [pool.submit(one, part) for part in asked]
        for call in in_time(calls, lambda: remaining_s() - WRITE_RESERVE_S):
            yield call.result() if call else None

    try:
        bearings, unread = read(
            analysis.statements,
            sections_of(files, analysis),
            client().converse,
            model,
            known=known,
            at_once=at_once,
            begin=begin,
            failed=failed.append,
            parted=lambda what: apart.update([what]),
        )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    log.info(
        "document.bearings %s",
        json.dumps(
            {
                "document": analysis.document_id,
                "read": len(bearings),
                "of_none": sum(not b.on and not b.every for b in bearings),
                "of_every": sum(b.every for b in bearings),
                # The rules the two readings place apart, by what they part on.
                "apart": dict(sorted(apart.items())),
                "kept": len(before.bearings) if before else 0,
                "unread": len(unread),
                "failed": sorted({type(e).__name__ for e in failed}),
            }
        ),
    )
    if not bearings or not current():
        return before
    placed = {b.statement: b for b in [*(before.bearings if before else []), *bearings]}
    found = DocumentBearings(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        model=model,
        created_at=datetime.now(UTC),
        bearings=[placed[s.id] for s in analysis.statements if s.id in placed],
        unread=unread,
        basis=basis_of(analysis.statements),
    )
    key = bearings_key(analysis.project_id, analysis.document_id, analysis.version)
    files.put_json(key, found.model_dump_json())
    return found
