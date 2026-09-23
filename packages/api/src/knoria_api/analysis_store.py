"""Analysis runs: one record per run, with the scan budget spent atomically on the record."""

from datetime import datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel

from knoria_api.artifacts import ArtifactStore
from knoria_core.analysis.profile import TableProfile

RunStatus = Literal["running", "succeeded", "failed"]
TableStatus = Literal["profiled", "partial", "skipped_budget", "failed"]


class TableResult(BaseModel):
    database: str
    table: str
    status: TableStatus
    scanned_bytes: int
    error: str = ""


class AnalysisRun(BaseModel):
    id: str
    project_id: str
    source_id: str
    catalog_key: str
    status: RunStatus
    stage: str
    budget_bytes: int
    scanned_bytes: int = 0
    table_count: int
    tables: list[TableResult] = []
    # Relationships found by the link stage, by status (join / shared_domain / failed).
    relationships: dict[str, int] = {}
    # Tables the interpret stage explained, and the metrics it proposed.
    interpreted: int = 0
    metrics: int = 0
    knowledge_version: int | None = None
    started_at: datetime
    finished_at: datetime | None = None
    error: str = ""


class AnalysisRepository(Protocol):
    def put(self, run: AnalysisRun) -> None: ...
    def get(self, project_id: str, run_id: str) -> AnalysisRun | None: ...
    def list(self, project_id: str, source_id: str) -> list[AnalysisRun]: ...
    def add_scanned(self, project_id: str, run_id: str, scanned: int) -> int:
        """Atomically add to the run's scanned bytes; returns the new total."""


def profile_key(run: AnalysisRun, database: str, table: str) -> str:
    return (
        f"projects/{run.project_id}/sources/{run.source_id}/analyses/{run.id}"
        f"/profiles/{database}.{table}.json"
    )


def run_prefix(run: AnalysisRun) -> str:
    return f"projects/{run.project_id}/sources/{run.source_id}/analyses/{run.id}"


def interpretation_key(run: AnalysisRun, database: str, table: str) -> str:
    return f"{run_prefix(run)}/interpretations/{database}.{table}.json"


def relationships_key(run: AnalysisRun) -> str:
    return f"{run_prefix(run)}/relationships.json"


def save_profile(store: ArtifactStore, run: AnalysisRun, profile: TableProfile) -> None:
    store.put_json(profile_key(run, profile.database, profile.table), profile.model_dump_json())


class InMemoryAnalysisRepository:
    def __init__(self) -> None:
        self._runs: dict[tuple[str, str], AnalysisRun] = {}

    def put(self, run: AnalysisRun) -> None:
        self._runs[(run.project_id, run.id)] = run

    def get(self, project_id: str, run_id: str) -> AnalysisRun | None:
        return self._runs.get((project_id, run_id))

    def list(self, project_id: str, source_id: str) -> list[AnalysisRun]:
        return [
            r for (p, _), r in self._runs.items() if p == project_id and r.source_id == source_id
        ]

    def add_scanned(self, project_id: str, run_id: str, scanned: int) -> int:
        run = self._runs[(project_id, run_id)]
        run.scanned_bytes += scanned
        return run.scanned_bytes


class DynamoAnalysisRepository:
    """PK PROJECT#{project}, SK ANALYSIS#{run}. scanned_bytes is also a top-level number
    so parallel workers can ADD to it without rewriting the record."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    @staticmethod
    def _key(project_id: str, run_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"ANALYSIS#{run_id}"}

    def put(self, run: AnalysisRun) -> None:
        # scanned_bytes belongs to add_scanned: create it if missing, never overwrite it,
        # so a worker's ADD cannot be lost to a concurrent put.
        self._table.update_item(
            Key=self._key(run.project_id, run.id),
            UpdateExpression="SET #run = :run, source_id = :source ADD scanned_bytes :zero",
            ExpressionAttributeNames={"#run": "run"},
            ExpressionAttributeValues={
                ":run": run.model_dump_json(),
                ":source": run.source_id,
                ":zero": 0,
            },
        )

    def _load(self, item: dict[str, Any]) -> AnalysisRun:
        run = AnalysisRun.model_validate_json(item["run"])
        return run.model_copy(update={"scanned_bytes": int(item["scanned_bytes"])})

    def get(self, project_id: str, run_id: str) -> AnalysisRun | None:
        item = self._table.get_item(Key=self._key(project_id, run_id)).get("Item")
        return self._load(item) if item else None

    def list(self, project_id: str, source_id: str) -> list[AnalysisRun]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("ANALYSIS#"),
            "FilterExpression": Attr("source_id").eq(source_id),
        }
        runs: list[AnalysisRun] = []
        while True:
            page = self._table.query(**query)
            runs += [self._load(i) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return runs
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def add_scanned(self, project_id: str, run_id: str, scanned: int) -> int:
        response = self._table.update_item(
            Key=self._key(project_id, run_id),
            UpdateExpression="ADD scanned_bytes :n",
            ExpressionAttributeValues={":n": scanned},
            ReturnValues="UPDATED_NEW",
        )
        return int(response["Attributes"]["scanned_bytes"])
