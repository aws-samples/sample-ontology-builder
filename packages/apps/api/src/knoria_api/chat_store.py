"""Conversations with the knowledge steward, and what each turn measured and proposed.

What people see (messages, checks, proposals) is a record in the table; the model's
side of the exchange, with every tool result, can outgrow a record and is kept in S3
beside the project's other artifacts.
"""

import builtins
import json
from datetime import datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel

from knoria_api.artifacts import ArtifactStore
from knoria_core.knowledge.edit import Change
from knoria_core.knowledge.model import STORED
from knoria_core.knowledge.steward import Check, Question

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoChatRepository": ("api", "steward"),
}


class ChatProposal(BaseModel):
    """What the steward proposed: new changes, waiting change sets to apply with them, and
    waiting change sets they take the place of."""

    summary: str
    changes: list[Change] = []
    applies: list[str] = []
    replaces: list[str] = []
    # Sent for review, or applied by an editor; undecided until then.
    decided: Literal["review", "applied"] | None = None
    # The change set its own changes became, if it had any.
    change_id: str | None = None
    # The version it became part of, once applied.
    applied_version: int | None = None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    at: datetime
    checks: list[Check] = []
    proposal: ChatProposal | None = None
    # What the steward asked the person to decide, answered by their next message.
    questions: list[Question] = []


class ChatAbout(BaseModel):
    """What a conversation started from: an answer, a document, or a concept."""

    kind: Literal["question", "document", "concept"]
    id: str
    title: str


class KnowledgeChat(BaseModel):
    id: str
    project_id: str
    started_by: str
    started_at: datetime
    updated_at: datetime
    title: str
    status: Literal["idle", "thinking", "failed"] = "idle"
    error: str = ""
    about: ChatAbout | None = None
    messages: list[ChatMessage] = []
    # The knowledge version the last answered turn read; none before the first.
    knowledge_version: int | None = None


class ChatRepository(Protocol):
    def put(self, chat: KnowledgeChat) -> None: ...
    def get(self, project_id: str, chat_id: str) -> KnowledgeChat | None: ...
    def list(self, project_id: str, user: str) -> builtins.list[KnowledgeChat]:
        """The user's conversations, newest first."""


class InMemoryChatRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], KnowledgeChat] = {}

    def put(self, chat: KnowledgeChat) -> None:
        self._items[(chat.project_id, chat.id)] = chat

    def get(self, project_id: str, chat_id: str) -> KnowledgeChat | None:
        return self._items.get((project_id, chat_id))

    def list(self, project_id: str, user: str) -> builtins.list[KnowledgeChat]:
        mine = [c for (p, _), c in self._items.items() if p == project_id and c.started_by == user]
        return sorted(mine, key=lambda c: c.updated_at, reverse=True)


class DynamoChatRepository:
    """PK PROJECT#{project}, SK CHAT#{id}."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, chat: KnowledgeChat) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{chat.project_id}",
                "SK": f"CHAT#{chat.id}",
                "started_by": chat.started_by,
                "chat": chat.model_dump_json(),
            }
        )

    def get(self, project_id: str, chat_id: str) -> KnowledgeChat | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CHAT#{chat_id}"}, ConsistentRead=True
        ).get("Item")
        return KnowledgeChat.model_validate_json(item["chat"], context=STORED) if item else None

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
            found += [
                KnowledgeChat.model_validate_json(i["chat"], context=STORED) for i in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda c: c.updated_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def transcript_key(project_id: str, chat_id: str) -> str:
    return f"projects/{project_id}/knowledge-chats/{chat_id}/transcript.json"


def load_transcript(artifacts: ArtifactStore, chat: KnowledgeChat) -> list[dict[str, Any]]:
    """The model's side so far; none before the first turn is answered."""
    if chat.knowledge_version is None:
        return []
    return json.loads(artifacts.get_json(transcript_key(chat.project_id, chat.id)))


def save_transcript(
    artifacts: ArtifactStore, chat: KnowledgeChat, transcript: list[dict[str, Any]]
) -> None:
    artifacts.put_json(
        transcript_key(chat.project_id, chat.id), json.dumps(transcript, ensure_ascii=False)
    )
