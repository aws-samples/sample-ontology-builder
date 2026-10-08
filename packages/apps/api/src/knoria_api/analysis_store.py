"""Analysis runs: one record per run, with the scan budget spent atomically on the record."""

import builtins
import json
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from pydantic import BaseModel

from knoria_api.artifacts import ArtifactStore
from knoria_core.analysis.profile import TableProfile
from knoria_core.knowledge.definitions import PairRead
from knoria_core.knowledge.discriminator import ScopeRead
from knoria_core.knowledge.row_identity import RowIdentityRead
from knoria_core.knowledge.semantics import MovementRead

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoAnalysisRepository": ("api", "worker"),
}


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
    tables: list[TableResult] = []
    # Relationships found by the link stage, by status (join / shared_domain / failed).
    relationships: dict[str, int] = {}
    # Tables the interpret stage explained, and the metrics it proposed.
    interpreted: int = 0
    metrics: int = 0
    knowledge_version: int | None = None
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
    # Each query that measured two metrics counting one entity on two tables by day
    # (knowledge/definitions.py), from what the row identities left.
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
    started_at: datetime
    finished_at: datetime | None = None
    error: str = ""


class AnalysisRepository(Protocol):
    def put(self, run: AnalysisRun) -> None: ...
    def get(self, project_id: str, run_id: str) -> AnalysisRun | None: ...
    def list(self, project_id: str, source_id: str) -> builtins.list[AnalysisRun]: ...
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


class InMemoryAnalysisRepository:
    def __init__(self) -> None:
        self._runs: dict[tuple[str, str], AnalysisRun] = {}
        self._held: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._lock = threading.Lock()
        self._done: dict[tuple[str, str, str], set[str]] = {}

    def hold_source(self, run: AnalysisRun) -> None:
        key, now = (run.project_id, run.source_id), datetime.now(UTC)
        with self._lock:
            held = self._held.get(key)
            if held and held[0] != run.id and held[1] > now:
                raise SourceBusy(run.source_id)
            self._held[key] = (run.id, now + SOURCE_HELD_FOR)

    def _let_go(self, run: AnalysisRun) -> None:
        with self._lock:
            key = (run.project_id, run.source_id)
            if self._held.get(key, ("",))[0] == run.id:
                del self._held[key]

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

    def get(self, project_id: str, run_id: str) -> AnalysisRun | None:
        return self._runs.get((project_id, run_id))

    def list(self, project_id: str, source_id: str) -> builtins.list[AnalysisRun]:
        return [
            r for (p, _), r in self._runs.items() if p == project_id and r.source_id == source_id
        ]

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


class DynamoAnalysisRepository:
    """PK PROJECT#{project}, SK ANALYSIS#{run}. scanned_bytes and the per-table progress
    counts are also top-level numbers so parallel workers can ADD to them without
    rewriting the record."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    @staticmethod
    def _key(project_id: str, run_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"ANALYSIS#{run_id}"}

    def hold_source(self, run: AnalysisRun) -> None:
        now = datetime.now(UTC)
        try:
            self._table.put_item(
                Item={
                    "PK": f"PROJECT#{run.project_id}",
                    "SK": f"RUNLOCK#{run.source_id}",
                    "run_id": run.id,
                    "until": (now + SOURCE_HELD_FOR).isoformat(),
                },
                ConditionExpression="attribute_not_exists(SK) OR #until < :now OR run_id = :run",
                ExpressionAttributeNames={"#until": "until"},
                ExpressionAttributeValues={":now": now.isoformat(), ":run": run.id},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise SourceBusy(run.source_id) from error
            raise

    def _let_go(self, run: AnalysisRun) -> None:
        try:
            self._table.delete_item(
                Key={"PK": f"PROJECT#{run.project_id}", "SK": f"RUNLOCK#{run.source_id}"},
                ConditionExpression="run_id = :run",
                ExpressionAttributeValues={":run": run.id},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def put(self, run: AnalysisRun) -> None:
        if run.status != "running":
            self._let_go(run)
        # scanned_bytes belongs to add_scanned: create it if missing, never overwrite it,
        # so a worker's ADD cannot be lost to a concurrent put.
        self._table.update_item(
            Key=self._key(run.project_id, run.id),
            UpdateExpression=(
                "SET #run = :run, source_id = :source "
                "ADD scanned_bytes :zero, profiled_done :zero, interpreted_done :zero, "
                + ", ".join(f"scanned_{stage} :zero" for stage in SCAN_STAGES)
            ),
            ExpressionAttributeNames={"#run": "run"},
            ExpressionAttributeValues={
                ":run": run.model_dump_json(),
                ":source": run.source_id,
                ":zero": 0,
            },
        )

    def settle_overdue(self, read: AnalysisRun, settled: AnalysisRun) -> bool:
        """`settled` (a run read past its deadline, failed) kept, only while the stored run
        still is as `read` was: its status and when it began, as its JSON says them (a
        result that came late is not taken back). Whether it was kept."""
        try:
            self._table.update_item(
                Key=self._key(read.project_id, read.id),
                UpdateExpression="SET #run = :run",
                ConditionExpression="contains(#run, :status) AND contains(#run, :started)",
                ExpressionAttributeNames={"#run": "run"},
                ExpressionAttributeValues={
                    ":run": settled.model_dump_json(),
                    **as_json(read, status=":status", started_at=":started"),
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        self._let_go(settled)
        return True

    def _load(self, item: dict[str, Any]) -> AnalysisRun:
        run = AnalysisRun.model_validate_json(item["run"])
        return run.model_copy(
            update={
                **{
                    name: int(item.get(name, 0))
                    for name in ("scanned_bytes", "profiled_done", "interpreted_done")
                },
                "scanned_by_stage": {
                    stage: int(item[f"scanned_{stage}"])
                    for stage in SCAN_STAGES
                    if f"scanned_{stage}" in item
                },
            }
        )

    def get(self, project_id: str, run_id: str) -> AnalysisRun | None:
        item = self._table.get_item(Key=self._key(project_id, run_id), ConsistentRead=True).get(
            "Item"
        )
        return self._load(item) if item else None

    def list(self, project_id: str, source_id: str) -> builtins.list[AnalysisRun]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("ANALYSIS#"),
            "FilterExpression": Attr("source_id").eq(source_id),
        }
        runs: builtins.list[AnalysisRun] = []
        while True:
            page = self._table.query(**query)
            runs += [self._load(i) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return runs
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def add_scanned(self, project_id: str, run_id: str, scanned: int, stage: str = "") -> int:
        response = self._table.update_item(
            Key=self._key(project_id, run_id),
            UpdateExpression="ADD scanned_bytes :n" + (f", scanned_{stage} :n" if stage else ""),
            ExpressionAttributeValues={":n": scanned},
            ReturnValues="UPDATED_NEW",
        )
        return int(response["Attributes"]["scanned_bytes"])

    def add_progress(self, project_id: str, run_id: str, stage: str, table: str) -> None:
        # The count and the tables counted move together, only for a table not counted
        # yet: `{stage}_tables` is beside the count, which every release reads as before.
        try:
            self._table.update_item(
                Key=self._key(project_id, run_id),
                UpdateExpression=f"ADD {stage}_done :one, {stage}_tables :table",
                ConditionExpression=f"NOT contains({stage}_tables, :id)",
                ExpressionAttributeValues={":one": 1, ":table": {table}, ":id": table},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise


def as_json(record: BaseModel, **fields: str) -> dict[str, str]:
    """Each field of `record` as its stored JSON writes it (`"status":"running"`), by the
    placeholder it is given: what a condition finds with contains() in that JSON."""
    said = record.model_dump(mode="json")
    return {
        placeholder: f'"{name}":{json.dumps(said[name], separators=(",", ":"))}'
        for name, placeholder in fields.items()
    }
