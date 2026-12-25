"""Analysis runs: one record per run, with the scan budget spent atomically on the record."""

import builtins
import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.source_epoch import SourceEpoch
from core.analysis.profile import TableProfile
from core.knowledge.definitions import PairRead
from core.knowledge.discriminator import ScopeRead
from core.knowledge.row_identity import RowIdentityRead
from core.knowledge.same_rows import SameRowsRead
from core.knowledge.semantics import MovementRead

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


RunStatus = Literal["running", "succeeded", "failed"]
TableStatus = Literal["profiled", "partial", "skipped_budget", "failed"]


class TableResult(BaseModel):
    database: str
    table: str
    status: TableStatus
    scanned_bytes: int
    error: str = ""


# The stages whose queries scan: each keeps its own count beside the run's total.
SCAN_STAGES = ("profile", "link", "publish", "semantics")
IDENTIFIER_ANALYSIS_FENCE = 1


class AnalysisRun(BaseModel):
    id: str
    project_id: str
    source_id: str
    catalog_key: str
    status: RunStatus
    stage: str
    budget_bytes: int
    scanned_bytes: int = 0
    # The same bytes by the stage that scanned them (SCAN_STAGES).
    scanned_by_stage: dict[str, int] = {}
    table_count: int
    # Tables done so far in the stages that run per table, counted as each one ends.
    profiled_done: int = 0
    interpreted_done: int = 0
    # Per-table workers keep these IDs alongside the counters, before finalize fills tables.
    # None means an older run did not record IDs for that stage.
    profiled_tables: list[str] | None = None
    interpreted_tables: list[str] | None = None
    tables: list[TableResult] = []
    # Relationships found by the link stage, by status (join / shared_domain / failed).
    relationships: dict[str, int] = {}
    # Tables the interpret stage explained, and the metrics it proposed.
    interpreted: int = 0
    metrics: int = 0
    knowledge_version: int | None = None
    # The publication's actual outcome, rather than the requested candidate flag.
    # The progress API also checks the live version (it may have been promoted since).
    knowledge_status: str | None = None
    # People's edits the re-analysis could not apply again (their table or metric is
    # gone), each with why: kept for them to see, not dropped.
    skipped_edits: list[str] = []
    # What of its tables the engine turned away, by kind (metrics, key, unique_sets,
    # partition_lag, exclusions): held from the previous version, counted again at the
    # next analysis (verify.carry_unverified).
    unverified: dict[str, int] = {}
    # Tables whose profile or interpretation failed this run, each with why: what the
    # active version knew of them was kept as it was (merge.replace_source's held).
    failed_tables: dict[str, str] = {}
    # Tables read in part for the data's own cause (analysis.publish), each with why.
    partial_tables: dict[str, str] = {}
    # Why the version was published as a candidate though no run asked it (a first
    # version with a table not read: analysis.first_version_incomplete); "" when not.
    held_candidate: str = ""
    # Each movement query that measured metrics' time semantics: its bound, what it
    # scanned, and why a table's stay unknown (semantics.over_budget, semantics.failed).
    semantics: list[MovementRead] = []
    # Each containment query that measured which code a family member's rows are of
    # (knowledge/discriminator.py), from what the time semantics left of their share.
    scopes: list[ScopeRead] = []
    # Each query that measured who a table's rows are where an identifier is empty by
    # group (knowledge/row_identity.py), from what the scope values left.
    row_identities: list[RowIdentityRead] = []
    # Each two tables whose several relationships were followed row by row, to tell those that
    # reach one row (knowledge/same_rows.py), or why they were not: from a share of what the
    # row identities left (SAME_ROWS_SHARE).
    same_rows: list[SameRowsRead] = []
    # Each query that measured two metrics counting one entity on two tables by day
    # (knowledge/definitions.py), from what they left.
    definition_pairs: list[PairRead] = []
    # What that measurement may scan (semantics_budget_share of budget_bytes); what it
    # scanned is scanned_by_stage["semantics"].
    semantics_budget_bytes: int | None = None
    # Groups of table ids sharing one label in the version published (knowledge.labels):
    # nothing structural told them apart, or another source's table has it.
    label_collisions: list[list[str]] = []
    # Each label the model gave that names nothing (labels.a_name), coded, by where: the
    # knowledge holds its description or its derived name instead (assemble.label_notes).
    label_notes: list[str] = []
    # Its knowledge is published as a candidate, not made active (knowledge_store).
    candidate: bool = False
    # None: not pinned yet; "": explicitly no context; otherwise an immutable revision.
    context_revision: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    error: str = ""


# What of a run grows with its source (its tables, the queries its measurements ran):
# the lists a record too large for its store's item keeps elsewhere, its counts and
# status kept on the item (DynamoAnalysisRepository).
PER_SOURCE_FIELDS = (
    "tables",
    "semantics",
    "scopes",
    "row_identities",
    "same_rows",
    "definition_pairs",
    "label_collisions",
    "label_notes",
    "skipped_edits",
    "failed_tables",
    "partial_tables",
)


def without_per_source(run: AnalysisRun) -> AnalysisRun:
    """`run` with its counts, status and version but none of PER_SOURCE_FIELDS."""
    return run.model_copy(update={name: type(getattr(run, name))() for name in PER_SOURCE_FIELDS})


def record_key(run: AnalysisRun, body: str) -> str:
    """Where a run's whole record is kept beside its item, named by its content: two
    writes of one run never point at each other's object."""
    digest = hashlib.sha256(body.encode()).hexdigest()[:16]
    return f"{run_prefix(run)}/records/{digest}.json"


class AnalysisRepository(Protocol):
    def put(self, run: AnalysisRun) -> None: ...
    def get(self, project_id: str, run_id: str) -> AnalysisRun | None: ...
    def list(
        self, project_id: str, source_id: str, *, limit: int | None = None
    ) -> builtins.list[AnalysisRun]:
        """All source runs, or at most `limit` newest by (started_at, id), kept whole."""

    def add_scanned(self, project_id: str, run_id: str, scanned: int, stage: str = "") -> int:
        """Atomically add to the run's scanned bytes (and its stage's, one of
        SCAN_STAGES); returns the new total."""

    def add_progress(self, project_id: str, run_id: str, stage: str, table: str) -> None:
        """Count `table` done in a per-table stage ("profiled" or "interpreted"), once: a
        table the state machine asks again (a retry, a Map item run twice) is not one more."""

    def hold_source(self, run: AnalysisRun) -> None:
        """The run's source held for it, or SourceBusy while another run holds it: taken
        before the run is written, so two starts at once are one run. A run written ended
        lets it go; one whose end never came, after SOURCE_HELD_FOR."""

    def release_source(self, run: AnalysisRun) -> None:
        """Release only this owner's source reservation, without changing an analysis."""

    def fail_unreadable(self, project_id: str, run_id: str, error: str) -> bool:
        """A run whose record cannot be read (UnreadableRun) written failed with `error`,
        from its item's summary alone, its source let go: only while the item is as read
        and the run still running. Whether it was written (False: no such run, one
        written since, or one already ended, whose record stays as it ended)."""


def profile_key(run: AnalysisRun, database: str, table: str) -> str:
    return profile_path(run.project_id, run.source_id, run.id, database, table)


def profile_path(project_id: str, source_id: str, run_id: str, database: str, table: str) -> str:
    return (
        f"projects/{project_id}/sources/{source_id}/analyses/{run_id}"
        f"/profiles/{database}.{table}.json"
    )


def run_prefix(run: AnalysisRun) -> str:
    return f"projects/{run.project_id}/sources/{run.source_id}/analyses/{run.id}"


def interpretation_key(run: AnalysisRun, database: str, table: str) -> str:
    return f"{run_prefix(run)}/interpretations/{database}.{table}.json"


def relationships_key(run: AnalysisRun) -> str:
    return relationships_path(run.project_id, run.source_id, run.id)


def references_key(run: AnalysisRun) -> str:
    """What the run's publish read its columns to refer to (knowledge/reference_readings.py)."""
    return f"{run_prefix(run)}/references.json"


def relationships_path(project_id: str, source_id: str, run_id: str) -> str:
    return f"projects/{project_id}/sources/{source_id}/analyses/{run_id}/relationships.json"


def measured_relationships(
    store: ArtifactStore, project_id: str, sources: set[str], runs: list[str]
) -> list[dict[str, Any]]:
    """What the newest of `runs` (a knowledge version's analysis runs, oldest first) that
    analysed each of `sources` measured of every pair of tables it linked."""
    found: list[dict[str, Any]] = []
    for source_id in sorted(sources):
        for run_id in reversed(runs):
            try:
                linked = json.loads(
                    store.get_json(relationships_path(project_id, source_id, run_id))
                )
            except Exception:  # another source's run, or one that never linked
                continue
            found += linked.get("relationships", [])
            break
    return found


def save_profile(store: ArtifactStore, run: AnalysisRun, profile: TableProfile) -> None:
    store.put_json(profile_key(run, profile.database, profile.table), profile.model_dump_json())


# How long a source is held for its run, when the run's end never came to let it go: as
# long as the run could live (deadlines.PIPELINE_DEADLINE, the same; a test holds them so).
SOURCE_HELD_FOR = timedelta(hours=2, minutes=10)


class SourceBusy(Exception):
    """The source is held for another run."""


class UnreadableRun(ValueError):
    """A run whose whole record cannot be read: its item holds no `body_key` (written by a
    release before records moved, never read here), or its record is not there or is no
    record (a read that failed on the way, a timeout or a throttled call, is not this). Every
    stage fails on it, the failure task too; that task writes it failed from the item's
    summary (AnalysisRepository.fail_unreadable), so the run ends with its cause, not
    "running" until its deadline with none."""

    def __init__(self, project_id: str, run_id: str, why: str) -> None:
        super().__init__(f"analysis run {run_id} cannot be read: {why}")
        self.project_id = project_id
        self.run_id = run_id


class RunReadFailed(RuntimeError):
    """A run's record not read this time: the read failed on the way (a timeout, a
    throttled call), which says nothing of the record, so it is no UnreadableRun and
    nothing is written of it. The state machine's failure task asks again on it
    (infra app-stack, RecordFailure); a stage failing on it fails as on any error."""

    def __init__(self, project_id: str, run_id: str, why: str) -> None:
        super().__init__(f"analysis run {run_id} not read this time: {why}")
        self.project_id = project_id
        self.run_id = run_id


class InMemoryAnalysisRepository:
    def __init__(self) -> None:
        self.source_epoch = SourceEpoch()
        self._runs: dict[tuple[str, str], AnalysisRun] = {}
        self._held: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._lock = threading.Lock()
        self._done: dict[tuple[str, str, str], set[str]] = {}

    def hold_source(self, run: AnalysisRun) -> None:
        key, now = (run.project_id, run.source_id), datetime.now(UTC)
        with self.source_epoch.lock, self._lock:
            held = self._held.get(key)
            if held and held[0] == run.id and held[1] > now:
                return
            if held and held[0] != run.id and held[1] > now:
                raise SourceBusy(run.source_id)
            self._held[key] = (run.id, now + SOURCE_HELD_FOR)
            self.source_epoch.advance(run.project_id)

    def _let_go(self, run: AnalysisRun) -> None:
        with self._lock:
            key = (run.project_id, run.source_id)
            if self._held.get(key, ("",))[0] == run.id:
                del self._held[key]

    def release_source(self, run: AnalysisRun) -> None:
        self._let_go(run)

    def put(self, run: AnalysisRun) -> None:
        if run.status != "running":
            self._let_go(run)
        # Like the Dynamo table: counters belong to add_scanned/add_progress, not to put.
        existing = self._runs.get((run.project_id, run.id))
        if existing:
            run = run.model_copy(
                update={
                    name: getattr(existing, name)
                    for name in (
                        "scanned_bytes",
                        "scanned_by_stage",
                        "profiled_done",
                        "interpreted_done",
                        "profiled_tables",
                        "interpreted_tables",
                    )
                }
            )
        self._runs[(run.project_id, run.id)] = run

    def settle_overdue(self, read: AnalysisRun, settled: AnalysisRun) -> bool:
        now = self._runs.get((read.project_id, read.id))
        if now is None or (now.status, now.started_at) != (read.status, read.started_at):
            return False
        self.put(settled)
        return True

    def fail_unreadable(self, project_id: str, run_id: str, error: str) -> bool:
        # Every record here is readable: as a run failed with its error.
        run = self._runs.get((project_id, run_id))
        if run is None or run.status != "running":
            return False
        self.put(
            run.model_copy(
                update={"status": "failed", "error": error, "finished_at": datetime.now(UTC)}
            )
        )
        return True

    def get(self, project_id: str, run_id: str) -> AnalysisRun | None:
        return self._runs.get((project_id, run_id))

    def list(
        self, project_id: str, source_id: str, *, limit: int | None = None
    ) -> builtins.list[AnalysisRun]:
        if limit is not None and limit < 1:
            raise ValueError("Analysis list limit must be positive")
        found = [
            r for (p, _), r in self._runs.items() if p == project_id and r.source_id == source_id
        ]
        return (
            found
            if limit is None
            else sorted(found, key=lambda run: (run.started_at, run.id), reverse=True)[:limit]
        )

    def add_scanned(self, project_id: str, run_id: str, scanned: int, stage: str = "") -> int:
        run = self._runs[(project_id, run_id)]
        run.scanned_bytes += scanned
        if stage:
            run.scanned_by_stage = {
                **run.scanned_by_stage,
                stage: run.scanned_by_stage.get(stage, 0) + scanned,
            }
        return run.scanned_bytes

    def add_progress(self, project_id: str, run_id: str, stage: str, table: str) -> None:
        done = self._done.setdefault((project_id, run_id, stage), set())
        if table in done:
            return
        done.add(table)
        run = self._runs[(project_id, run_id)]
        setattr(run, f"{stage}_done", getattr(run, f"{stage}_done") + 1)
        setattr(run, f"{stage}_tables", sorted(done))


def as_json(record: BaseModel, **fields: str) -> dict[str, str]:
    """Each field of `record` as its stored JSON writes it (`"status":"running"`), by the
    placeholder it is given: what a condition finds with contains() in that JSON."""
    said = record.model_dump(mode="json")
    return {
        placeholder: f'"{name}":{json.dumps(said[name], separators=(",", ":"))}'
        for name, placeholder in fields.items()
    }
