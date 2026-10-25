"""Analysis runs in DynamoDB: the AnalysisRepository of application.analysis.analysis_store."""

import builtins
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import advance, conflicted

# Its SOURCE_HELD_FOR is read when a source is held: the rule is application's.
from application.analysis import analysis_store as analysis_rules
from application.analysis.analysis_store import (
    SCAN_STAGES,
    AnalysisRun,
    SourceBusy,
    as_json,
    record_key,
    without_per_source,
)
from application.artifacts import ArtifactStore

# A record over this many bytes is kept whole in the artifact store, the item holding
# where (`body_key`) and, as its `run`, the record without its per-source lists: within
# DynamoDB's 400 KB item with the item's other attributes (its tables' progress sets).
INLINE_MOST = 300_000

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoAnalysisRepository": ("api", "worker"),
}


class DynamoAnalysisRepository:
    """PK PROJECT#{project}, SK ANALYSIS#{run}. scanned_bytes and the per-table progress
    counts are also top-level numbers so parallel workers can ADD to them without
    rewriting the record. A record over INLINE_MOST is kept whole in `bodies` under its
    run's folder (record_key), the item's `run` its counts and status without the
    per-source lists: what a release before the move reads, every reader since reads the
    whole. A record replaced is left in its folder, gone with its project; never deleted
    under a reader that read the item before the write."""

    def __init__(self, table_name: str, bodies: ArtifactStore) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._bodies = bodies

    def _stored(self, run: AnalysisRun) -> tuple[str, str]:
        """The item's `run` and its `body_key` ("" when the record is the item's)."""
        body = run.model_dump_json()
        if len(body.encode()) <= INLINE_MOST:
            return body, ""
        key = record_key(run, body)
        # Written before the item, so the item never points at none.
        self._bodies.put_json(key, body)
        inline = without_per_source(run).model_dump_json()
        if len(inline.encode()) > INLINE_MOST:
            raise ValueError("An analysis record's counts alone are over its item's size")
        return inline, key

    @staticmethod
    def _key(project_id: str, run_id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"ANALYSIS#{run_id}"}

    def hold_source(self, run: AnalysisRun) -> None:
        now = datetime.now(UTC)
        key = {"PK": f"PROJECT#{run.project_id}", "SK": f"RUNLOCK#{run.source_id}"}

        def already_held() -> bool:
            held = self._table.get_item(Key=key, ConsistentRead=True).get("Item", {})
            return bool(held.get("run_id") == run.id and held.get("until", "") > now.isoformat())

        if already_held():
            return
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    advance(self._table.name, run.project_id),
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **key,
                                "run_id": run.id,
                                "until": (now + analysis_rules.SOURCE_HELD_FOR).isoformat(),
                            },
                            "ConditionExpression": "attribute_not_exists(SK) OR #until < :now",
                            "ExpressionAttributeNames": {"#until": "until"},
                            "ExpressionAttributeValues": {":now": now.isoformat()},
                        }
                    },
                ]
            )
        except ClientError as error:
            if conflicted(error):
                if already_held():
                    return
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
        inline, body_key = self._stored(run)
        self._table.update_item(
            Key=self._key(run.project_id, run.id),
            UpdateExpression=(
                "SET #run = :run, source_id = :source"
                + (", body_key = :body " if body_key else " ")
                + "ADD scanned_bytes :zero, profiled_done :zero, interpreted_done :zero, "
                + ", ".join(f"scanned_{stage} :zero" for stage in SCAN_STAGES)
                + ("" if body_key else " REMOVE body_key")
            ),
            ExpressionAttributeNames={"#run": "run"},
            ExpressionAttributeValues={
                ":run": inline,
                ":source": run.source_id,
                ":zero": 0,
                **({":body": body_key} if body_key else {}),
            },
        )

    def settle_overdue(self, read: AnalysisRun, settled: AnalysisRun) -> bool:
        """`settled` (a run read past its deadline, failed) kept, only while the stored run
        still is as `read` was: its status and when it began, as its JSON says them (a
        result that came late is not taken back). Whether it was kept."""
        inline, body_key = self._stored(settled)
        try:
            self._table.update_item(
                Key=self._key(read.project_id, read.id),
                UpdateExpression="SET #run = :run"
                + (", body_key = :body" if body_key else " REMOVE body_key"),
                ConditionExpression="contains(#run, :status) AND contains(#run, :started)",
                ExpressionAttributeNames={"#run": "run"},
                ExpressionAttributeValues={
                    ":run": inline,
                    **as_json(read, status=":status", started_at=":started"),
                    **({":body": body_key} if body_key else {}),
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
        if item.get("body_key"):
            whole = AnalysisRun.model_validate_json(self._bodies.get_json(item["body_key"]))
            # The whole record is the item's only while the item's counts are its own: a
            # release before the move rewrites `run` alone, its pointer left behind.
            if without_per_source(whole) == run:
                run = whole
        return run.model_copy(
            update={
                **{
                    name: int(item.get(name, 0))
                    for name in ("scanned_bytes", "profiled_done", "interpreted_done")
                },
                **{
                    name: sorted(item[name]) if name in item else getattr(run, name)
                    for name in ("profiled_tables", "interpreted_tables")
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
