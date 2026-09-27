"""Conversations and the questions asked in them, answers included."""

from datetime import datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel

from knoria_core.knowledge.model import STORED
from knoria_core.query.answer import Answer

# chat: not a question about the data (a greeting), replied to in words.
QuestionStatus = Literal[
    "running", "answered", "needs_clarification", "clarified", "not_answerable", "failed", "chat"
]


class Conversation(BaseModel):
    id: str
    project_id: str
    title: str
    created_by: str
    created_at: datetime
    updated_at: datetime


class TermAnswer(BaseModel):
    """How the user answered a clarification: one of its options, or in words."""

    question_id: str
    option: int | None = None
    text: str | None = None
    # Kept as a term of the knowledge (waiting for review) only when the user says so;
    # otherwise the answer serves this question alone.
    remember: bool = False


class KnowledgeAdded(BaseModel):
    """A word the question taught: a pending change until an editor applies it."""

    term: str
    meaning: str
    change_id: str | None = None
    # Set on words taught before they waited for review: the version they went into.
    version: int | None = None


class OntopRun(BaseModel):
    """The same question through the other engine: SPARQL over the mapping, SQL by Ontop."""

    status: Literal["running", "answered", "not_answerable", "failed"]
    sparql: str = ""
    sql: str = ""
    columns: list[str] = []
    rows: list[list[str | None]] = []
    message: str = ""
    # Whether its result equals the QuerySpec answer's, compared as in the evaluation.
    same_as_answer: bool | None = None
    elapsed_ms: int = 0


class Question(BaseModel):
    id: str
    project_id: str
    conversation_id: str = ""
    question: str
    asked_by: str
    asked_at: datetime
    status: QuestionStatus
    # While it runs: the path now trying (queryspec, ontop, direct), and its step
    # (interpret, retry, query, review; empty while a later path reads and runs).
    stage: str = ""
    step: str = ""
    finished_at: datetime | None = None
    answer: Answer | None = None
    error: str = ""
    # Asked again after the user answered a clarification: first the answer becomes a
    # term of the knowledge, then the question is answered with it.
    term_answer: TermAnswer | None = None
    knowledge_added: KnowledgeAdded | None = None
    # The answer to a clarification this question was answered with, kept nowhere else.
    applied_answer: KnowledgeAdded | None = None
    # Assumptions of the answer (by index) the user confirmed into terms.
    remembered: list[int] = []
    ontop: OntopRun | None = None
    # Confirmed right by an editor: the example it became.
    verified_id: str = ""


class QuestionRepository(Protocol):
    def put(self, question: Question) -> None: ...
    def get(self, project_id: str, question_id: str) -> Question | None: ...
    def list(self, project_id: str, limit: int) -> list[Question]:
        """Newest first."""

    def in_conversation(self, project_id: str, conversation_id: str) -> list[Question]:
        """Oldest first."""


class ConversationRepository(Protocol):
    def put(self, conversation: Conversation) -> None: ...
    def get(self, project_id: str, conversation_id: str) -> Conversation | None: ...
    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        """Most recently active first."""


class InMemoryQuestionRepository:
    def __init__(self) -> None:
        self._questions: dict[tuple[str, str], Question] = {}

    def put(self, question: Question) -> None:
        self._questions[(question.project_id, question.id)] = question

    def get(self, project_id: str, question_id: str) -> Question | None:
        return self._questions.get((project_id, question_id))

    def list(self, project_id: str, limit: int) -> list[Question]:
        mine = [q for (p, _), q in self._questions.items() if p == project_id]
        return sorted(mine, key=lambda q: q.id, reverse=True)[:limit]

    def in_conversation(self, project_id: str, conversation_id: str) -> list[Question]:
        return sorted(
            (
                q
                for (p, _), q in self._questions.items()
                if p == project_id and q.conversation_id == conversation_id
            ),
            key=lambda q: q.asked_at,
        )


class InMemoryConversationRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Conversation] = {}

    def put(self, conversation: Conversation) -> None:
        self._items[(conversation.project_id, conversation.id)] = conversation

    def get(self, project_id: str, conversation_id: str) -> Conversation | None:
        return self._items.get((project_id, conversation_id))

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        mine = [c for (p, _), c in self._items.items() if p == project_id and c.created_by == user]
        return sorted(mine, key=lambda c: c.updated_at, reverse=True)


class DynamoQuestionRepository:
    """PK PROJECT#{project}, SK QUESTION#{id}; ids sort by time."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, question: Question) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{question.project_id}",
                "SK": f"QUESTION#{question.id}",
                "conversation_id": question.conversation_id,
                "question": question.model_dump_json(),
            }
        )

    def get(self, project_id: str, question_id: str) -> Question | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"QUESTION#{question_id}"}
        ).get("Item")
        return Question.model_validate_json(item["question"], context=STORED) if item else None

    def list(self, project_id: str, limit: int) -> list[Question]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("QUESTION#"),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        items = self._table.query(**query)["Items"]
        return [Question.model_validate_json(i["question"], context=STORED) for i in items]

    def in_conversation(self, project_id: str, conversation_id: str) -> list[Question]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("QUESTION#"),
            "FilterExpression": Attr("conversation_id").eq(conversation_id),
        }
        questions: list[Question] = []
        while True:
            page = self._table.query(**query)
            questions += [
                Question.model_validate_json(i["question"], context=STORED) for i in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return sorted(questions, key=lambda q: q.asked_at)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


class DynamoConversationRepository:
    """PK PROJECT#{project}, SK CONVERSATION#{id}; created_by is a top-level filter."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, conversation: Conversation) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{conversation.project_id}",
                "SK": f"CONVERSATION#{conversation.id}",
                "created_by": conversation.created_by,
                "conversation": conversation.model_dump_json(),
            }
        )

    def get(self, project_id: str, conversation_id: str) -> Conversation | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CONVERSATION#{conversation_id}"}
        ).get("Item")
        return Conversation.model_validate_json(item["conversation"]) if item else None

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CONVERSATION#"),
            "FilterExpression": Attr("created_by").eq(user),
        }
        found: list[Conversation] = []
        while True:
            page = self._table.query(**query)
            found += [Conversation.model_validate_json(i["conversation"]) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda c: c.updated_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
