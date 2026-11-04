"""The reads a stage run in rounds made of the source (publish, link), kept so that a
round resumed asks none again.

A publish reads the source for minutes: the plans and keys it verifies, then the
measurements (time semantics, scope values, row identities, definition pairs), one after
another, each up to athena.QUERY_TIMEOUT_S. Within one worker invocation (15 minutes) a
large source's do not all fit (2026-10-08: 142 reads, 13 minutes of them before the scope
values; the invocation was cut off in the middle of a 99 GiB read, which ran on unbilled).
A link reads as long over many tables: the sketches and lookups, a dictionary's rows one
after another, the fan-out and alignment of every relationship (2026-10-11: 127 tables of
one JSON source, 278 reads, cut off among the dictionaries). So no read is started with
less of the invocation left than ROUND_RESERVE_S: the stage stops there (RoundPaused)
and the state machine runs it again, the next round.

Each read's outcome is kept as it ends, under the run (`publish_reads_key`,
`link_reads_key`; written at most `save_every_s` apart, and whole when a round stops):
its rows, or the failure it was (a read stopped at its cap or its time, failed for the
query). The stage is run again from its start over the same artifacts, and each read it
asks again (the same SQL within the same cap) is answered by what was kept: none is run
twice, none billed twice (`consume` is called by the live read alone), and the stages'
budgets, read down by each answer's bytes, come out as they did. What the engine turned
away for its load (transient) is not kept: asked again, it is read again. A read the
knowledge in force asks differently (an edit applied in between) is new, and run.
"""

import hashlib
import json
import logging
import math
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from application.analysis.analysis_store import AnalysisRun, run_prefix
from application.artifacts import ArtifactStore
from core.analysis.athena import QUERY_TIMEOUT_S, QueryFailed, QueryResult, ScanStopped
from core.outside_errors import error_code

log = logging.getLogger(__name__)

# What a read started now may take (its stop at QUERY_TIMEOUT_S, then the stop's wait for
# what it scanned) and what the stage still does once its last read ends (a publish's
# merge and version, a link's relationships judged and written): no read starts with less
# of the invocation left.
ROUND_RESERVE_S = QUERY_TIMEOUT_S + 90
# How often a publish writes what was read as reads end: the plans, a hundred and more of
# a second each, six at a time, are not each a write of everything read so far. A round
# that stops writes it all (save); one cut off anyway loses this much of its reads.
SAVE_EVERY_S = 5.0

Query = Callable[[str], QueryResult]
# The pipeline's QueryFactory (analysis.py), as a stage calls it: the source, where its
# scan is billed, and the cap of the read.
Factory = Callable[..., Query]


class RoundPaused(Exception):
    """Too little of the invocation is left to start another read: the stage stops
    here, what it read kept, to be run again. Not a QueryFailed: no stage takes it for a
    read that failed."""


def publish_reads_key(run: AnalysisRun) -> str:
    return f"{run_prefix(run)}/publish-reads.json"


def link_reads_key(run: AnalysisRun) -> str:
    return f"{run_prefix(run)}/link-reads.json"


def _kept(outcome: QueryResult | QueryFailed) -> dict[str, Any]:
    if isinstance(outcome, QueryResult):
        return {
            "columns": outcome.columns,
            "rows": outcome.rows,
            "scanned_bytes": outcome.scanned_bytes,
            "truncated": outcome.truncated,
            "types": list(outcome.types),
        }
    return {
        "failed": str(outcome),
        "stopped": isinstance(outcome, ScanStopped),
        "transient": outcome.transient,
        "asked_again": outcome.asked_again,
        "scanned_bytes": outcome.scanned_bytes,
    }


def _outcome(kept: dict[str, Any]) -> QueryResult | QueryFailed:
    if "failed" not in kept:
        return QueryResult(
            kept["columns"],
            kept["rows"],
            kept["scanned_bytes"],
            truncated=kept["truncated"],
            types=tuple(kept["types"]),
        )
    if kept["stopped"]:
        return ScanStopped(kept["failed"], kept["scanned_bytes"])
    return QueryFailed(
        kept["failed"],
        transient=kept["transient"],
        asked_again=kept["asked_again"],
        scanned_bytes=kept["scanned_bytes"],
    )


class RoundReads:
    """One round's reads of a stage, kept under `key`: those kept by the rounds before it
    (none on the first, `resumed` False: a stage run anew, a republish among them, reads
    the source anew), and those it makes, each kept as it ends. `remaining_s`: what is
    left of the invocation. `save_every_s`: how often what was read is written as reads
    end; None, only when the round stops (save)."""

    def __init__(
        self,
        artifacts: ArtifactStore,
        key: str,
        *,
        resumed: bool,
        allow_new: bool = False,
        remaining_s: Callable[[], float] = lambda: math.inf,
        save_every_s: float | None = SAVE_EVERY_S,
        incremental: bool = False,
    ) -> None:
        self._artifacts = artifacts
        self._key = key
        self._remaining_s = remaining_s
        self._save_every_s = save_every_s
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._resumed = resumed
        self._read_locks: dict[tuple[int | None, str], Any] = {}
        self._incremental = incremental
        self._generation = uuid.uuid4().hex
        self._pieces: dict[tuple[int | None, str], str] = {}
        self._cursor = 0
        self._journal_failed = False
        self._indexed_count = 0
        self._reads: dict[tuple[int | None, str], dict[str, Any]] = {}
        base = None
        if resumed:
            base = self._optional(self._key)
            index = self._optional(self._key + ".index") if incremental else None
            if index and (base is None or base.get("generation") == index["generation"]):
                self._generation = index["generation"]
                self._pieces = {(item["cap"], item["sql"]): item["key"] for item in index["reads"]}
                self._cursor = index["cursor"]
                while entry := self._optional(
                    f"{self._key}.journal/{self._generation}/{self._cursor:012d}.json"
                ):
                    self._pieces[(entry["cap"], entry["sql"])] = entry["key"]
                    self._cursor += 1
                with ThreadPoolExecutor(max_workers=8) as pool:
                    loaded = list(pool.map(artifacts.get_json, self._pieces.values()))
                self._reads = {
                    identity: json.loads(value)
                    for identity, value in zip(self._pieces, loaded, strict=True)
                }
            elif base is None and not allow_new:
                raise KeyError(self._key)
            for read in (base or {}).get("reads", []):
                self._reads.setdefault((read["cap"], read["sql"]), read["outcome"])
        self.kept = len(self._reads)
        self.made = 0
        self._saved_at = -math.inf
        if incremental:
            self._flush(
                force=True,
                compatibility=(base is not None and base.get("generation") != self._generation),
            )

    def save(self) -> None:
        self._flush(force=True, compatibility=True)

    def _flush(self, *, force: bool, compatibility: bool) -> None:
        if not self._io_lock.acquire(blocking=force):
            return
        try:
            with self._lock:
                if not force and (
                    self._save_every_s is None
                    or time.monotonic() - self._saved_at < self._save_every_s
                    or (self._incremental and len(self._pieces) < max(1, self._indexed_count * 2))
                ):
                    return
                reads = (
                    [
                        {"cap": c, "sql": sql, "outcome": outcome}
                        for (c, sql), outcome in self._reads.items()
                    ]
                    if compatibility
                    else []
                )
                pieces = [
                    {"cap": cap, "sql": sql, "key": key} for (cap, sql), key in self._pieces.items()
                ]
            # No remote I/O while holding the lock used by unrelated queries.
            if self._incremental:
                self._artifacts.put_json(
                    self._key + ".index",
                    json.dumps(
                        {
                            "generation": self._generation,
                            "cursor": self._cursor,
                            "reads": pieces,
                        },
                        ensure_ascii=False,
                    ),
                )
            if compatibility:
                self._artifacts.put_json(
                    self._key,
                    json.dumps(
                        {
                            "reads": reads,
                            **({"generation": self._generation} if self._incremental else {}),
                        },
                        ensure_ascii=False,
                    ),
                )
            with self._lock:
                self._saved_at = time.monotonic()
                self._indexed_count = len(pieces)
        finally:
            self._io_lock.release()

    def _piece_key(self, cap, sql):
        digest = hashlib.sha256(json.dumps((cap, sql)).encode()).hexdigest()
        return f"{self._key}.pieces/{self._generation}/{digest}.json"

    def _optional(self, key: str) -> dict | None:
        try:
            return json.loads(self._artifacts.get_json(key))
        except Exception as error:
            if isinstance(error, KeyError) or error_code(error) in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise

    def factory(self, query_factory: Factory) -> Factory:
        """`query_factory`, each read answered by what was kept of it, or run (when the
        invocation has time left for it) and kept."""

        def factory(source: Any, consume: Callable[[int], None], cap: int | None = None) -> Query:
            live = query_factory(source, consume, cap)

            def once(sql: str) -> QueryResult:
                with self._lock:
                    kept = self._reads.get((cap, sql))
                if kept is None and self._incremental and self._resumed:
                    piece = self._piece_key(cap, sql)
                    kept = self._optional(piece)
                    if kept is not None:
                        with self._lock:
                            self._reads[(cap, sql)] = kept
                            self._pieces[(cap, sql)] = piece
                            self.kept += 1
                if kept is not None:
                    outcome = _outcome(kept)
                    if isinstance(outcome, QueryFailed):
                        raise outcome
                    return outcome
                if self._remaining_s() < ROUND_RESERVE_S:
                    raise RoundPaused
                try:
                    result = live(sql)
                except QueryFailed as error:
                    if not error.transient:
                        self._keep(cap, sql, error)
                    raise
                self._keep(cap, sql, result)
                return result

            def query(sql: str) -> QueryResult:
                with self._lock:
                    lock = self._read_locks.setdefault((cap, sql), threading.Lock())
                with lock:
                    return once(sql)

            return query

        return factory

    def _keep(self, cap: int | None, sql: str, outcome: QueryResult | QueryFailed) -> None:
        stored = _kept(outcome)
        piece = self._piece_key(cap, sql)
        if self._incremental:
            self._artifacts.put_json(piece, json.dumps(stored, ensure_ascii=False))
            # Append a small immutable journal entry, not the entire SQL index.
            # This separate lock orders storage writes; cached reads never acquire it.
            with self._io_lock:
                if self._journal_failed:
                    raise RuntimeError("Read journal failed; resume this round")
                try:
                    self._artifacts.put_json(
                        f"{self._key}.journal/{self._generation}/{self._cursor:012d}.json",
                        json.dumps({"cap": cap, "sql": sql, "key": piece}),
                    )
                except Exception:
                    self._journal_failed = True
                    raise
                self._cursor += 1
                with self._lock:
                    self._reads[(cap, sql)] = stored
                    self._pieces[(cap, sql)] = piece
                    self.made += 1
        else:
            with self._lock:
                self._reads[(cap, sql)] = stored
                self.made += 1
        self._flush(force=False, compatibility=not self._incremental)
