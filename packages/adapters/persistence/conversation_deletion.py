"""A conversation's deletion in DynamoDB and S3: the ConversationDeletions of
application.questions.conversation_deletion.

The tombstone is PK PROJECT#{project}, SK DELETED_CONVERSATION#{id}: outside every
CONVERSATION# listing, of this release and of the ones before it, so a conversation
hidden is listed by none of them while its questions are purged."""

from collections.abc import Callable
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError

from adapters.persistence.agent_store import request_key
from adapters.persistence.question_store import DynamoConversationRepository
from application.questions.agent_models import AgentTurn
from application.questions.conversation_deletion import (
    ConversationChanged,
    DeletedConversation,
)
from application.questions.question_store import question_folder

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {"DynamoConversationDeletions": ("api",)}


def _failed(error: ClientError) -> bool:
    return error.response["Error"]["Code"] in {
        "ConditionalCheckFailedException",
        "TransactionCanceledException",
    }


class DynamoConversationDeletions:
    """`erase_folder`: every version of the objects under a folder deleted (the API's
    S3Prefixes.delete_prefix), so a question's body is gone, not an old version."""

    def __init__(self, table_name: str, erase_folder: Callable[[str], object]) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self._erase_folder = erase_folder

    @staticmethod
    def _key(project_id: str, sk: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project_id}", "SK": sk}

    def _tombstone(self, project_id: str, conversation_id: str) -> dict[str, str]:
        return self._key(project_id, f"DELETED_CONVERSATION#{conversation_id}")

    def deleted(self, project_id: str, conversation_id: str) -> DeletedConversation | None:
        item = self._table.get_item(
            Key=self._tombstone(project_id, conversation_id), ConsistentRead=True
        ).get("Item")
        return DeletedConversation.model_validate_json(item["deleted"]) if item else None

    def hide(self, deleted: DeletedConversation) -> DeletedConversation:
        project_id, conversation_id = deleted.conversation.project_id, deleted.conversation.id
        key = self._key(project_id, f"CONVERSATION#{conversation_id}")
        item = self._table.get_item(Key=key, ConsistentRead=True).get("Item")
        if item is None or DynamoConversationRepository._read(item) != (deleted.conversation):
            if (hidden := self.deleted(project_id, conversation_id)) is not None:
                return hidden
            raise ConversationChanged()
        held = {str(i) for i in item.get("question_ids", set())}
        stored = deleted.model_copy(
            update={"question_ids": sorted(held | set(deleted.question_ids))}
        )
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Delete": {
                            "TableName": self._table.name,
                            "Key": key,
                            # As read: a question asked since writes the conversation.
                            "ConditionExpression": "conversation = :read AND "
                            + (
                                "display_title = :title"
                                if "display_title" in item
                                else "attribute_not_exists(display_title)"
                            ),
                            "ExpressionAttributeValues": {
                                ":read": item["conversation"],
                                **(
                                    {":title": item["display_title"]}
                                    if "display_title" in item
                                    else {}
                                ),
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._tombstone(project_id, conversation_id),
                                "created_by": deleted.conversation.created_by,
                                "deleted": stored.model_dump_json(),
                            },
                            "ConditionExpression": "attribute_not_exists(SK)",
                        }
                    },
                ]
            )
        except ClientError as error:
            if not _failed(error):
                raise
            if (hidden := self.deleted(project_id, conversation_id)) is not None:
                return hidden
            raise ConversationChanged() from error
        return stored

    def drop_question(self, project_id: str, question_id: str, conversation_id: str) -> bool:
        try:
            self._table.delete_item(
                Key=self._key(project_id, f"QUESTION#{question_id}"),
                ConditionExpression="conversation_id = :conversation",
                ExpressionAttributeValues={":conversation": conversation_id},
            )
        except ClientError as error:
            if _failed(error):
                return False  # gone already, or not this conversation's
            raise
        return True

    def drop_turn(self, turn: AgentTurn) -> None:
        self._table.delete_item(
            Key=self._key(turn.project_id, request_key(turn.user, turn.request_id))
        )
        self._table.delete_item(Key=self._key(turn.project_id, f"AGENTTURN#{turn.id}"))

    def finish(self, deleted: DeletedConversation) -> None:
        project_id = deleted.conversation.project_id
        kept = set(deleted.kept.questions)
        for question_id in deleted.question_ids:
            if question_id in kept:
                continue
            there = self._table.get_item(
                Key=self._key(project_id, f"QUESTION#{question_id}"),
                ProjectionExpression="SK",
                ConsistentRead=True,
            ).get("Item")
            if there is None:  # a question still there is someone else's: its body stays
                self._erase_folder(question_folder(project_id, question_id))
        finished = deleted.model_copy(update={"finished_at": datetime.now(UTC)})
        self._table.update_item(
            Key=self._tombstone(project_id, deleted.conversation.id),
            UpdateExpression="SET deleted = :deleted",
            ConditionExpression="attribute_exists(SK)",
            ExpressionAttributeValues={":deleted": finished.model_dump_json()},
        )
