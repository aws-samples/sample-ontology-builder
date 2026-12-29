"""Additive turn checkpoints; all records of a project disappear with that project."""

import builtins
import hashlib
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import ValidationError

from application.questions.agent_models import AgentTurn
from application.questions.agent_store import TurnChanged, TurnGuard
from application.refusals import Refused
from core.knowledge.model import STORED

RUNS_AS = {
    "DynamoTurnRepository": ("api", "answerer"),
    "DynamoTurnReader": ("api", "answerer", "mcp", "worker"),
}


def request_key(user: str, request: str) -> str:
    """The sort key of a turn's request: the request id a user sent it with."""
    return "AGENTREQUEST#" + hashlib.sha256(f"{user}:{request}".encode()).hexdigest()


class DynamoTurnReader:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._client = self._table.meta.client

    def get(self, project_id: str, turn_id: str) -> AgentTurn | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"AGENTTURN#{turn_id}"},
            ConsistentRead=True,
        ).get("Item")
        return AgentTurn.model_validate_json(item["turn"], context=STORED) if item else None


class DynamoTurnRepository(DynamoTurnReader):
    def guard(self, project_id: str, turn_id: str) -> TurnGuard | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"AGENTTURN#{turn_id}"},
            ConsistentRead=True,
            ProjectionExpression="#guard, #revision, #user",
            ExpressionAttributeNames={"#guard": "guard", "#revision": "revision", "#user": "user"},
        ).get("Item")
        if item is None:
            return None
        try:
            guard = TurnGuard.model_validate(item["guard"])
            if (
                (guard.project_id, guard.id) == (project_id, turn_id)
                and guard.revision == item["revision"]
                and guard.user == item["user"]
            ):
                return guard
        except KeyError, TypeError, ValueError, ValidationError:
            pass
        # An old writer replaces the whole item without guard metadata. A partial
        # or mismatched guard is equally untrusted; read its authoritative JSON.
        full = self.get(project_id, turn_id)
        return TurnGuard.of(full) if full is not None else None

    def requested(self, project_id: str, user: str, request_id: str) -> AgentTurn | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": request_key(user, request_id)},
            ConsistentRead=True,
        ).get("Item")
        return self.get(project_id, item["turn_id"]) if item else None

    def _item(self, turn: AgentTurn) -> dict[str, Any]:
        body = turn.model_dump_json()
        if len(body.encode()) > 340_000:
            raise ValueError("턴의 기록 한도에 도달했습니다.")
        return {
            "PK": f"PROJECT#{turn.project_id}",
            "SK": f"AGENTTURN#{turn.id}",
            "turn": body,
            "guard": TurnGuard.of(turn).model_dump(mode="json"),
            "revision": turn.revision,
            "conversation_id": turn.conversation_id,
            "user": turn.user,
            "GSI1PK": f"AGENTCONV#{turn.project_id}#{turn.conversation_id}#{turn.user}",
            "GSI1SK": turn.id,
        }

    def create(self, turn: AgentTurn) -> AgentTurn:
        old = self.requested(turn.project_id, turn.user, turn.request_id)
        if old:
            return old
        # A terminal turn whose slot-release response was lost must not block the user
        # until its deadline. Reclaim only the exact owner read, never a newer turn.
        key = {"PK": f"AGENT_USER#{turn.user}", "SK": "ACTIVE"}
        slot = self._table.get_item(Key=key, ConsistentRead=True).get("Item", {})
        if slot.get("turn_id") and slot.get("project_id"):
            previous = self.get(slot["project_id"], slot["turn_id"])
            if previous is None or not previous.holds_slot:
                try:
                    self._table.update_item(
                        Key=key,
                        UpdateExpression="REMOVE turn_id, deadline, project_id",
                        ConditionExpression="turn_id=:id",
                        ExpressionAttributeValues={":id": slot["turn_id"]},
                    )
                except ClientError as error:
                    if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                        raise
        turn.revision = 1
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self._table.name,
                            "Key": {"PK": f"AGENT_USER#{turn.user}", "SK": "ACTIVE"},
                            "UpdateExpression": (
                                "SET turn_id=:id, deadline=:until, project_id=:project"
                            ),
                            "ConditionExpression": (
                                "attribute_not_exists(turn_id) OR deadline < :now"
                            ),
                            "ExpressionAttributeValues": {
                                ":id": turn.id,
                                ":until": int(turn.deadline.timestamp()) + 120,
                                ":now": int(datetime.now(UTC).timestamp()),
                                ":project": turn.project_id,
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": self._item(turn),
                            "ConditionExpression": "attribute_not_exists(SK)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                "PK": f"PROJECT#{turn.project_id}",
                                "SK": request_key(turn.user, turn.request_id),
                                "turn_id": turn.id,
                            },
                            "ConditionExpression": "attribute_not_exists(SK)",
                        }
                    },
                ]
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            old = self.requested(turn.project_id, turn.user, turn.request_id)
            if old:
                return old
            raise Refused(
                429, "에이전트가 이전 질문을 처리 중입니다. 완료한 뒤 다시 질문하세요."
            ) from error
        return turn

    def active(self, user: str) -> AgentTurn | None:
        slot = self._table.get_item(
            Key={"PK": f"AGENT_USER#{user}", "SK": "ACTIVE"}, ConsistentRead=True
        ).get("Item", {})
        if not slot.get("turn_id") or not slot.get("project_id"):
            return None
        held = self.get(slot["project_id"], slot["turn_id"])
        if held is None or not held.holds_slot:
            return None
        # A cleanup owed is the slot's however late; a run is only until its deadline.
        late = int(slot.get("deadline", 0)) < int(datetime.now(UTC).timestamp())
        return None if late and not held.cleanup_pending else held

    def save(self, turn: AgentTurn) -> None:
        previous = turn.revision
        saved = turn.model_copy(update={"revision": previous + 1})
        try:
            self._table.put_item(
                Item=self._item(saved),
                ConditionExpression="revision=:seen",
                ExpressionAttributeValues={":seen": previous},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise TurnChanged() from error
            raise
        turn.revision = saved.revision
        if not turn.holds_slot:
            try:
                self._table.update_item(
                    Key={"PK": f"AGENT_USER#{turn.user}", "SK": "ACTIVE"},
                    UpdateExpression="REMOVE turn_id, deadline",
                    ConditionExpression="turn_id=:id",
                    ExpressionAttributeValues={":id": turn.id},
                )
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise

    def list(self, project_id: str, conversation_id: str, user: str) -> builtins.list[AgentTurn]:
        query: dict[str, Any] = {
            "IndexName": "GSI1",
            "KeyConditionExpression": Key("GSI1PK").eq(
                f"AGENTCONV#{project_id}#{conversation_id}#{user}"
            ),
        }
        found: builtins.list[AgentTurn] = []
        while True:
            page = self._table.query(**query)
            found.extend(
                AgentTurn.model_validate_json(item["turn"], context=STORED)
                for item in page["Items"]
                if item["conversation_id"] == conversation_id and item["user"] == user
            )
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda t: t.created_at)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
