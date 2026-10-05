"""A table's scan floor proposed from an analysis's own reads (ScanFloorProposal).

scan_estimate refuses a question by its measured estimate times the table's validated
scan_floor: a columnar file's statistics let a condition skip row groups the estimate
counts, so the estimate alone is no bound a question may be refused by. The floor is the
least ratio of what Athena scanned to what the estimate said, read from the analysis's
own measuring reads (each keeps its estimate beside its scan: ReadEstimate) where a read
is of the table alone and its estimate is by its columns' bytes (column_bytes), never a
whole partition's.

A sample counts once per distinct SQL text, not per day the same SQL ran again: the same
query on another day says little more. A floor is proposed where MIN_SQL distinct texts
of MIN_SHAPES kinds of read say it (d5's ruling, 2026-10-05); with fewer, the table stays
unvalidated, its samples said (n, spread), and logged answers add to them over time.
"""

import math
from collections.abc import Iterable
from typing import Protocol

from knoria_core.knowledge.model import KnowledgeSnapshot, ScanFloorProposal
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


def samples(reads: Iterable[tuple[str, MeasuringRead]]) -> dict[str, dict[str, tuple[str, float]]]:
    """Table -> SQL digest -> (the kind of read, scanned / estimated): the reads of one
    table measured, estimated by its columns. A text read twice keeps its least ratio."""
    found: dict[str, dict[str, tuple[str, float]]] = {}
    for kind, read in reads:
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
        ratio = read.scanned_bytes / e.bytes
        kept = found.setdefault(e.table, {})
        if e.sql_digest not in kept or ratio < kept[e.sql_digest][1]:
            kept[e.sql_digest] = (kind, ratio)
    return found


def propose_floors(
    snapshot: KnowledgeSnapshot,
    reads: Iterable[tuple[str, MeasuringRead]],
    run: str,
    source_id: str,
) -> KnowledgeSnapshot:
    """The source's tables, each with the floor its reads in `run` propose (None where it
    had no sample: re-derived each version); scan_floor itself is left as it is."""
    by_table = samples(reads)
    tables = []
    for table in snapshot.tables:
        if table.source_id != source_id:
            tables.append(table)
            continue
        found = by_table.get(table.id)
        proposal = None
        if found:
            ratios = [r for _, r in found.values()]
            shapes = sorted({k for k, _ in found.values()})
            enough = len(found) >= MIN_SQL and len(shapes) >= MIN_SHAPES
            proposal = ScanFloorProposal(
                floor=_down(min(ratios)) if enough else None,
                samples=len(found),
                shapes=shapes,
                low=_down(min(ratios)),
                high=_up(max(ratios)),
                run=run,
            )
        tables.append(table.model_copy(update={"scan_floor_proposal": proposal}))
    return snapshot.model_copy(update={"tables": tables})
