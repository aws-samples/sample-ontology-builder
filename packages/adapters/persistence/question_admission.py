"""A small conditional record per user: no scans and no eventually consistent count."""

from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.questions.admission import Book, Slot
from application.questions.question_store import Question
from core.knowledge.model import STORED

RUNS_AS = {
    "DynamoBookStore": ("api", "answerer", "worker", "steward", "mcp"),
}


_LOST = {"ConditionalCheckFailedException", "TransactionConflictException"}


class DynamoBookStore:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def get(self, user: str) -> Book:
        item = self._table.get_item(
            Key={"PK": f"QUESTION_USER#{user}", "SK": "ADMISSION"},
            ConsistentRead=True,
        ).get("Item")
        if item is None:
            return Book()
        return Book.model_validate_json(item["admission"], context=STORED).model_copy(
            update={"revision": int(item["revision"])}
        )

    def replace(self, user: str, previous: Book, slots: list[Slot]) -> bool:
        next_book = Book(revision=previous.revision + 1, slots=slots)
        condition: dict[str, Any] = (
            {
                "ConditionExpression": "revision = :seen",
                "ExpressionAttributeValues": {":seen": previous.revision},
            }
            if previous.revision
            else {"ConditionExpression": "attribute_not_exists(PK)"}
        )
        try:
            self._table.put_item(
                Item={
                    "PK": f"QUESTION_USER#{user}",
                    "SK": "ADMISSION",
                    "revision": next_book.revision,
                    "admission": next_book.model_dump_json(),
                    "question_ids": [f"{slot.project_id}/{slot.question_id}" for slot in slots],
                },
                **condition,
            )
        except ClientError as error:
            # Lost to another writer: the condition failed, or a transaction confirming
            # a question on this book held it at that moment (TransactionConflict, seen
            # under 10 questions at once, 2026-12-03). Read again and decide again.
            if error.response["Error"]["Code"] in _LOST:
                return False
            raise
        return True

    def confirm(self, question: Question) -> dict[str, Any]:
        return {
            "Update": {
                "TableName": self._table.name,
                "Key": {"PK": f"QUESTION_USER#{question.asked_by}", "SK": "ADMISSION"},
                "ConditionExpression": "contains(question_ids, :id)",
                # Confirmation and the question write are one transaction. A reclaimer
                # that read the question as missing must lose its revision comparison.
                "UpdateExpression": "ADD revision :one",
                "ExpressionAttributeValues": {
                    ":id": f"{question.project_id}/{question.id}",
                    ":one": 1,
                },
            }
        }
