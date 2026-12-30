"""Which rows a published document's rules leave out of every figure (core.query.
document_uncounted), read by the document's model once its calculations are, compared with those
on the data, and kept beside its analysis for the questions that count them (core.query.
uncounted_rows).

It is read last. A rule is asked of only where two calculations or more were read with it, this
document's or another's, and carry it out already: of any other nothing would bear out what is
read. Or where a definition it rules was left open: which rows those are may be all it asks, and it
is read again with them (document_uncounted.Uncounted.told; document_pipeline._calculate). One read
so bears nothing of the rule out: which those were is kept with it (Uncounted.told_to), and each
says so itself (ReadCalculation.rows_told).
What was read of a rule stays while the statements and the catalog are those it was read of.
What the calculations hold moves by itself (a definition read again, a document added or gone), and
is compared with it again then, by a query or two of the table and no call of the model.
"""

import json
import logging
import math
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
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
from application.documents.statement_repeats import Measure
from application.knowledge.document_definitions import MEASURE_SCAN_BYTES, as_written
from application.projects.source_context_objects import missing
from core.analysis.athena import QueryResult
from core.documents.given_rules import plain
from core.documents.model import DocumentAnalysis
from core.knowledge.columns_told import as_told
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.document_calculation import catalog_text
from core.query.document_uncounted import (
    CALCULATIONS,
    PROMPT_VERSION,
    READINGS,
    DocumentUncounted,
    RowsOut,
    Uncounted,
    asked,
    asking,
    read,
)
from core.query.uncounted_evidence import Carried, carried, read_out, read_with, waiting

log = logging.getLogger(__name__)


def uncounted_key(project_id: str, document_id: str, version: int) -> str:
    return f"{document_prefix(project_id, document_id)}/analysis/v{version:04d}.uncounted.json"


def load_uncounted(
    files: JsonFiles, project_id: str, document_id: str, version: int
) -> DocumentUncounted | None:
    """What was kept for a document version; None when nothing was (yet), or what was is not
    read by this release: its rules are then given to a question as they were before."""
    try:
        kept = files.get_json(uncounted_key(project_id, document_id, version))
    except Exception as error:
        if missing(error):
            return None
        raise
    try:
        return DocumentUncounted.model_validate_json(kept)
    except ValueError:
        log.warning("document.uncounted_unreadable document=%s v%d", document_id, version)
        return None


def told(
    kept: DocumentUncounted | None,
    analysis: DocumentAnalysis,
    definitions: Sequence[DocumentDefinition],
) -> set[tuple[str, str]]:
    """The rules whose rows are told to a definition left open that they rule, each with those."""
    texts = {s.id: s.text for s in analysis.statements}
    return {
        (x.statement, x.said)
        for x in (kept.kept if kept is not None else ())
        if x.told and waiting(definitions, analysis.document_id, texts.get(x.statement, ""))
    }


@dataclass(frozen=True)
class Left:
    """What is left to read of which rows a document's rules leave out of every figure."""

    before: DocumentUncounted | None = None
    # The rules to ask the model of, by their places among the statements.
    places: tuple[int, ...] = ()
    # What the calculations hold of each rule kept before, by its statement, and what is to be
    # compared with it; the rules, by what they say, that a definition left open is ruled by, or
    # was before it was told their rows.
    held: Mapping[str, Carried | None] = field(default_factory=dict)
    moved: bool = False
    waited: Collection[str] = ()
    # Those calculations' definitions, the knowledge they are read on, the catalog of it as the
    # model reads it, and what all of it is known by.
    definitions: Sequence[DocumentDefinition] = ()
    snapshot: KnowledgeSnapshot | None = None
    shown: str = ""
    basis: str = ""

    @property
    def any(self) -> bool:
        return bool(self.places) or self.moved


def left_of(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    definitions: Callable[[], Sequence[DocumentDefinition]],
    knowledge: Callable[[], KnowledgeSnapshot | None],
) -> Left:
    """Of the statements, the catalog and the calculations as they are now. `definitions`: every
    one registered of the project's documents, and `knowledge`, the project's: each opened where
    the document says that some rows are in no figure of what it defines."""
    at = (files, analysis.project_id, analysis.document_id, analysis.version)
    bearings = load_bearings(*at)
    rules = asked(analysis.statements, bearings.bearings if bearings else [])
    if not rules or (snapshot := knowledge()) is None or not snapshot.tables:
        return Left()
    # In the order the documents say them: they are registered under ids drawn anew each time.
    before, every = load_uncounted(*at), sorted(definitions(), key=as_written)
    texts = {s.id: s.text for s in analysis.statements}
    told_to = {x.statement: x.told_to for x in (before.kept if before else ())}

    def borne_out(place: int) -> bool:
        s = analysis.statements[place]
        found = read_with(every, analysis.document_id, s.text, told_to.get(s.id, ()))
        return len({plain(one.word) for one in found if not one.told}) >= CALCULATIONS

    waited = {
        s.text
        for s in (analysis.statements[i] for i in rules)
        if waiting(every, analysis.document_id, s.text)
    }
    # What is held by its rows waits for them no more, and is read with them each time: it is asked
    # of again with other tables too, though nothing else says it.
    waited |= {
        texts[x.statement]
        for x in (before.kept if before else ())
        if x.told and x.told_to and x.statement in texts
    }
    places = [i for i in rules if borne_out(i) or analysis.statements[i].text in waited]
    if not places and before is None:
        return Left()
    snapshot = as_told(snapshot, every)
    shown = catalog_text(snapshot)
    said = [[analysis.statements[i].id, analysis.statements[i].text] for i in rules]
    basis = fingerprint([PROMPT_VERSION, said, shown])
    of = (every, snapshot, shown, basis)
    if before is None or before.basis != basis:
        return Left(before, tuple(places), {}, bool(before), waited, *of)
    # Told once, its rows are told on.
    waited |= {texts[x.statement] for x in before.kept if x.told and x.statement in texts}
    # One kept before the words it was read to were is read again where they are waited for.
    unsaid = {x.statement for x in before.kept if not x.said and texts.get(x.statement) in waited}
    known = {*before.kinds, *before.apart} - unsaid
    unread = tuple(i for i in places if analysis.statements[i].id not in known)
    held = {
        x.statement: _held(snapshot, every, analysis.document_id, texts.get(x.statement, ""), x)
        for x in before.kept
    }
    moved = any(
        _moved(x, before.kept, held[x.statement], texts.get(x.statement) in waited)
        for x in before.kept
    )
    return Left(before, unread, held, moved, waited, *of)


def _held(
    snapshot: KnowledgeSnapshot,
    definitions: Sequence[DocumentDefinition],
    document_id: str,
    says: str,
    rule: Uncounted,
) -> Carried | None:
    return carried(snapshot, read_with(definitions, document_id, says, rule.told_to), rule.out)


def _with_those_told(
    rule: Uncounted,
    definitions: Sequence[DocumentDefinition],
    analysis: DocumentAnalysis,
    says: str,
) -> Uncounted:
    """`rule` with the definitions that wait for its rows now among those it was told to, where it
    is told to them (`told`)."""
    more = waiting(definitions, analysis.document_id, says) if rule.told else set()
    if more <= {*rule.told_to}:
        return rule
    return rule.model_copy(update={"told_to": sorted({*rule.told_to, *more})})


def _others(rule: Uncounted, kept: Iterable[Uncounted]) -> list[Any]:
    """What the other rules of a document leave out of the same table."""
    return [x.out for x in kept if x.statement != rule.statement and x.table == rule.table]


def _on(
    rule: Uncounted, kept: Iterable[Uncounted], held: Carried | None, waited: bool = False
) -> str:
    """What a comparison of a rule with its calculations is made of, by its digest; or that how many
    rows it leaves out is all that is read of it (`waited`, _alone)."""
    parts = [*held.own, "", *held.whole, "", *held.tables] if held is not None else []
    return fingerprint(
        [x if isinstance(x, str) else x.model_dump_json() for x in (rule.out, *_others(rule, kept))]
        + [x if isinstance(x, str) else x.model_dump_json() for x in parts]
        + list(held.by if held is not None else ())
        + (["alone"] if waited and _alone(held) else [])
    )


def _alone(held: Carried | None) -> bool:
    """Whether calculations take a rule for nothing else, and too few carry it out to bear it
    out."""
    return held is not None and len(held.by) < CALCULATIONS


def _moved(
    rule: Uncounted, kept: Iterable[Uncounted], held: Carried | None, waited: bool = False
) -> bool:
    """Whether a rule is to be compared with its calculations: with others than it was, or where
    a query may still tell. One stopped by what may be scanned is stopped by it again."""
    unread = rule.data is not None and rule.data.outcome in ("failed", "over_time")
    return unread or rule.on != _on(rule, kept, held, waited)


def read_uncounted(
    files: JsonFiles,
    analysis: DocumentAnalysis,
    definitions: Callable[[], Sequence[DocumentDefinition]],
    knowledge: Callable[[], KnowledgeSnapshot | None],
    client: Callable[[], Any],
    model: str,
    measure: Measure | None,
    remaining_s: Callable[[], float] = lambda: math.inf,
    current: Callable[[], bool] = lambda: True,
) -> DocumentUncounted | None:
    """Which rows the rules of `analysis` leave out of every figure, what is left of it read,
    compared and kept: as it is kept already where nothing is left or no call answered, None for
    a document asked nothing. `client`: the model client, opened where there is something to ask
    and the time to; `measure`: a query on a source of the project (None: none is asked, and no
    rule is borne out); `remaining_s`: the seconds left of the invocation; `current`: whether the
    document still is this analysis, asked before anything is kept."""
    left = left_of(files, analysis, definitions, knowledge)
    snapshot, found = left.snapshot, left.before
    if snapshot is None or not left.any:
        return found
    if left.places or found is None or found.basis != left.basis:
        found = _read(files, analysis, snapshot, client, model, left, remaining_s)
    if found is None:
        return left.before
    texts = {s.id: s.text for s in analysis.statements}
    kept = []
    for x in found.kept:
        held = left.held.get(x.statement) or _held(
            snapshot, left.definitions, analysis.document_id, texts[x.statement], x
        )
        waited = texts[x.statement] in left.waited
        now = _compared(snapshot, x, found.kept, held, waited, measure, remaining_s)
        kept.append(_with_those_told(now, left.definitions, analysis, texts[x.statement]))
    found = found.model_copy(update={"kept": kept})
    log.info("document.uncounted %s", json.dumps(_said(found)))
    if not current():
        return left.before
    key = uncounted_key(analysis.project_id, analysis.document_id, analysis.version)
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
) -> DocumentUncounted | None:
    """What was read before of the same statements, with what the rules left are read to now."""
    before = left.before if left.before and left.before.basis == left.basis else None

    def begin() -> bool:
        return remaining_s() >= CALL_RESERVE_S

    if left.places and not begin():
        return None
    failed: list[Exception] = []
    pool = ThreadPoolExecutor(READINGS)

    def at_once(one: Callable[[int], Any], readings: Iterable[int]) -> Iterator[Any]:
        calls = [pool.submit(one, n) for n in readings]
        for call in in_time(calls, lambda: remaining_s() - WRITE_RESERVE_S):
            yield call.result() if call else None

    try:
        found = read(
            analysis.statements,
            sections_of(files, analysis) if left.places else {},
            left.places,
            snapshot,
            asking(client() if left.places else None, model, left.shown),
            at_once=at_once,
            begin=begin,
            failed=failed.append,
        )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if failed:
        log.warning("document.uncounted_failed %s", sorted({type(e).__name__ for e in failed}))
    if left.places and not found.kinds and not found.apart:
        return None  # no call answered
    now = {*found.kinds, *found.apart}
    kept = [*(x for x in (before.kept if before else []) if x.statement not in now), *found.kept]
    return DocumentUncounted(
        project_id=analysis.project_id,
        document_id=analysis.document_id,
        analysis_version=analysis.version,
        model=model,
        created_at=datetime.now(UTC),
        kept=kept,
        kinds={**(before.kinds if before else {}), **found.kinds},
        apart={**(before.apart if before else {}), **found.apart},
        lost={**(before.lost if before else {}), **found.lost},
        unread=found.unread,
        basis=left.basis,
    )


def _compared(
    snapshot: KnowledgeSnapshot,
    rule: Uncounted,
    kept: Sequence[Uncounted],
    held: Carried | None,
    waited: bool,
    measure: Measure | None,
    remaining_s: Callable[[], float],
) -> Uncounted:
    """`rule` with what its calculations hold and what the data says of the two, as it was where
    that is known. `waited`: a definition left open is ruled by it, and may be told its rows."""
    if not _moved(rule, kept, held, waited):
        return rule
    by, tables = (list(held.by), list(held.tables)) if held is not None else ([], [])
    update: dict[str, Any] = {"by": by, "tables": tables, "data": None, "on": ""}
    if measure is None:
        return rule.model_copy(update=update)
    update["on"] = _on(rule, kept, held, waited)
    if held is None or (_alone(held) and not waited):
        return rule.model_copy(update=update)
    source = snapshot.table(rule.table).source_id

    def within(cap: int) -> Callable[[str], QueryResult]:
        return lambda sql: measure(source, sql, cap)

    try:
        update["data"] = read_out(
            snapshot,
            rule.out,
            held if by else None,
            _others(rule, kept),
            within,
            MEASURE_SCAN_BYTES,
            time_left=lambda: remaining_s() - WRITE_RESERVE_S,
        )
    except Exception as error:
        # The source gone, or its engine: the rule is kept, and nothing is known of its rows.
        log.warning("document.uncounted_uncompared error=%s", type(error).__name__)
        update["data"] = RowsOut(outcome="failed", reason=type(error).__name__)
    return rule.model_copy(update=update)


def _said(found: DocumentUncounted) -> dict[str, Any]:
    kinds: Sequence[str] = [*found.kinds.values()]
    return {
        "document": found.document_id,
        "kinds": {k: kinds.count(k) for k in sorted({*kinds})},
        "upheld": sum(x.upheld for x in found.kept),
        "told": sum(x.told for x in found.kept),
        "calculations": [len(x.by) for x in found.kept],
        "apart": sorted(found.apart.values()),
        "lost": sorted(found.lost.values()),
        "unread": len(found.unread),
        "compared": [x.data.outcome for x in found.kept if x.data is not None],
    }
