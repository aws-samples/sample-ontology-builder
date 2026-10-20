"""Immutable registration bodies and a conditional pointer; no operational knowledge writes."""

import builtins
import json
from typing import Any
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.artifacts import ArtifactStore
from application.knowledge.evaluation_import_models import ImportSession
from application.knowledge.evaluation_models import ACCEPTS_CLARIFICATION, put_back, set_apart
from application.knowledge.evaluation_store import EvaluationConflict

RUNS_AS = {"DynamoImportRepository": ("api", "evaluator")}


def _body(session: ImportSession) -> str:
    """A session as kept: each draft's accepted ask-backs beside its reference, on the
    draft (ACCEPTS_CLARIFICATION), where a release before them does not look."""
    body = json.loads(session.model_dump_json())
    for draft in body["drafts"]:
        if accepts := set_apart(draft["reference"]):
            draft[ACCEPTS_CLARIFICATION] = accepts
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def _session(text: str) -> ImportSession:
    body = json.loads(text)
    for draft in body["drafts"]:
        put_back(draft["reference"], draft.pop(ACCEPTS_CLARIFICATION, None))
    return ImportSession.model_validate(body)


class DynamoImportRepository:
    def __init__(self, table_name: str, artifacts: ArtifactStore) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._artifacts = artifacts

    @staticmethod
    def _key(project_id: str, id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"EVALIMPORT#{id}"}

    def get(self, project_id: str, id: str) -> ImportSession | None:
        item = self._table.get_item(Key=self._key(project_id, id), ConsistentRead=True).get("Item")
        return _session(self._artifacts.get_json(item["body"])) if item else None

    def save(self, session: ImportSession, expected: int) -> None:
        path = (
            f"projects/{session.project_id}/evaluation-imports/"
            f"{session.id}/bodies/{uuid4().hex}.json"
        )
        saved = session.model_copy(update={"revision": expected + 1})
        self._artifacts.put_json(path, _body(saved))
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(PK)"}
        if expected:
            condition = {
                "ConditionExpression": "revision=:old",
                "ExpressionAttributeValues": {":old": expected},
            }
        try:
            self._table.put_item(
                Item=self._key(session.project_id, session.id)
                | {
                    "body": path,
                    "revision": expected + 1,
                    "user": session.user,
                    "created_at": session.created_at.isoformat(),
                    "status": session.status,
                },
                **condition,
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            raise EvaluationConflict(
                "등록 초안이 변경되었습니다. 최신 내용을 다시 확인하세요."
            ) from error
        session.revision = saved.revision

    def list(self, project_id: str, user: str) -> builtins.list[ImportSession]:
        params: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("EVALIMPORT#"),
            "ScanIndexForward": False,
            "ConsistentRead": True,
            "Limit": 20,
        }
        found: list[ImportSession] = []
        while len(found) < 20:
            page = self._table.query(**params)
            for item in page["Items"]:
                if item["user"] == user:
                    found.append(_session(self._artifacts.get_json(item["body"])))
                    if len(found) == 20:
                        break
            if "LastEvaluatedKey" not in page:
                break
            params["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return found
