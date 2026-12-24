"""Conversations with the knowledge steward, and what each turn measured and proposed.

What people see (messages, checks, proposals) is a record in the table; the model's
side of the exchange, with every tool result, can outgrow a record and is kept in S3
beside the project's other artifacts.
"""

import builtins
import json
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from application.artifacts import ArtifactStore
from application.questions.question_store import AnsweredScope
from core.knowledge.edit import Change
from core.knowledge.steward import Check, Question
from core.knowledge.wording import as_read

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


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
    # What its turn read of the documents (document:<id>, collection:<id>:<import>): what it
    # looked up, and all that the knowledge it was given says of them. What it says and
    # proposes, and what later turns say of it, may be in their words. None: not said, by a
    # release before it was kept (or one that wrote the conversation again since), which is not
    # the same as none.
    read_with: SkipJsonSchema[list[str] | None] = Field(
        default=None, exclude_if=lambda v: v is None
    )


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
    # What its person could read when its last turn was answered, and so all its turns were
    # answered with: it is shown again, and gone on with, while their scope now covers that
    # (application.questions.answer_scope.said_to). None: before it was kept. Never served
    # (it names what its reader is kept from): stored beside the chat.
    answered_within: AnsweredScope | None = Field(default=None, exclude=True)

    def read_with(self, index: int) -> list[str] | None:
        """What had been read of the documents by its message `index`; None where a turn of
        its assistant does not say."""
        found: set[str] = set()
        for message in self.messages[: index + 1]:
            if message.role == "assistant":
                if message.read_with is None:
                    return None
                found |= set(message.read_with)
        return as_read(found)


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
