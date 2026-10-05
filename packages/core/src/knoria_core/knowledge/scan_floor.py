"""A table's scan floor proposed from an analysis's own reads (ScanFloorProposal).

scan_estimate refuses a question by its measured estimate times the table's validated
scan_floor: a columnar file's statistics let a condition skip row groups the estimate
counts, so the estimate alone is no bound a question may be refused by. The floor is the
least ratio of what Athena scanned to what the estimate said, read from the analysis's
own measuring reads (each keeps its estimate beside its scan: ReadEstimate) where a read
is of the table alone and its estimate is by its columns' bytes (column_bytes), never a
whole partition's.

A sample counts once per distinct SQL text, not per day the same SQL ran again: the same
query on another day says little more. One analysis reads a table once a kind, so the
samples are pooled over the versions (TableKnowledge.scan_floor_samples, carried from the
version before at each publish): the days differ between runs, so their texts are other
reads. Pooling only lowers a least ratio, so it never makes a floor less safe. A sample
holds for the file layout it was read under (format and stripe or row group size: the
engine reads a small ORC stripe whole): one of another layout is dropped. A floor is
proposed where MIN_SQL distinct texts of MIN_SHAPES kinds of read say it (d5's ruling,
2026-10-05); with fewer, the table stays unvalidated, its samples said (n, spread).

Before any proposal is promoted to scan_floor (which refuses), an answer whose scanned /
estimated ratio falls under the table's live floor must disable that floor at answer
time (logged; the refusal ignores it until the next publish derives it again): an error
toward answering, never toward a wrong refusal (d5, 2026-10-05). Nothing refuses by a
proposal, so until then the answers' samples join at publish.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from knoria_core.knowledge.model import FloorSample, KnowledgeSnapshot, ScanFloorProposal
from knoria_core.query.scan_estimate import ReadEstimate

MIN_SQL = 5
MIN_SHAPES = 2
PLACES = 6


def _down(ratio: float) -> float:
    """A ratio to PLACES places, never above it: a floor rounded up would sit over the
    least ratio observed, and refuse a question it would scan less than."""
    return math.floor(ratio * 10**PLACES) / 10**PLACES


def _up(ratio: float) -> float:
    return math.ceil(ratio * 10**PLACES) / 10**PLACES


class MeasuringRead(Protocol):
    @property
    def scanned_bytes(self) -> int | None: ...
    @property
    def estimate(self) -> ReadEstimate | None: ...
    @property
    def outcome(self) -> str: ...


def samples(reads: Iterable[tuple[str, str, MeasuringRead]]) -> list[tuple[str, FloorSample]]:
    """Each (kind, where it was seen, read) of one table measured, estimated by its
    columns, as (its table, a sample): what it scanned over its estimate, under the layout
    its estimate was made with."""
    found = []
    for kind, seen, read in reads:
        e = read.estimate
        if (
            read.outcome != "measured"
            or e is None
            or not e.measured
            or e.table is None
            or not e.bytes
            or read.scanned_bytes is None
        ):
            continue
        found.append(
            (
                e.table,
                FloorSample(
                    sql_digest=e.sql_digest,
                    kind=kind,
                    ratio=read.scanned_bytes / e.bytes,
                    seen=seen,
                    layout=e.layout,
                ),
            )
        )
    return found


@dataclass
class AnsweredRead:
    """A stored answer as a measuring read: what its SQL scanned beside its estimate."""

    scanned_bytes: int | None
    estimate: ReadEstimate | None
    outcome: str


def answered(questions: Iterable[tuple[str, object]]) -> list[tuple[str, str, MeasuringRead]]:
    """(question id, its answer) as (kind, seen, read): answers the QuerySpec path ran."""
    found: list[tuple[str, str, MeasuringRead]] = []
    for question_id, answer in questions:
        e = getattr(answer, "estimate", None)
        if e is None:
            continue
        status = "measured" if getattr(answer, "status", "") == "answered" else "unanswered"
        read = AnsweredRead(getattr(answer, "scanned_bytes", None), e, status)
        found.append(("answer", f"answer:{question_id}", read))
    return found


def propose_floors(
    snapshot: KnowledgeSnapshot,
    reads: Iterable[tuple[str, str, MeasuringRead]],
    run: str,
    source_id: str,
    previous: KnowledgeSnapshot | None = None,
) -> KnowledgeSnapshot:
    """The source's tables, each with its samples pooled (those `previous` held under the
    table's layout, and `reads`: this run's, the stored answers') and the floor they
    propose; scan_floor itself is left as it is."""
    by_table: dict[str, list[FloorSample]] = {}
    for table_id, sample in samples(reads):
        by_table.setdefault(table_id, []).append(sample)
    held = {t.id: t.scan_floor_samples for t in previous.tables} if previous else {}
    tables = []
    for table in snapshot.tables:
        if table.source_id != source_id:
            tables.append(table)
            continue
        pool: dict[str, FloorSample] = {}
        for sample in [*held.get(table.id, []), *by_table.get(table.id, [])]:
            if sample.layout != table.file_layout:
                continue  # read under another layout: it says nothing of this one
            kept = pool.get(sample.sql_digest)
            if kept is None or sample.ratio < kept.ratio:
                pool[sample.sql_digest] = sample
        tables.append(
            table.model_copy(
                update={
                    "scan_floor_samples": sorted(pool.values(), key=lambda s: s.sql_digest),
                    "scan_floor_proposal": _proposed(list(pool.values()), run),
                }
            )
        )
    return snapshot.model_copy(update={"tables": tables})


def _proposed(pool: list[FloorSample], run: str) -> ScanFloorProposal | None:
    if not pool:
        return None
    ratios = [s.ratio for s in pool]
    shapes = sorted({s.kind for s in pool})
    enough = len(pool) >= MIN_SQL and len(shapes) >= MIN_SHAPES
    return ScanFloorProposal(
        floor=_down(min(ratios)) if enough else None,
        samples=len(pool),
        shapes=shapes,
        low=_down(min(ratios)),
        high=_up(max(ratios)),
        run=run,
    )
