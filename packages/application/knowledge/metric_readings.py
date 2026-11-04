"""Each successful analysis's reading of a metric, kept beside the knowledge, not in it.

A knowledge version means the knowledge changed. An analysis that reads every metric as
published changes nothing, yet its reading of each is evidence: the first of the two in a
row a different definition needs before it is proposed (core.knowledge.merge.merge_source),
and the proof that an analysis-only review case was replaced (analysis_review). So the
readings are registry rows, one per source, table and metric, the table named by its
database and name (an identifier migration does not move them). A row holds the metric's
newest readings, each with the run that read it and the knowledge version it was read
against or published as. Only readings of the active version's lineage are evidence: a
held, discarded or superseded candidate's are none, as its snapshot was none.

A run's readings are staged when its version is written (an artifact, and the source's
head row saying the run is recording them) and written by a resumable step after it
(analysis._after_publish). While the head still says a run of the lineage is recording,
its readings may be partly written: the next run starts every reading of the source
again, so a different definition is never proposed over a reading that was lost. Each
run that finishes writing advances the project's readings epoch, which tells the review
lifecycle its finished reconciliation has new evidence to read (review_lifecycle).

Rows written by a release before this one are none; a release before it reads none of
these rows, and a stored knowledge snapshot that held a reading inline is read as any
other, the field kept and ignored (core.knowledge.model.Persisted).
"""

import json
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any

from application.artifacts import ArtifactStore
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository, Row
from core.knowledge.model import STORED, KnowledgeSnapshot, MetricAnalysisObservation
from core.knowledge.proposal_identity import fingerprint

PREFIX = "METRIC_READING#"
HEAD = "METRIC_READING_HEAD#"
EPOCH = "METRIC_READING_EPOCH"
# Newest first. More than one, so a candidate's reading beside the lineage's newest
# leaves that one to read; few, as only the newest of the lineage is evidence.
KEPT = 4
# A registry transaction's rows; an unguarded write needs no room for a version check.
CHUNK = 25
WRITE_TRIES = 3
# What a page of a source's rows may hold: a source's metrics read in a few queries.
PAGE = 500
# Rows are written while this much of the invocation is left; the rest next round.
RESERVE_S = 30.0

# A metric as a reading names it: its table's database and name, and its own name.
Locator = tuple[str, str, str]


class MetricReading(MetricAnalysisObservation):
    """A reading as kept: the version it was read against, or published as."""

    knowledge_version: int


def locators(snapshot: KnowledgeSnapshot | None, source_id: str) -> dict[str, Locator]:
    """The source's metrics of `snapshot`, by id, as their readings are kept."""
    if snapshot is None:
        return {}
    tables = {table.id: table for table in snapshot.tables if table.source_id == source_id}
    return {
        metric.id: (table.database, table.name, metric.name)
        for metric in snapshot.metrics
        if (table := tables.get(metric.table)) is not None
    }


def _source(source_id: str) -> str:
    return fingerprint([source_id])


def row_key(source_id: str, locator: Locator) -> str:
    return f"{PREFIX}{_source(source_id)}#{fingerprint(list(locator))}"


def head_key(source_id: str) -> str:
    return HEAD + _source(source_id)


def epoch(records: ExpansionRepository, project: str) -> int:
    """How many runs have finished writing readings in the project: 0 before any."""
    row = records.get(project, EPOCH)
    return row.revision if row is not None else 0


def _readings(row: Row | None) -> list[MetricReading]:
    if row is None:
        return []
    return [
        MetricReading.model_validate(item, context=STORED) for item in row.data.get("readings", [])
    ]


@dataclass(frozen=True)
class SourceReadings:
    """A source's readings as kept, and its head row (None: no run recording)."""

    rows: dict[Locator, list[MetricReading]]
    head: dict[str, Any] | None

    def newest(self, lineage: Collection[int]) -> dict[Locator, MetricReading]:
        """Each metric's newest reading of the `lineage` versions."""
        found = {}
        for locator, readings in self.rows.items():
            reading = next((r for r in readings if r.knowledge_version in lineage), None)
            if reading is not None:
                found[locator] = reading
        return found

    def runs(self) -> frozenset[str]:
        """Every run a reading names, of any version: none of them reads anew."""
        return frozenset(
            run
            for readings in self.rows.values()
            for reading in readings
            for run in (reading.run_id, *reading.confirmations)
        )

    def complete(self, lineage: Collection[int], run_id: str) -> bool:
        """Whether every reading the lineage's last recording run made was written."""
        head = self.head
        return (
            head is None
            or head["run"] == run_id
            or head["version"] not in lineage
            or head["state"] == "recorded"
        )

    def read_by(self, run_id: str, version: int) -> set[Locator]:
        """The metrics `run_id` read against (or published as) `version`."""
        return {
            locator
            for locator, readings in self.rows.items()
            if any(r.run_id == run_id and r.knowledge_version == version for r in readings)
        }


@dataclass(frozen=True)
class MetricReadings:
    records: ExpansionRepository

    def _rows(self, project: str, source_id: str) -> dict[str, Row]:
        prefix = f"{PREFIX}{_source(source_id)}#"
        rows: dict[str, Row] = {}
        after = ""
        while True:
            page, following = self.records.page(project, prefix, PAGE, after)
            rows |= {row.key: row for row in page}
            if following is None:
                return rows
            after = following

    def of_source(self, project: str, source_id: str) -> SourceReadings:
        head = self.records.get(project, head_key(source_id))
        return SourceReadings(
            {
                (row.data["database"], row.data["table"], row.data["metric"]): _readings(row)
                for row in self._rows(project, source_id).values()
            },
            head.data if head is not None else None,
        )

    def of_metric(
        self, project: str, source_id: str, locator: Locator
    ) -> tuple[str, list[MetricReading]] | None:
        """The metric's row key and its readings, newest first; None: never read."""
        key = row_key(source_id, locator)
        row = self.records.get(project, key)
        return (key, _readings(row)) if row is not None else None

    def stage(
        self,
        artifacts: ArtifactStore,
        key: str,
        project: str,
        source_id: str,
        run_id: str,
        version: int,
        readings: dict[Locator, MetricAnalysisObservation],
        *,
        retried: bool,
    ) -> str | None:
        """The run's readings kept at `key` for record(), and the source's head saying
        the run is recording them; None when it has nothing to record."""
        if not readings and not retried:
            return None
        artifacts.put_json(
            key,
            json.dumps(
                {
                    "project": project,
                    "source_id": source_id,
                    "run_id": run_id,
                    "knowledge_version": version,
                    "readings": [
                        {
                            "locator": list(locator),
                            "reading": observation.model_dump(mode="json"),
                        }
                        for locator, observation in sorted(readings.items())
                    ],
                },
                ensure_ascii=False,
            ),
        )
        # A retried run read nothing anew and may have lost its first readings: its head
        # stays incomplete, so the next run reads every metric of the source again.
        self._put_head(
            project,
            source_id,
            {
                "run": run_id,
                "version": version,
                "state": "incomplete" if retried else "recording",
                "readings_key": key,
            },
        )
        return key

    def _put_head(self, project: str, source_id: str, body: dict[str, Any]) -> None:
        key = head_key(source_id)
        for attempt in range(WRITE_TRIES):
            row = self.records.get(project, key)
            try:
                self.records.transact(project, {key: row.revision if row else None}, {key: body})
                return
            except ExpansionConflict:
                if attempt + 1 == WRITE_TRIES:
                    raise

    def record(
        self,
        artifacts: ArtifactStore,
        key: str,
        remaining_s: Callable[[], float] = lambda: float("inf"),
    ) -> int:
        """The readings staged at `key` written, how many were left for want of time
        (0: all, the head recorded and the epoch advanced). Writing them again writes
        each once: a run's reading replaces its own."""
        staged = json.loads(artifacts.get_json(key))
        project, source_id = staged["project"], staged["source_id"]
        run_id, version = staged["run_id"], staged["knowledge_version"]
        rows = self._rows(project, source_id)
        pending: list[tuple[str, Locator, MetricReading]] = []
        for item in staged["readings"]:
            database, table, metric = item["locator"]
            locator: Locator = (database, table, metric)
            reading = MetricReading.model_validate(
                {**item["reading"], "knowledge_version": version}, context=STORED
            )
            row = row_key(source_id, locator)
            # A resumed write skips the rows it already wrote.
            if _readings(rows.get(row))[:1] != [reading]:
                pending.append((row, locator, reading))
        for start in range(0, len(pending), CHUNK):
            if remaining_s() < RESERVE_S:
                return len(pending) - start
            self._write(project, source_id, pending[start : start + CHUNK], rows)
        self._recorded(project, source_id, run_id, version)
        return 0

    def _write(
        self,
        project: str,
        source_id: str,
        chunk: list[tuple[str, Locator, MetricReading]],
        rows: dict[str, Row],
    ) -> None:
        for attempt in range(WRITE_TRIES):
            expected = {key: rows[key].revision if key in rows else None for key, _, _ in chunk}
            puts = {
                key: {
                    "source_id": source_id,
                    "database": locator[0],
                    "table": locator[1],
                    "metric": locator[2],
                    "readings": [
                        item.model_dump(mode="json")
                        for item in _kept(reading, _readings(rows.get(key)))
                    ],
                }
                for key, locator, reading in chunk
            }
            try:
                self.records.transact(project, expected, puts)
            except ExpansionConflict:
                # Another run wrote one of these rows meanwhile: read them again.
                if attempt + 1 == WRITE_TRIES:
                    raise
                for key, _, _ in chunk:
                    row = self.records.get(project, key)
                    if row is None:
                        rows.pop(key, None)
                    else:
                        rows[key] = row
                continue
            for key, body in puts.items():
                rows[key] = Row(key, (expected[key] or 0) + 1, body)
            return

    def _recorded(self, project: str, source_id: str, run_id: str, version: int) -> None:
        key = head_key(source_id)
        for attempt in range(WRITE_TRIES):
            head = self.records.get(project, key)
            mark = self.records.get(project, EPOCH)
            expected: dict[str, int | None] = {EPOCH: mark.revision if mark else None}
            puts: dict[str, dict[str, Any]] = {EPOCH: {"run": run_id, "source": _source(source_id)}}
            # Only the run's own head turns recorded: a later run's stays as it says.
            if (
                head is not None
                and head.data["run"] == run_id
                and head.data["version"] == version
                and head.data["state"] == "recording"
            ):
                expected[key] = head.revision
                puts[key] = {**head.data, "state": "recorded"}
            try:
                self.records.transact(project, expected, puts)
                return
            except ExpansionConflict:
                if attempt + 1 == WRITE_TRIES:
                    raise


def _kept(reading: MetricReading, readings: Iterable[MetricReading]) -> list[MetricReading]:
    """`reading` first, then the others but its run's own, KEPT in all."""
    return [reading, *(r for r in readings if r.run_id != reading.run_id)][:KEPT]
