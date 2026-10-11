"""Context namespaces do not match SOURCE# or DOCUMENT# of legacy readers."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.projects.source_context_store import (
    ContextChanged,
    ContextDraft,
    ContextHead,
    ContextRun,
)
from core.source_context.model import UploadOrigin

RUNS_AS = {"DynamoContextRepository": ("api", "worker")}


class DynamoContextRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def _key(self, project: str, kind: str, id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project}", "SK": f"SOURCE_CONTEXT_{kind}#{id}"}

    def _get(self, project: str, kind: str, id: str) -> dict[str, Any] | None:
        found: dict[str, Any] | None = self._table.get_item(
            Key=self._key(project, kind, id), ConsistentRead=True
        ).get("Item")
        return found

    def _put(self, project: str, kind: str, id: str, body: str, expected: int | None) -> int:
        version = (expected or 0) + 1
        condition: dict[str, Any] = {"ConditionExpression": "attribute_not_exists(SK)"}
        if expected is not None:
            condition = {
                "ConditionExpression": "#version = :expected",
                "ExpressionAttributeNames": {"#version": "version"},
                "ExpressionAttributeValues": {":expected": expected},
            }
        try:
            self._table.put_item(
                Item={**self._key(project, kind, id), "body": body, "version": version},
                **condition,
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ContextChanged(id) from error
            raise
        return version

    def get(self, project: str, draft: str) -> ContextDraft | None:
        item = self._get(project, "DRAFT", draft)
        return (
            ContextDraft.model_validate_json(item["body"]).model_copy(
                update={"version": int(item["version"])}
            )
            if item
            else None
        )

    def put(self, draft: ContextDraft, expected: int | None) -> ContextDraft:
        version = self._put(draft.project_id, "DRAFT", draft.id, draft.model_dump_json(), expected)
        return draft.model_copy(update={"version": version})

    def list(self, project: str) -> builtins.list[ContextDraft]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with("SOURCE_CONTEXT_DRAFT#"),
        }
        result: list[ContextDraft] = []
        while True:
            page = self._table.query(**query)
            result.extend(
                ContextDraft.model_validate_json(item["body"]).model_copy(
                    update={"version": int(item["version"])}
                )
                for item in page["Items"]
            )
            if "LastEvaluatedKey" not in page:
                return sorted(result, key=lambda d: d.created_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def head(self, project: str, source: str) -> ContextHead | None:
        item = self._get(project, "HEAD", source)
        return (
            ContextHead.model_validate_json(item["body"]).model_copy(
                update={"version": int(item["version"])}
            )
            if item
            else None
        )

    def put_head(self, head: ContextHead, expected: int | None) -> ContextHead:
        version = self._put(
            head.project_id, "HEAD", head.source_id, head.model_dump_json(), expected
        )
        return head.model_copy(update={"version": version})

    def run(self, project: str, run: str) -> ContextRun | None:
        item = self._get(project, "RUN", run)
        return ContextRun.model_validate_json(item["body"]) if item else None

    def put_run(self, run: ContextRun) -> None:
        try:
            self._put(run.project_id, "RUN", run.run_id, run.model_dump_json(), None)
        except ContextChanged:
            if self.run(run.project_id, run.run_id) != run:
                raise

    def purpose(self, project: str, document: str) -> str:
        item = self._get(project, "DOCUMENT", document)
        return item["body"] if item else ""

    def reserve_material(self, project: str, document: str, purpose: str) -> None:
        try:
            self._put(project, "DOCUMENT", document, purpose, None)
        except ContextChanged:
            if self.purpose(project, document) != purpose:
                raise

    def origin(self, project: str, upload: str) -> UploadOrigin:
        item = self._get(project, "UPLOAD", upload)
        return UploadOrigin.model_validate_json(item["body"]) if item else UploadOrigin()

    def put_origin(self, project: str, upload: str, origin: UploadOrigin) -> None:
        try:
            self._put(project, "UPLOAD", upload, origin.model_dump_json(), None)
        except ContextChanged:
            if self.origin(project, upload) != origin:
                raise
