"""The steward's chats in DynamoDB: the ChatRepository of application.knowledge.chat_store."""

import builtins
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key

from application.knowledge.chat_store import KnowledgeChat
from application.questions.question_store import AnsweredScope
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoChatRepository": ("api", "steward"),
}


def _read(item: dict[str, Any]) -> KnowledgeChat:
    """A chat as it was put, and what its person could read then, which is kept beside it (one
    an earlier release wrote since says nothing of that)."""
    chat = KnowledgeChat.model_validate_json(item["chat"], context=STORED)
    if within := item.get("answered_within"):
        chat.answered_within = AnsweredScope.model_validate_json(within)
    return chat


class DynamoChatRepository:
    """PK PROJECT#{project}, SK CHAT#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, chat: KnowledgeChat) -> None:
        item = {
            "PK": f"PROJECT#{chat.project_id}",
            "SK": f"CHAT#{chat.id}",
            "started_by": chat.started_by,
            "chat": chat.model_dump_json(),
        }
        if chat.answered_within is not None:
            item["answered_within"] = chat.answered_within.model_dump_json()
        self._table.put_item(Item=item)

    def get(self, project_id: str, chat_id: str) -> KnowledgeChat | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CHAT#{chat_id}"}, ConsistentRead=True
        ).get("Item")
        return _read(item) if item else None

    def list(self, project_id: str, user: str) -> builtins.list[KnowledgeChat]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CHAT#"),
            "FilterExpression": Attr("started_by").eq(user),
        }
        found: builtins.list[KnowledgeChat] = []
        while True:
            page = self._table.query(**query)
            found += map(_read, page["Items"])
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda c: c.updated_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
