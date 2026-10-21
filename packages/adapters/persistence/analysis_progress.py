"""Progress under a distinct prefix; old analysis/source readers never see these items."""

from datetime import UTC, datetime
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.analysis.progress import (
    PHASES,
    RANK,
    AnalysisStepProgress,
    Phase,
    State,
    Unit,
    UnitState,
    counters,
)

RUNS_AS = {"DynamoProgressRepository": ("api", "worker")}


class DynamoProgressRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    @staticmethod
    def _key(project_id: str, run_id: str, sort: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"ANALYSIS_PROGRESS#{run_id}#{sort}"}

    def begin(
        self, project_id: str, run_id: str, phase: Phase, unit: Unit, total: int | None
    ) -> None:
        step = AnalysisStepProgress(
            phase=phase, unit=unit, total=total, updated_at=datetime.now(UTC)
        )
        try:
            self._table.put_item(
                Item={
                    **self._key(project_id, run_id, f"STEP#{phase}"),
                    **step.model_dump(mode="json"),
                    "project_id": project_id,
                    "run_id": run_id,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def record(
        self, project_id: str, run_id: str, phase: Phase, key: str, state: UnitState
    ) -> None:
        identity = self._key(project_id, run_id, f"UNIT#{phase}#{key}")
        # The unit and its aggregate change together. A replayed batch/round cannot
        # count twice; a successful retry can replace a failure, never the converse.
        for _ in range(8):
            item = self._table.get_item(Key=identity, ConsistentRead=True).get("Item")
            before = cast(UnitState, item["state"]) if item else None
            if before is not None and RANK[before] >= RANK[state]:
                return
            delta = counters(before, state)
            put: dict[str, Any] = {
                "TableName": self._table.name,
                "Item": {**identity, "state": state},
                "ConditionExpression": "attribute_not_exists(PK)",
            }
            if before is not None:
                put.update(
                    ConditionExpression="#state = :before",
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues={":before": before},
                )
            try:
                self._table.meta.client.transact_write_items(
                    TransactItems=[
                        {"Put": put},
                        {
                            "Update": {
                                "TableName": self._table.name,
                                "Key": self._key(project_id, run_id, f"STEP#{phase}"),
                                "ConditionExpression": "attribute_exists(PK)",
                                "UpdateExpression": (
                                    "SET #state = :running, updated_at = :now "
                                    "ADD started :started, completed :completed, "
                                    "failed :failed, revision :one"
                                ),
                                "ExpressionAttributeNames": {"#state": "state"},
                                "ExpressionAttributeValues": {
                                    ":running": "running",
                                    ":now": datetime.now(UTC).isoformat(),
                                    ":one": 1,
                                    **{f":{name}": n for name, n in delta.items()},
                                },
                            }
                        },
                    ]
                )
                return
            except ClientError as error:
                if error.response["Error"]["Code"] != "TransactionCanceledException":
                    raise
                reasons = error.response.get("CancellationReasons", [])
                if any(
                    r.get("Code", "None")
                    not in ("None", "ConditionalCheckFailed", "TransactionConflict")
                    for r in reasons
                ):
                    raise
        raise RuntimeError("progress write contention")

    def finish(self, project_id: str, run_id: str, phase: Phase, state: State) -> None:
        try:
            self._table.update_item(
                Key=self._key(project_id, run_id, f"STEP#{phase}"),
                UpdateExpression="SET #state = :state, updated_at = :now ADD revision :one",
                ConditionExpression="attribute_exists(PK) AND #state <> :state",
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":state": state,
                    ":now": datetime.now(UTC).isoformat(),
                    ":one": 1,
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def steps(self, project_id: str, run_id: str) -> list[AnalysisStepProgress]:
        # Only the bounded phase rows; query hashes and individual work are not returned.
        page = self._table.query(
            KeyConditionExpression=Key("PK").eq(self._key(project_id, run_id, "")["PK"])
            & Key("SK").begins_with(self._key(project_id, run_id, "STEP#")["SK"]),
            ConsistentRead=True,
        )
        # A step of a phase this release does not know (a later release's) is not shown,
        # never a failed read.
        known = [item for item in page["Items"] if item.get("phase") in PHASES]
        found = {s.phase: s for s in map(AnalysisStepProgress.model_validate, known)}
        return [found[phase] for phase in PHASES if phase in found]
