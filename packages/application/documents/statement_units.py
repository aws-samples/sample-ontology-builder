"""In which unit a published document says its data is kept, and in which figures of it are given
(core.query.document_units), read by the document's model and kept beside its analysis for the
questions that count those columns (core.query.kept_units).

The document's own calculations are read from its words and turn what they have to; this is read
for the figures no definition of a document says, so it waits for none of them. The statements
that speak of a unit are found once for the statements as they are. What they say of the columns
is read again where the project's columns of numbers are others than they were, and asks nothing
of a document that says of no data in which unit it is kept.
"""

import json
import logging
import math
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from application.documents.document_store import JsonFiles, document_prefix
from application.documents.in_time import in_time
from application.documents.statement_bearings import (
    CALL_RESERVE_S,
    WRITE_RESERVE_S,
    sections_of,
)
from application.projects.source_context_objects import missing
from core.documents.model import DocumentAnalysis
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.document_units import (
    MOST_STATEMENTS,
    PROMPT_VERSION,
    READINGS,
    DocumentUnits,
    amounts_text,
    asking,
    find,
    finding,
    parts_of,
    read,
)

log = logging.getLogger(__name__)


def units_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.units.json"


def load_units(
    files: JsonFiles, project_id: str, document_id: str, version: int
) -> DocumentUnits | None:
    """What was kept for a document version; None when nothing was (yet), or what was is not
    read by this release: its statements are then given to a question as their words alone."""
    try:
        kept = files.get_json(units_key(project_id, document_id, version))
    except Exception as error:
        if missing(error):
            return None
        raise
    try:
        return DocumentUnits.model_validate_json(kept)
    except ValueError:
        log.warning("document.units_unreadable document=%s v%d", document_id, version)
        return None


@dataclass(frozen=True)
class Left:
    """What is left to read of what a document says of units."""

    before: DocumentUnits | None = None
    # Whether the statements that speak of one are to be found, and whether what they say of the
    # columns is to be read.
    find: bool = False
    read: bool = False
    snapshot: KnowledgeSnapshot | None = None
    # The columns of numbers as the model reads them, and what the statements and they are known by.
    shown: str = ""
    said: str = ""
    basis: str = ""

    @property
    def any(self) -> bool:
        return self.find or self.read


def left_of(
    files: JsonFiles, analysis: DocumentAnalysis, knowledge: Callable[[], KnowledgeSnapshot | None]
) -> Left:
    """Of the statements and the columns as they are now. `knowledge`: the project's, opened for
    a document that states something."""
    if not analysis.statements:
        return Left()
    before = load_units(files, analysis.project_id, analysis.document_id, analysis.version)
    said = fingerprint([PROMPT_VERSION, [[s.id, s.text] for s in analysis.statements]])
    known = before is not None and before.said == said
    if known and before is not None and not before.says_kept:
        return Left(before)  # it says of no data in which unit it is kept, whatever the columns
    snapshot = knowledge()
    shown = amounts_text(snapshot) if snapshot is not None else ""
    if not shown:
        return Left(before)
    basis = fingerprint([said, shown])
    unread = before is None or before.basis != basis
    return Left(before, not known, unread, snapshot, shown, said, basis)


def read_units(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    knowledge: Callable[[], KnowledgeSnapshot | None],
    client: Callable[[], Any],
    model: str,
    remaining_s: Callable[[], float] = lambda: math.inf,
    current: Callable[[], bool] = lambda: True,
) -> DocumentUnits | None:
    """What the statements of `analysis` say of units, what is left of it read and kept: as it is
    kept already where nothing is left or no call answered. `knowledge`: the project's; `client`:
    the model client, opened where there is something to ask and the time to; `remaining_s`: the
    seconds left of the invocation; `current`: whether the document still is this analysis, asked
    before anything is kept."""
    left = left_of(files, analysis, knowledge)
    if not left.any or left.snapshot is None or remaining_s() < CALL_RESERVE_S:
        return left.before
    found = _found(files, analysis, client, model, left, remaining_s) if left.find else left.before
    if found is None:
        return left.before
    found = _read(files, analysis, client, model, left, found, remaining_s)
    log.info("document.units %s", json.dumps(_said(found)))
    if not current():
        return left.before
    key = units_key(analysis.project_id, analysis.document_id, analysis.version)
    files.put_json(key, found.model_dump_json())
    return found


def _at_once[T](
    most: int, remaining_s: Callable[[], float]
) -> Callable[[Callable[[Any], T], Iterable[Any]], Iterator[T | None]]:
    """Runs each of some calls at once, None for one that there is no time to wait for."""

    def run(one: Callable[[Any], T], each: Iterable[Any]) -> Iterator[T | None]:
        pool = ThreadPoolExecutor(most)
        try:
            calls = [pool.submit(one, x) for x in each]
            for call in in_time(calls, lambda: remaining_s() - WRITE_RESERVE_S):
                yield call.result() if call else None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    return run


def _found(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    client: Callable[[], Any],
    model: str,
    left: Left,
    remaining_s: Callable[[], float],
) -> DocumentUnits | None:
    """Which statements speak of a unit; None where some call did not answer: found by the next
    run."""
    statements, sections = analysis.statements, sections_of(files, analysis)
    ask, parts = finding(client(), model), parts_of(statements)

    def one(places: list[int]) -> tuple[list[int], list[int]] | None:
        try:
            return find(statements, sections, places, ask)
        except Exception as error:
            log.warning("document.units_unfound error=%s", type(error).__name__)
            return None

    each = list(_at_once(len(parts), remaining_s)(one, parts))
    if any(found is None for found in each):
        return None
    return DocumentUnits(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        model=model,
        created_at=datetime.now(UTC),
        says_kept=[statements[i].id for found in each if found for i in found[0]],
        says_given=[statements[i].id for found in each if found for i in found[1]],
        said=left.said,
    )


def _read(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    client: Callable[[], Any],
    model: str,
    left: Left,
    found: DocumentUnits,
    remaining_s: Callable[[], float],
) -> DocumentUnits:
    """`found` with what its statements say of the columns: without it, to be read by the next
    run, where a call did not answer or there is no time to."""
    unread = found.model_copy(update={"kept": [], "apart": {}, "lost": [], "basis": ""})
    if not found.says_kept:
        return unread.model_copy(update={"basis": left.basis})
    if remaining_s() < CALL_RESERVE_S or left.snapshot is None:
        return unread
    at = {s.id: i for i, s in enumerate(analysis.statements)}
    # Those of a unit kept in first: of none, what a figure is given in says nothing.
    asked = dict.fromkeys([*found.says_kept, *found.says_given])
    places = sorted(at[s] for s in list(asked)[:MOST_STATEMENTS] if s in at)
    failed: list[Exception] = []
    said = read(
        analysis.statements,
        sections_of(files, analysis),
        places,
        left.snapshot,
        asking(client(), model, left.shown),
        at_once=_at_once(READINGS, remaining_s),
        begin=lambda: remaining_s() >= CALL_RESERVE_S,
        failed=failed.append,
    )
    if failed:
        log.warning("document.units_failed %s", sorted({type(e).__name__ for e in failed}))
    if said is None:
        return unread
    now = {"kept": said.kept, "apart": said.apart, "lost": said.lost, "basis": left.basis}
    return unread.model_copy(update=now)


def _said(found: DocumentUnits) -> dict[str, Any]:
    return {
        "document": found.document_id,
        "says": [len(found.says_kept), len(found.says_given)],
        "columns": sum(len(x.columns) for x in found.kept),
        "turned": sum(len(x.columns) for x in found.kept if x.turned),
        "apart": sorted(found.apart.values()),
        "lost": found.lost,
        "read": bool(found.basis),
    }
