"""Questions asked of a project's knowledge: one record per question, answer included."""

from datetime import datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel

from knoria_core.query.answer import Answer

QuestionStatus = Literal["running", "answered", "not_answerable", "failed"]


class Question(BaseModel):
    id: str
    project_id: str
    question: str
    asked_by: str
    asked_at: datetime
    status: QuestionStatus
    finished_at: datetime | None = None
    answer: Answer | None = None
    error: str = ""


class QuestionRepository(Protocol):
    def put(self, question: Question) -> None: ...
    def get(self, project_id: str, question_id: str) -> Question | None: ...
    def list(self, project_id: str, limit: int) -> list[Question]:
        """Newest first."""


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


class DynamoQuestionRepository:
    """PK PROJECT#{project}, SK QUESTION#{id}; ids sort by time."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, question: Question) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{question.project_id}",
                "SK": f"QUESTION#{question.id}",
                "question": question.model_dump_json(),
            }
        )

    def get(self, project_id: str, question_id: str) -> Question | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"QUESTION#{question_id}"}
        ).get("Item")
        return Question.model_validate_json(item["question"]) if item else None

    def list(self, project_id: str, limit: int) -> list[Question]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("QUESTION#"),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        items = self._table.query(**query)["Items"]
        return [Question.model_validate_json(i["question"]) for i in items]
