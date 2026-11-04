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
    RunReadFailed,
    SourceBusy,
    UnreadableRun,
    as_json,
    record_key,
    without_per_source,
)
from application.artifacts import ArtifactStore
from core.outside_errors import error_code

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoAnalysisRepository": ("api", "worker"),
    "move_inline_records": ("operator",),
}


class DynamoAnalysisRepository:
    """PK PROJECT#{project}, SK ANALYSIS#{run}. scanned_bytes and the per-table progress
    counts are also top-level numbers so parallel workers can ADD to them without
    rewriting the record. Every record is kept whole in `bodies` under its run's folder
    (record_key), the item holding where (`body_key`) and, as its `run`, the record's
    summary: its status, stage, version, counts and errors, without the per-source lists
    (what a release before the move reads). A record replaced is left in its folder, gone
    with its project; never deleted under a reader that read the item before the write."""

    def __init__(self, table_name: str, bodies: ArtifactStore) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._bodies = bodies

    def _stored(self, run: AnalysisRun) -> tuple[str, str]:
        """The item's `run` (the summary) and its `body_key`, the whole record written."""
        body = run.model_dump_json()
        key = record_key(run, body)
        # Written before the item, so the item never points at none.
        self._bodies.put_json(key, body)
        return without_per_source(run).model_dump_json(), key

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

    def release_source(self, run: AnalysisRun) -> None:
        self._let_go(run)

    def put(self, run: AnalysisRun) -> None:
        if run.status != "running":
            self._let_go(run)
        # scanned_bytes belongs to add_scanned: create it if missing, never overwrite it,
        # so a worker's ADD cannot be lost to a concurrent put.
        inline, body_key = self._stored(run)
        self._table.update_item(
            Key=self._key(run.project_id, run.id),
            UpdateExpression=(
                "SET #run = :run, source_id = :source, body_key = :body "
                "ADD scanned_bytes :zero, profiled_done :zero, interpreted_done :zero, "
                + ", ".join(f"scanned_{stage} :zero" for stage in SCAN_STAGES)
            ),
            ExpressionAttributeNames={"#run": "run"},
            ExpressionAttributeValues={
                ":run": inline,
                ":source": run.source_id,
                ":zero": 0,
                ":body": body_key,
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
                UpdateExpression="SET #run = :run, body_key = :body",
                ConditionExpression="contains(#run, :status) AND contains(#run, :started)",
                ExpressionAttributeNames={"#run": "run"},
                ExpressionAttributeValues={
                    ":run": inline,
                    **as_json(read, status=":status", started_at=":started"),
                    ":body": body_key,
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
        if "body_key" not in item:
            # Only a release before the move writes one (a rollback's new run, an
            # operator's old tree): moved by `knoria_ops analysis-run-bodies --apply`, not
            # read here. Its failure task writes it failed (fail_unreadable).
            raise UnreadableRun(
                run.project_id,
                run.id,
                "its item has no body_key (written by a release before records moved); "
                "move it with `knoria_ops analysis-run-bodies --apply`",
            )
        try:
            whole = AnalysisRun.model_validate_json(self._bodies.get_json(item["body_key"]))
        except Exception as error:
            # Unreadable only where the record is not there or is no record: a read that
            # failed on the way (a timeout, a throttled or refused call) says nothing of
            # the record, for the caller to try again; read as
            # unreadable, a late failure task wrote a succeeded run failed from its
            # summary (review f8e882776 No 3). Raised as RunReadFailed, asked again.
            if not (
                isinstance(error, (KeyError, ValueError))
                or error_code(error) in ("NoSuchKey", "404")
            ):
                raise RunReadFailed(
                    run.project_id, run.id, f"its record {item['body_key']}: {type(error).__name__}"
                ) from error
            raise UnreadableRun(
                run.project_id, run.id, f"its record {item['body_key']}: {type(error).__name__}"
            ) from error
        # The record is the pointer's while the item holds its summary: a release before
        # the move rewrites `run` alone (its record whole), the pointer left behind.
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

    def list(
        self, project_id: str, source_id: str, *, limit: int | None = None
    ) -> builtins.list[AnalysisRun]:
        if limit is not None and limit < 1:
            raise ValueError("Analysis list limit must be positive")
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("ANALYSIS#"),
            "FilterExpression": Attr("source_id").eq(source_id),
        }
        items: builtins.list[dict[str, Any]] = []
        while True:
            page = self._table.query(**query)
            items.extend(page["Items"])
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        if limit is not None:
            # Run IDs may be caller supplied, so their key order is not a clock.
            # Sort the small stored summaries before loading any complete S3 body.
            def newest(item: dict[str, Any]) -> tuple[datetime, str]:
                summary = AnalysisRun.model_validate_json(item["run"])
                return summary.started_at, summary.id

            items = sorted(items, key=newest, reverse=True)[:limit]
        return [self._load(item) for item in items]

    def move_inline(self, item: dict[str, Any]) -> bool:
        """The item's whole record moved to `bodies`, the item left its summary and the
        pointer: only while the item is as read (its `run`, no pointer yet), so a run
        written since is not undone. Whether it moved."""
        run = AnalysisRun.model_validate_json(item["run"])
        inline, body_key = self._stored(run)
        try:
            self._table.update_item(
                Key={"PK": item["PK"], "SK": item["SK"]},
                UpdateExpression="SET #run = :run, body_key = :body",
                ConditionExpression="#run = :read AND attribute_not_exists(body_key)",
                ExpressionAttributeNames={"#run": "run"},
                ExpressionAttributeValues={":run": inline, ":body": body_key, ":read": item["run"]},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def fail_unreadable(self, project_id: str, run_id: str, error: str) -> bool:
        """The run failed with `error`, from its item's summary (every release writes one):
        its record written whole as any run's is, so it reads failed with its cause where
        it is shown; only while the item's summary is as read and still running (one
        ended is not ended again: a succeeded run keeps its record). Its counters stay."""
        item = self._table.get_item(Key=self._key(project_id, run_id), ConsistentRead=True).get(
            "Item"
        )
        if item is None:
            return False
        summary = AnalysisRun.model_validate_json(item["run"])
        if summary.status != "running":
            return False
        failed = summary.model_copy(
            update={"status": "failed", "error": error, "finished_at": datetime.now(UTC)}
        )
        inline, body_key = self._stored(failed)
        try:
            self._table.update_item(
                Key=self._key(project_id, run_id),
                UpdateExpression="SET #run = :run, body_key = :body",
                ConditionExpression="#run = :read",
                ExpressionAttributeNames={"#run": "run"},
                ExpressionAttributeValues={":run": inline, ":body": body_key, ":read": item["run"]},
            )
        except ClientError as error_:
            if error_.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        self._let_go(failed)
        return True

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


def move_inline_records(
    table_name: str, bodies: ArtifactStore, *, apply: bool
) -> dict[str, int | bool]:
    """The one-time move of every run record written before records moved to S3 (an item
    with no `body_key`): counted, and moved when `apply` (DynamoAnalysisRepository
    .move_inline, each only while as scanned). Kept for the one case left: runs a release
    before the move writes after a rollback to it, which `_load` refuses until moved."""
    table = boto3.resource("dynamodb").Table(table_name)
    scan: dict[str, Any] = {
        "FilterExpression": Attr("SK").begins_with("ANALYSIS#") & Attr("body_key").not_exists(),
        "ConsistentRead": True,
    }
    items: builtins.list[dict[str, Any]] = []
    while True:
        page = table.scan(**scan)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    said: dict[str, int | bool] = {
        "inline": len(items),
        "bytes": sum(len(str(i["run"]).encode()) for i in items),
        "projects": len({i["PK"] for i in items}),
        "applied": apply,
    }
    if apply:
        runs = DynamoAnalysisRepository(table_name, bodies)
        moved = sum(runs.move_inline(i) for i in items)
        # A run written between the scan and its move is written in the new form already.
        said |= {"moved": moved, "written_since": len(items) - moved}
    return said
