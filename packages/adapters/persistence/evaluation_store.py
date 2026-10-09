"""Reference questions in DynamoDB; full evaluation reports in project artifacts."""

from datetime import UTC, datetime
from typing import Any, cast

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.artifacts import ArtifactStore
from application.knowledge.evaluation_models import (
    EvaluationRun,
    EvaluationSummary,
    ReferenceCase,
    summary,
)
from application.knowledge.evaluation_store import EvaluationConflict

RUNS_AS = {"DynamoEvaluationRepository": ("api", "worker")}


class DynamoEvaluationRepository:
    def __init__(self, table_name: str, artifacts: ArtifactStore) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._artifacts = artifacts

    @staticmethod
    def _key(project_id: str, kind: str, id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"{kind}#{id}"}

    @staticmethod
    def _report(project_id: str, run_id: str) -> str:
        return f"projects/{project_id}/evaluations/registered/{run_id}.json"

    def _get(self, project_id: str, kind: str, id: str) -> dict[str, Any] | None:
        item = self._table.get_item(Key=self._key(project_id, kind, id), ConsistentRead=True).get(
            "Item"
        )
        return cast(dict[str, Any] | None, item)

    def _list(self, project_id: str, kind: str, limit: int | None = None) -> list[dict[str, Any]]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with(f"{kind}#"),
            "ConsistentRead": True,
            "ScanIndexForward": False,
        }
        found: list[dict[str, Any]] = []
        while True:
            if limit is not None:
                query["Limit"] = limit - len(found)
            page = self._table.query(**query)
            found.extend(page["Items"])
            if "LastEvaluatedKey" not in page or (limit is not None and len(found) >= limit):
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def cases(self, project_id: str) -> list[ReferenceCase]:
        return sorted(
            (
                ReferenceCase.model_validate_json(i["case"])
                for i in self._list(project_id, "EVALCASE")
            ),
            key=lambda c: (c.suite, c.title, c.id),
        )

    def case(self, project_id: str, case_id: str) -> ReferenceCase | None:
        item = self._get(project_id, "EVALCASE", case_id)
        return ReferenceCase.model_validate_json(item["case"]) if item else None

    def save_case(self, case: ReferenceCase, expected_revision: int) -> None:
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(PK)"}
        if expected_revision:
            condition = {
                "ConditionExpression": "revision = :revision",
                "ExpressionAttributeValues": {":revision": expected_revision},
            }
        try:
            record = {"case": case.model_dump_json(), "revision": case.revision}
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": self._key(case.project_id, "EVALCASE", case.id) | record,
                            **condition,
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": self._key(
                                case.project_id, "EVALCASEVER", f"{case.id}#{case.revision:08d}"
                            )
                            | record,
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                ]
            )
        except ClientError as error:
            reasons = error.response.get("CancellationReasons", [])
            if not any(r.get("Code") == "ConditionalCheckFailed" for r in reasons):
                raise
            raise EvaluationConflict(
                "다른 사람이 기준 질문을 수정했습니다. 다시 읽어 주세요."
            ) from error

    def case_history(self, project_id: str, case_id: str) -> list[ReferenceCase]:
        return [
            ReferenceCase.model_validate_json(i["case"])
            for i in self._list(project_id, f"EVALCASEVER#{case_id}", 100)
        ]

    def create_run(self, run: EvaluationRun) -> None:
        self._artifacts.put_json(self._report(run.project_id, run.id), run.model_dump_json())
        self._table.put_item(
            Item=self._key(run.project_id, "EVALRUN", run.id)
            | {
                "status": run.status,
                "summary": summary(run).model_dump_json(),
            },
            ConditionExpression="attribute_not_exists(PK)",
        )

    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None:
        item = self._get(project_id, "EVALRUN", run_id)
        if not item:
            return None
        run = EvaluationRun.model_validate_json(
            self._artifacts.get_json(self._report(project_id, run_id))
        )
        run.status = item["status"]
        if item.get("error"):
            run.error = item["error"]
        if item.get("started_at"):
            run.started_at = datetime.fromisoformat(item["started_at"])
        return run

    def claim_run(self, project_id: str, run_id: str) -> bool:
        try:
            self._table.update_item(
                Key=self._key(project_id, "EVALRUN", run_id),
                UpdateExpression="SET #s = :running, started_at = :now",
                ConditionExpression="#s = :queued",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":running": "running",
                    ":queued": "queued",
                    ":now": datetime.now(UTC).isoformat(),
                },
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False

    def save_run(self, run: EvaluationRun) -> None:
        self._artifacts.put_json(self._report(run.project_id, run.id), run.model_dump_json())
        self._table.update_item(
            Key=self._key(run.project_id, "EVALRUN", run.id),
            UpdateExpression="SET #s = :status, summary = :summary",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":status": run.status,
                ":summary": summary(run).model_dump_json(),
            },
        )

    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool:
        try:
            self._table.update_item(
                Key=self._key(project_id, "EVALRUN", run_id),
                UpdateExpression="SET #s = :failed, #e = :error",
                ConditionExpression="#s = :queued",
                ExpressionAttributeNames={"#s": "status", "#e": "error"},
                ExpressionAttributeValues={
                    ":failed": "failed",
                    ":queued": "queued",
                    ":error": error,
                },
            )
            return True
        except ClientError as failure:
            if failure.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False

    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]:
        results = []
        for item in self._list(project_id, "EVALRUN", limit):
            found = EvaluationSummary.model_validate_json(item["summary"])
            found.status = item["status"]
            found.error = item.get("error", found.error)
            results.append(found)
        return results
