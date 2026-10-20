"""Leased evaluation jobs: immutable inputs, per-case checkpoints and fenced writes."""

import json
import random
import time
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from application.artifacts import ArtifactStore
from application.knowledge.evaluation_models import (
    ACCEPTS_CLARIFICATION,
    CaseProgress,
    EvaluationRun,
    EvaluationSummary,
    ReferenceResult,
    put_back,
    set_apart,
    summary,
)
from application.knowledge.evaluation_store import (
    ACTIVE,
    LEASE_SECONDS,
    EvaluationConflict,
    expire,
    reviewed,
)
from core.knowledge.model import STORED


def _inputs(run: EvaluationRun) -> str:
    """A run's inputs as kept: the ask-backs each case accepts beside the cases, by case
    ID (ACCEPTS_CLARIFICATION), where a release before them does not look."""
    inputs = json.loads(run.model_dump_json())
    accepts = {c["id"]: a for c in inputs["cases"] if (a := set_apart(c))}
    if accepts:
        inputs[ACCEPTS_CLARIFICATION] = accepts
    return json.dumps(inputs, ensure_ascii=False, separators=(",", ":"))


def _read_inputs(text: str) -> dict[str, Any]:
    inputs = json.loads(text)
    accepts = inputs.pop(ACCEPTS_CLARIFICATION, None) or {}
    for case in inputs["cases"]:
        put_back(case, accepts.get(case["id"]))
    return cast(dict[str, Any], inputs)


RUNS_AS = {"EvaluationRunStorage": ("api", "worker")}


# Attempts of a write that lost a transaction conflict (_transaction).
TRANSACTION_TRIES = 6


class EvaluationRunStorage:
    def __init__(self, table_name: str, artifacts: ArtifactStore) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._artifacts = artifacts

    @staticmethod
    def _key(project_id: str, kind: str, id: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": f"{kind}#{id}"}

    @staticmethod
    def _prefix(project_id: str, run_id: str) -> str:
        return f"projects/{project_id}/reference-evaluations/{run_id}"

    def _get(self, project_id: str, kind: str, id: str) -> dict[str, Any] | None:
        return cast(
            dict[str, Any] | None,
            self._table.get_item(
                Key=self._key(project_id, kind, id),
                ConsistentRead=True,
            ).get("Item"),
        )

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

    def _transaction(self, actions: list[dict[str, Any]]) -> None:
        # Cases answered at once each write their own items under a check of the run's
        # lease, which another case's write may hold at that moment: a transaction
        # conflict (not a failed condition) is retried.
        for attempt in range(TRANSACTION_TRIES):
            try:
                self._table.meta.client.transact_write_items(TransactItems=actions)
                return
            except ClientError as error:
                reasons = [r.get("Code") for r in error.response.get("CancellationReasons", [])]
                if "ConditionalCheckFailed" in reasons:
                    raise EvaluationConflict(
                        "평가가 다른 요청에서 변경되었습니다. 다시 읽어 주세요."
                    ) from error
                if "TransactionConflict" not in reasons or attempt + 1 == TRANSACTION_TRIES:
                    raise
                time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))

    def _slot(self, run: EvaluationRun) -> dict[str, Any]:
        assert run.lease_until is not None
        return {
            "Put": {
                "TableName": self._table.name,
                "Item": self._key(run.project_id, "EVALACTIVE", "run")
                | {"run_id": run.id, "until": int(run.lease_until.timestamp())},
                "ConditionExpression": "attribute_not_exists(PK) OR #u < :now",
                "ExpressionAttributeNames": {"#u": "until"},
                "ExpressionAttributeValues": {":now": int(datetime.now(UTC).timestamp())},
            }
        }

    def _release(self, project_id: str, run_id: str) -> None:
        try:
            self._table.delete_item(
                Key=self._key(project_id, "EVALACTIVE", "run"),
                ConditionExpression="run_id = :id",
                ExpressionAttributeValues={":id": run_id},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    @staticmethod
    def _metadata(run: EvaluationRun) -> str:
        return run.model_dump_json(exclude={"cases", "results", "lease_token"})

    def create_run(self, run: EvaluationRun) -> None:
        # Inputs are never rewritten when another case finishes.
        path = f"{self._prefix(run.project_id, run.id)}/inputs.json"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
        self._artifacts.put_json(path, _inputs(run))
        try:
            self._transaction(
                [
                    self._slot(run),
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": self._key(run.project_id, "EVALRUN", run.id)
                            | {
                                "status": run.status,
                                "summary": summary(run).model_dump_json(),
                                "metadata": self._metadata(run),
                                "inputs": path,
                                "lease_until": run.lease_until.isoformat(),
                                "lease_token": "",
                                "revision": run.revision,
                                "impact_token": run.impact_token,
                                "cancel_requested": False,
                            },
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                ]
            )
        except EvaluationConflict as error:
            self._artifacts.delete(path)
            raise EvaluationConflict("이 프로젝트에서 이미 평가가 실행 중입니다.") from error

    def _read_run(self, project_id: str, run_id: str, item: dict[str, Any]) -> EvaluationRun:
        inputs = _read_inputs(self._artifacts.get_json(item["inputs"]))
        inputs.update(json.loads(item["metadata"]))
        for name in (
            "status",
            "error",
            "started_at",
            "lease_until",
            "lease_token",
            "revision",
            "cancel_requested",
            "scanned_bytes",
            "reserved_bytes",
            "unknown_bytes",
            "model_spent_micros",
            "model_reserved_micros",
            "model_unknown_micros",
        ):
            if name in item:
                inputs[name] = item[name]
        run = EvaluationRun.model_validate(inputs, context=STORED)
        results = self._list(project_id, f"EVALRESULT#{run_id}")
        run.results = [
            ReferenceResult.model_validate_json(self._artifacts.get_json(r["body"]))
            for r in results
        ]
        order = {c.id: i for i, c in enumerate(run.cases)}
        run.results.sort(key=lambda r: order.get(r.case_id, len(order)))
        return run

    def get_run(self, project_id: str, run_id: str) -> EvaluationRun | None:
        item = self._get(project_id, "EVALRUN", run_id)
        if not item:
            return None
        run = self._read_run(project_id, run_id, item)
        old_revision = run.revision
        if expire(run):
            try:
                self._table.update_item(
                    Key=self._key(project_id, "EVALRUN", run_id),
                    UpdateExpression=(
                        "SET #s=:s, metadata=:m, summary=:v, revision=:r, lease_token=:empty,"
                        " reserved_bytes=:zero, unknown_bytes=:unknown, #error=:error"
                        ", model_reserved_micros=:zero, model_unknown_micros=:model_unknown"
                    ),
                    ConditionExpression="#s=:old AND revision=:oldr",
                    # The reason is a column of its own (_read_run reads it over the
                    # metadata's): without it a dead worker's run read as stopped for none.
                    ExpressionAttributeNames={"#s": "status", "#error": "error"},
                    ExpressionAttributeValues={
                        ":s": run.status,
                        ":error": run.error,
                        ":old": item["status"],
                        ":m": self._metadata(run),
                        ":v": summary(run).model_dump_json(),
                        ":r": run.revision,
                        ":oldr": old_revision,
                        ":empty": "",
                        ":zero": 0,
                        ":unknown": run.unknown_bytes,
                        ":model_unknown": run.model_unknown_micros,
                    },
                )
                self._release(project_id, run_id)
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                current = self._get(project_id, "EVALRUN", run_id)
                return self._read_run(project_id, run_id, current) if current else None
        return run

    def claim_run(self, project_id: str, run_id: str) -> bool:
        now = datetime.now(UTC)
        until = now + timedelta(seconds=LEASE_SECONDS)
        try:
            self._transaction(
                [
                    {
                        "Update": {
                            "TableName": self._table.name,
                            "Key": self._key(project_id, "EVALRUN", run_id),
                            "UpdateExpression": (
                                "SET #s=:running, started_at=:now,"
                                " lease_token=:token, lease_until=:until"
                            ),
                            "ConditionExpression": "#s=:queued AND lease_until > :now",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": {
                                ":running": "running",
                                ":queued": "queued",
                                ":now": now.isoformat(),
                                ":token": uuid4().hex,
                                ":until": until.isoformat(),
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table.name,
                            "Key": self._key(project_id, "EVALACTIVE", "run"),
                            "UpdateExpression": "SET #u=:until",
                            "ConditionExpression": "run_id=:id",
                            "ExpressionAttributeNames": {"#u": "until"},
                            "ExpressionAttributeValues": {
                                ":id": run_id,
                                ":until": int(until.timestamp()),
                            },
                        }
                    },
                ]
            )
            return True
        except EvaluationConflict:
            return False

    def _owned(self, run: EvaluationRun) -> dict[str, Any]:
        return {
            "TableName": self._table.name,
            "Key": self._key(run.project_id, "EVALRUN", run.id),
            "ConditionExpression": "#s=:running AND lease_token=:token AND lease_until > :now",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {
                ":running": "running",
                ":token": run.lease_token,
                ":now": datetime.now(UTC).isoformat(),
            },
        }

    def save_run(self, run: EvaluationRun, *, _retry_cancel: bool = True) -> None:
        item = self._get(run.project_id, "EVALRUN", run.id)
        if item is None:
            raise EvaluationConflict("평가 실행을 찾을 수 없습니다.")
        run.cancel_requested |= bool(item.get("cancel_requested"))
        if run.cancel_requested:
            run.status = "cancelled"
        guard = self._owned(run)
        guard["ConditionExpression"] += (
            " AND (attribute_not_exists(cancel_requested) OR cancel_requested=:seen_cancel)"
        )
        guard["ExpressionAttributeValues"][":seen_cancel"] = bool(item.get("cancel_requested"))
        run.revision = int(item.get("revision", 1)) + 1
        if run.status == "queued":
            run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
        assert run.lease_until is not None
        guard["ExpressionAttributeValues"].update(
            {
                ":s": run.status,
                ":metadata": self._metadata(run),
                ":summary": summary(run).model_dump_json(),
                ":revision": run.revision,
                ":until": run.lease_until.isoformat(),
                ":nexttoken": run.lease_token if run.status == "running" else "",
                ":error": run.error,
            }
        )
        guard["UpdateExpression"] = (
            "SET #s=:s, metadata=:metadata, summary=:summary, revision=:revision,"
            " lease_until=:until, lease_token=:nexttoken, #error=:error"
        )
        guard["ExpressionAttributeNames"]["#error"] = "error"
        actions = [{"Update": guard}]
        if run.status == "queued":
            actions.append(
                {
                    "Update": {
                        "TableName": self._table.name,
                        "Key": self._key(run.project_id, "EVALACTIVE", "run"),
                        "ConditionExpression": "run_id=:id",
                        "UpdateExpression": "SET #u=:until",
                        "ExpressionAttributeNames": {"#u": "until"},
                        "ExpressionAttributeValues": {
                            ":id": run.id,
                            ":until": int(run.lease_until.timestamp()),
                        },
                    }
                }
            )
        try:
            self._transaction(actions)
        except EvaluationConflict:
            latest = self._get(run.project_id, "EVALRUN", run.id)
            if (
                _retry_cancel
                and latest
                and latest.get("cancel_requested")
                and latest.get("lease_token") == run.lease_token
                and latest.get("status") == "running"
            ):
                self.save_run(run, _retry_cancel=False)
                return
            raise
        if run.status != "running":
            run.lease_token = ""
        if run.status not in ACTIVE:
            self._release(run.project_id, run.id)

    def checkpoint(self, run: EvaluationRun, case_id: str) -> CaseProgress:
        item = self._get(run.project_id, f"EVALPROGRESS#{run.id}", case_id)
        return (
            CaseProgress.model_validate_json(self._artifacts.get_json(item["body"]))
            if item
            else CaseProgress()
        )

    def _case_write(self, run: EvaluationRun, kind: str, case_id: str, body: str) -> None:
        path = f"{self._prefix(run.project_id, run.id)}/{kind}/{case_id}/{uuid4().hex}.json"
        self._artifacts.put_json(path, body)
        old = self._get(run.project_id, f"{kind}#{run.id}", case_id)
        try:
            self._transaction(
                [
                    {"ConditionCheck": self._owned(run)},
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": self._key(run.project_id, f"{kind}#{run.id}", case_id)
                            | {"body": path},
                        }
                    },
                ]
            )
        except Exception:
            self._artifacts.delete(path)
            raise
        if old:
            self._artifacts.delete(old["body"])

    def save_checkpoint(self, run: EvaluationRun, case_id: str, progress: CaseProgress) -> None:
        self._case_write(run, "EVALPROGRESS", case_id, progress.model_dump_json())

    def save_result(self, run: EvaluationRun, result: ReferenceResult) -> None:
        self._case_write(run, "EVALRESULT", result.case_id, result.model_dump_json())

    def budget(self, run: EvaluationRun) -> None:
        guard = self._owned(run)
        guard["UpdateExpression"] = (
            "SET scanned_bytes=:spent, reserved_bytes=:reserved, unknown_bytes=:unknown"
            ", model_spent_micros=:model_spent, model_reserved_micros=:model_reserved"
            ", model_unknown_micros=:model_unknown"
        )
        guard["ExpressionAttributeValues"].update(
            {
                ":spent": run.scanned_bytes,
                ":reserved": run.reserved_bytes,
                ":unknown": run.unknown_bytes,
                ":model_spent": run.model_spent_micros,
                ":model_reserved": run.model_reserved_micros,
                ":model_unknown": run.model_unknown_micros,
            }
        )
        self._transaction([{"Update": guard}])

    def stopped(self, run: EvaluationRun) -> bool:
        item = self._get(run.project_id, "EVALRUN", run.id)
        return (
            not item
            or item.get("cancel_requested", False)
            or item.get("lease_token") != run.lease_token
            or item.get("lease_until", "") <= datetime.now(UTC).isoformat()
        )

    def cancel(self, project_id: str, run_id: str) -> None:
        run = self.get_run(project_id, run_id)
        if run is None:
            raise EvaluationConflict("평가 실행을 찾을 수 없습니다.")
        if run.status not in ACTIVE or run.cancel_requested:
            return
        try:
            self._table.update_item(
                Key=self._key(project_id, "EVALRUN", run_id),
                UpdateExpression="SET cancel_requested=:yes, #s=:s ADD revision :one",
                ConditionExpression="#s=:old",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":yes": True,
                    ":one": 1,
                    ":old": run.status,
                    ":s": "cancelled" if run.status == "queued" else "running",
                },
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        if run.status == "queued":
            self._release(project_id, run_id)

    def resume(self, project_id: str, run_id: str) -> None:
        run = self.get_run(project_id, run_id)
        if run is None or run.status != "interrupted" or run.cancel_requested:
            raise EvaluationConflict("중단된 평가만 이어서 실행할 수 있습니다.")
        run.status, run.error = "queued", ""
        run.lease_until = datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS)
        self._transaction(
            [
                self._slot(run),
                {
                    "Update": {
                        "TableName": self._table.name,
                        "Key": self._key(project_id, "EVALRUN", run_id),
                        "UpdateExpression": (
                            "SET #s=:s, metadata=:m, summary=:v, lease_until=:until,"
                            " #error=:empty ADD revision :one"
                        ),
                        "ConditionExpression": "#s=:old",
                        "ExpressionAttributeNames": {"#s": "status", "#error": "error"},
                        "ExpressionAttributeValues": {
                            ":s": "queued",
                            ":old": "interrupted",
                            ":one": 1,
                            ":m": self._metadata(run),
                            ":v": summary(run).model_dump_json(),
                            ":until": run.lease_until.isoformat(),
                            ":empty": "",
                        },
                    }
                },
            ]
        )

    def fail_queued(self, project_id: str, run_id: str, error: str) -> bool:
        try:
            self._table.update_item(
                Key=self._key(project_id, "EVALRUN", run_id),
                UpdateExpression="SET #s=:failed, #e=:error ADD revision :one",
                ConditionExpression="#s=:queued",
                ExpressionAttributeNames={"#s": "status", "#e": "error"},
                ExpressionAttributeValues={
                    ":failed": "interrupted",
                    ":queued": "queued",
                    ":error": error,
                    ":one": 1,
                },
            )
            self._release(project_id, run_id)
            return True
        except ClientError as failure:
            if failure.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False

    def review_result(
        self, project_id: str, run_id: str, case_id: str, revision: int, reason: str, user: str
    ) -> None:
        run = self.get_run(project_id, run_id)
        if run is None or run.status != "completed" or run.revision != revision:
            raise EvaluationConflict("평가 결과가 바뀌었습니다. 다시 읽어 주세요.")
        old = next((r for r in run.results if r.case_id == case_id), None)
        if old is None:
            raise EvaluationConflict("평가 결과를 찾을 수 없습니다.")
        result = reviewed(old, reason, user)
        run.results = [result if r.case_id == case_id else r for r in run.results]
        run.revision += 1
        path = f"{self._prefix(project_id, run_id)}/reviews/{uuid4().hex}.json"
        self._artifacts.put_json(path, result.model_dump_json())
        self._transaction(
            [
                {
                    "Update": {
                        "TableName": self._table.name,
                        "Key": self._key(project_id, "EVALRUN", run_id),
                        "UpdateExpression": "SET revision=:next, summary=:s, metadata=:m",
                        "ConditionExpression": "revision=:old AND #s=:completed",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {
                            ":next": run.revision,
                            ":old": revision,
                            ":completed": "completed",
                            ":s": summary(run).model_dump_json(),
                            ":m": self._metadata(run),
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": self._table.name,
                        "Item": self._key(project_id, f"EVALRESULT#{run_id}", case_id)
                        | {"body": path},
                    }
                },
            ]
        )

    def latest_review(self, project_id: str, token: str) -> EvaluationRun | None:
        matching = [
            item for item in self._list(project_id, "EVALRUN") if item.get("impact_token") == token
        ]
        for item in sorted(
            matching,
            key=lambda i: EvaluationSummary.model_validate_json(i["summary"]).created_at,
            reverse=True,
        ):
            found = self.get_run(project_id, item["SK"].removeprefix("EVALRUN#"))
            if found and found.compare:
                return found
        return None

    def runs(self, project_id: str, limit: int = 30) -> list[EvaluationSummary]:
        results = []
        for item in self._list(project_id, "EVALRUN", limit):
            run_id = item["SK"].removeprefix("EVALRUN#")
            if (
                item["status"] in ACTIVE
                and item.get("lease_until", "") <= datetime.now(UTC).isoformat()
            ):
                found = self.get_run(project_id, run_id)
                if found:
                    results.append(summary(found))
            else:
                brief = EvaluationSummary.model_validate_json(item["summary"])
                brief.status = item["status"]
                brief.error = item.get("error", brief.error)
                brief.revision = int(item.get("revision", brief.revision))
                brief.cancel_requested = bool(item.get("cancel_requested", False))
                brief.billed_bytes = int(item.get("scanned_bytes", brief.billed_bytes))
                brief.unknown_bytes = int(item.get("reserved_bytes", 0)) + int(
                    item.get("unknown_bytes", 0)
                )
                results.append(brief)
        return results
