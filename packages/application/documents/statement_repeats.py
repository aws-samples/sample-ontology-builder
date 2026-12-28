"""What a published document's rules say of rows that repeat (core.query.document_repeats), read by
the document's model once what they bear on is known, measured on the data, and kept beside its
analysis.

It is read after the rules' roles (statement_bearings), which say which of them are asked, and
before the document's calculations (calculation_readings), which are read knowing what code keeps
by itself. Each thing the rules say is measured by a query or two of its table (core.knowledge.
rows_alike): whether the rows a rule calls one thing are alike. A question takes one of them only
where they are, or where the document says which (core.query.repeated_rows).

What was read stays while the statements, their roles and the catalog are those it was read of;
of others it is read again with the document's next registration. What could not be measured is
measured then.
"""

import json
import logging
import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from application.documents.document_store import JsonFiles, document_prefix
from application.documents.in_time import in_time
from application.documents.statement_bearings import (
    CALL_RESERVE_S,
    WRITE_RESERVE_S,
    load_bearings,
    sections_of,
)
from application.knowledge.document_definitions import MEASURE_SCAN_BYTES
from application.projects.source_context_objects import missing
from core.analysis.athena import QueryResult
from core.documents.model import DocumentAnalysis
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.rows_alike import RowsAlike, read_alike
from core.query.document_calculation import catalog_text
from core.query.document_repeats import (
    PROMPT_VERSION,
    READINGS,
    DocumentRepeats,
    Part,
    Repeats,
    asked,
    converse,
    keys_text,
    read,
)

log = logging.getLogger(__name__)

# Runs a query on one source of the project, stopped by the engine past the bytes given.
type Measure = Callable[[str, str, int], QueryResult]


def repeats_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.repeats.json"


def load_repeats(
    files: JsonFiles, project_id: str, document_id: str, version: int
) -> DocumentRepeats | None:
    """What was kept for a document version; None when nothing was (yet), or what was is not
    read by this release: its rules are then given to a question as they were before."""
    try:
        kept = files.get_json(repeats_key(project_id, document_id, version))
    except Exception as error:
        if missing(error):
            return None
        raise
    try:
        return DocumentRepeats.model_validate_json(kept)
    except ValueError:
        log.warning("document.repeats_unreadable document=%s v%d", document_id, version)
        return None


@dataclass(frozen=True)
class Left:
    """What is left to read of what a document's rules say of rows that repeat."""

    before: DocumentRepeats | None = None
    parts: tuple[Part, ...] = ()
    roles: Mapping[str, str | None] = field(default_factory=dict)
    # The knowledge its rows are told on; the catalog of it as the model reads it, and what all
    # of it is known by.
    snapshot: KnowledgeSnapshot | None = None
    shown: str = ""
    basis: str = ""
    # Whether no query has read the rows of some kept before.
    unmeasured: bool = False

    @property
    def any(self) -> bool:
        return bool(self.parts) or self.unmeasured


def left_of(
    files: JsonFiles, analysis: DocumentAnalysis, knowledge: Callable[[], KnowledgeSnapshot | None]
) -> Left:
    """Of the statements, the roles and the catalog as they are now. `knowledge`: the project's,
    opened where the document says that something is counted once."""
    bearings = load_bearings(files, analysis.project_id, analysis.document_id, analysis.version)
    roles = {b.statement: b.role for b in bearings.bearings} if bearings else {}
    parts = tuple(asked(analysis.statements, roles))
    snapshot = knowledge() if parts else None
    if snapshot is None or not snapshot.tables:
        return Left()
    shown = catalog_text(snapshot)
    of = [[s.id, s.text, roles.get(s.id)] for s in analysis.statements]
    basis = fingerprint([PROMPT_VERSION, of, shown, keys_text(snapshot)])
    before = load_repeats(files, analysis.project_id, analysis.document_id, analysis.version)
    if before is None or before.basis != basis or before.unread:
        return Left(before, parts, roles, snapshot, shown, basis)
    unmeasured = any(_unmeasured(x) for x in before.kept)
    return Left(before, (), roles, snapshot, shown, basis, unmeasured)


def _unmeasured(kept: Repeats) -> bool:
    """Whether a query may still tell what its rows are alike in: one stopped by what may be
    scanned is stopped by it again."""
    if kept.row is None:
        return False
    return kept.data is None or kept.data.outcome in ("failed", "over_time")


def read_repeats(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    knowledge: Callable[[], KnowledgeSnapshot | None],
    client: Callable[[], Any],
    model: str,
    measure: Measure | None,
    remaining_s: Callable[[], float] = lambda: math.inf,
    current: Callable[[], bool] = lambda: True,
) -> DocumentRepeats | None:
    """What the rules of `analysis` say of rows that repeat, what is left of it read, measured
    and kept: as it is kept already where nothing is left or no call answered, None for a
    document asked nothing. `knowledge`: the project's; `client`: the model client, opened where
    there is something to ask and the time to; `measure`: a query on a source of the project
    (None: none is asked); `remaining_s`: the seconds left of the invocation; `current`: whether
    the document still is this analysis, asked before anything is kept."""
    left = left_of(files, analysis, knowledge)
    snapshot, found = left.snapshot, left.before
    if snapshot is None or not left.any:
        return found
    if left.parts:
        found = _read(files, analysis, snapshot, client, model, left, remaining_s)
    if found is None:
        return left.before
    if measure is not None:
        kept = [_measured(snapshot, x, measure, remaining_s) for x in found.kept]
        found = found.model_copy(update={"kept": kept})
    log.info("document.repeats %s", json.dumps(_said(found)))
    if not current():
        return left.before
    key = repeats_key(analysis.project_id, analysis.document_id, analysis.version)
    files.put_json(key, found.model_dump_json())
    return found


def _read(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    snapshot: KnowledgeSnapshot,
    client: Callable[[], Any],
    model: str,
    left: Left,
    remaining_s: Callable[[], float],
) -> DocumentRepeats | None:
    def begin() -> bool:
        return remaining_s() >= CALL_RESERVE_S

    if not begin():
        return None
    failed: list[Exception] = []
    pool = ThreadPoolExecutor(READINGS * len(left.parts))

    def at_once(one: Callable[[Part], Any], parts: Iterable[Part]) -> Iterator[Any]:
        calls = [pool.submit(one, part) for part in parts]
        for call in in_time(calls, lambda: remaining_s() - WRITE_RESERVE_S):
            yield call.result() if call else None

    try:
        found = read(
            analysis.statements,
            sections_of(files, analysis),
            left.roles,
            snapshot,
            converse(client(), model, left.shown, keys_text(snapshot)),
            at_once=at_once,
            begin=begin,
            failed=failed.append,
        )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if failed:
        log.warning("document.repeats_failed %s", sorted({type(e).__name__ for e in failed}))
    if not found.kinds and not found.apart:
        return None  # no call answered
    return DocumentRepeats(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        model=model,
        created_at=datetime.now(UTC),
        kept=found.kept,
        kinds=found.kinds,
        apart=found.apart,
        lost=found.lost,
        unread=found.unread,
        basis=left.basis,
    )


def _measured(
    snapshot: KnowledgeSnapshot,
    kept: Repeats,
    measure: Measure,
    remaining_s: Callable[[], float],
) -> Repeats:
    """`kept` with what its rows are alike in, as it was where that is known."""
    if not _unmeasured(kept) or kept.row is None:
        return kept
    source = snapshot.table(kept.row.table).source_id

    def within(cap: int) -> Callable[[str], QueryResult]:
        return lambda sql: measure(source, sql, cap)

    try:
        data = read_alike(
            snapshot,
            kept.row.table,
            kept.row.each,
            within,
            MEASURE_SCAN_BYTES,
            order=[name for name, _ in kept.row.order()],
            time_left=lambda: remaining_s() - WRITE_RESERVE_S,
        )
    except Exception as error:
        # The source gone, or its engine: the rule is kept, and nothing is known of its rows.
        log.warning("document.repeats_unmeasured error=%s", type(error).__name__)
        data = RowsAlike(outcome="failed", reason=type(error).__name__)
    return kept.model_copy(update={"data": data})


def _said(found: DocumentRepeats) -> dict[str, Any]:
    kinds: Sequence[str] = [*found.kinds.values()]
    return {
        "document": found.document_id,
        "kinds": {k: kinds.count(k) for k in sorted({*kinds})},
        "kept": len(found.kept),
        "upheld": sum(x.upheld for x in found.kept),
        "apart": sorted(found.apart.values()),
        "lost": sorted(found.lost.values()),
        "unread": len(found.unread),
        "measured": [x.data.outcome for x in found.kept if x.data is not None],
    }
