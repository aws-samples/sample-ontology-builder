"""Versioned reference cases; registry limits are reserved in the same transaction."""

import json
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.evaluation_runs import EvaluationRunStorage
from application.knowledge.evaluation_models import (
    ACCEPTS_CLARIFICATION,
    CASE_LIMIT,
    PAGE_SIZE,
    ReferenceCase,
    put_back,
    set_apart,
)
from application.knowledge.evaluation_store import EvaluationConflict, matches

RUNS_AS = {"DynamoEvaluationRepository": ("api", "worker")}


def _case(item: dict[str, Any]) -> ReferenceCase:
    """A stored case, with the ask-backs it accepts kept beside it (ACCEPTS_CLARIFICATION)."""
    return ReferenceCase.model_validate(
        put_back(json.loads(item["case"]), item.get(ACCEPTS_CLARIFICATION))
    )


def _record(case: ReferenceCase) -> dict[str, Any]:
    body = case.model_dump(mode="json")
    accepts = set_apart(body)
    record: dict[str, Any] = {
        "case": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
        "revision": case.revision,
    }
    return record | ({ACCEPTS_CLARIFICATION: accepts} if accepts else {})


class DynamoEvaluationRepository(EvaluationRunStorage):
    def reference_revision(self, project_id: str) -> int:
        item = self._get(project_id, "EVALMETA", "references")
        return int(item["revision"]) if item else 0

    def case_count(self, project_id: str) -> int:
        self._ensure_count(project_id)
        record = self._get(project_id, "EVALMETA", "cases")
        assert record is not None
        return int(record["n"])

    def cases(self, project_id: str) -> list[ReferenceCase]:
        return [_case(i) for i in self._list(project_id, "EVALCASE")]

    def case_page(
        self, project_id: str, before: str = "", words: str = "", archived: bool = False
    ) -> tuple[list[ReferenceCase], str | None]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("EVALCASE#"),
            "ConsistentRead": True,
            "ScanIndexForward": False,
            "Limit": PAGE_SIZE,
        }
        if before:
            query["ExclusiveStartKey"] = self._key(project_id, "EVALCASE", before)
        found = []
        while True:
            page = self._table.query(**query)
            for item in page["Items"]:
                case = _case(item)
                if matches(case, words, archived):
                    found.append(case)
                if len(found) > PAGE_SIZE:
                    return found[:PAGE_SIZE], found[PAGE_SIZE - 1].id
            if "LastEvaluatedKey" not in page:
                return found, None
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def case(self, project_id: str, case_id: str) -> ReferenceCase | None:
        item = self._get(project_id, "EVALCASE", case_id)
        return _case(item) if item else None

    def _ensure_count(self, project_id: str) -> None:
        if self._get(project_id, "EVALMETA", "cases"):
            return
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("EVALCASE#"),
            "ConsistentRead": True,
            "Select": "COUNT",
        }
        count = 0
        while True:
            page = self._table.query(**query)
            count += page["Count"]
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        try:
            self._table.put_item(
                Item=self._key(project_id, "EVALMETA", "cases") | {"n": count},
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def save_case(self, case: ReferenceCase, expected_revision: int) -> None:
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(PK)"}
        if expected_revision:
            condition = {
                "ConditionExpression": "revision = :revision",
                "ExpressionAttributeValues": {":revision": expected_revision},
            }
        record = _record(case)
        actions: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self._table.name,
                    "Key": self._key(case.project_id, "EVALMETA", "references"),
                    "UpdateExpression": "ADD #revision :one",
                    "ExpressionAttributeNames": {"#revision": "revision"},
                    "ExpressionAttributeValues": {":one": 1},
                }
            },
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
        if not expected_revision:
            self._ensure_count(case.project_id)
            actions.append(
                {
                    "Update": {
                        "TableName": self._table.name,
                        "Key": self._key(case.project_id, "EVALMETA", "cases"),
                        "UpdateExpression": "ADD #n :one",
                        "ConditionExpression": "#n < :limit",
                        "ExpressionAttributeNames": {"#n": "n"},
                        "ExpressionAttributeValues": {":one": 1, ":limit": CASE_LIMIT},
                    }
                }
            )
        try:
            self._transaction(actions)
        except EvaluationConflict as error:
            raise EvaluationConflict(
                "기준 질문이 변경되었거나 프로젝트의 1,000개 등록 한도에 도달했습니다."
            ) from error

    def case_history(self, project_id: str, case_id: str, before: int = 0) -> list[ReferenceCase]:
        condition = Key("SK").begins_with(f"EVALCASEVER#{case_id}#")
        if before:
            condition = Key("SK").between(
                f"EVALCASEVER#{case_id}#", f"EVALCASEVER#{case_id}#{before - 1:08d}"
            )
        page = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROJECT#{project_id}") & condition,
            ConsistentRead=True,
            ScanIndexForward=False,
            Limit=PAGE_SIZE,
        )
        return [_case(i) for i in page["Items"]]
