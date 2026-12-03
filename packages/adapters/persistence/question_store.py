"""Conversations and their questions in DynamoDB (an answer too large inline kept in S3):
the repositories of application.questions.question_store."""

import builtins
import hashlib
import json
import random
import time
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from adapters.persistence.question_admission import DynamoBookStore
from application.artifacts import ArtifactStore
from application.questions.admission import MAX_RUNNING_QUESTIONS, QuestionAdmission
from application.questions.question_store import (
    INLINE_MOST,
    Conversation,
    ConversationMissing,
    Question,
    QuestionChanged,
    log,
    settle_if_unchanged,
    stored_json,
    unwithheld,
)
from application.refusals import Refused
from core.knowledge.model import STORED

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoConversationRepository": ("answerer", "api", "mcp"),
    "DynamoQuestionRepository": ("answerer", "api", "steward", "worker", "mcp"),
    "hold_in_conversations": ("operator",),
}


# A short conflict on the shared conversation record must not abandon a claim.
TRANSACTION_TRIES = 6


def _transaction_conflict(error: ClientError) -> bool:
    code = error.response.get("Error", {}).get("Code")
    if code == "TransactionConflictException":
        return True
    details = error.response.get("CancellationReasons") or []
    if not isinstance(details, list) or any(not isinstance(reason, dict) for reason in details):
        return False
    reasons = [reason.get("Code") for reason in details]
    return (
        code == "TransactionCanceledException"
        and "TransactionConflict" in reasons
        and all(reason in {"None", "TransactionConflict"} for reason in reasons)
    )


def _log_transaction_failure(error: ClientError, attempts: int) -> None:
    """Only bounded symbolic codes; provider messages can contain customer values."""

    def code(value: Any) -> str:
        return (
            value
            if isinstance(value, str)
            and 0 < len(value) <= 80
            and value.isascii()
            and value.replace("_", "").isalnum()
            else "Unknown"
        )

    kind = code(error.response.get("Error", {}).get("Code"))
    details = error.response.get("CancellationReasons") or []
    reasons = (
        [code(part.get("Code")) if isinstance(part, dict) else "Unknown" for part in details[:8]]
        if isinstance(details, list)
        else ["Unknown"]
    )
    # Routine revision races are handled by the existing reread-and-update loop.
    if (
        kind == "TransactionCanceledException"
        and "ConditionalCheckFailed" in reasons
        and all(
            reason in {"None", "ConditionalCheckFailed", "TransactionConflict"}
            for reason in reasons
        )
    ):
        return
    log.warning(
        "question.transaction_failed code=%s reasons=%s attempts=%s",
        kind,
        ",".join(reasons) or "NotProvided",
        attempts,
    )


def question_folder(project_id: str, question_id: str) -> str:
    """Where a question's bodies are kept (each write's under its digest)."""
    return f"projects/{project_id}/questions/{question_id}/"


def _as_read(question: Question, *, without_membership: bool = False) -> dict[str, Any]:
    """The put's condition: the item is as `question` was read (its rev), or not there, or
    written by a release before revs."""
    condition = "attribute_not_exists(SK) OR attribute_not_exists(rev) OR rev = :seen"
    if without_membership:
        condition = f"({condition}) AND attribute_not_exists(membership_v1)"
    return {
        "ConditionExpression": condition,
        "ExpressionAttributeValues": {":seen": question.rev},
    }


def _without_rows(question: Question) -> str:
    """The item's `question` beside a body kept in S3: the question without its rows, for
    a release before bodies moved, which reads only the item. Without its answer when
    even that is too large."""
    kept = question.model_copy(
        update={
            "answer": question.answer and question.answer.model_copy(update={"rows": []}),
            "ontop": question.ontop and question.ontop.model_copy(update={"rows": []}),
            # Old readers of the inline compatibility body cannot authorize a
            # nonterminal preview; the complete current reader follows body_key.
            "pending_calculation": None,
            "calculation_preview": None,
        }
    )
    body = stored_json(kept)
    if len(body.encode()) > INLINE_MOST:
        body = stored_json(kept.model_copy(update={"answer": None, "ontop": None}))
    return body


class DynamoQuestionRepository:
    """PK PROJECT#{project}, SK QUESTION#{id}; ids sort by time. A question within
    INLINE_MOST bytes is the item's `question`. One over it is kept whole in `bodies`
    under its project's folder, the item holding `body_key` and, as its `question`, the
    question without its rows."""

    def __init__(
        self,
        table_name: str,
        bodies: ArtifactStore,
        *,
        membership_writes: bool = False,
        max_running: int = MAX_RUNNING_QUESTIONS,
    ) -> None:
        self._dynamo = boto3.resource("dynamodb")
        self._table = self._dynamo.Table(table_name)
        self._bodies = bodies
        self._membership_writes = membership_writes
        self._admission_books = DynamoBookStore(table_name)
        self._admission = QuestionAdmission(self, self._admission_books, maximum=max_running)

    def reserve(self, question: Question) -> None:
        self._admission.reserve(question)

    def _as_read(self, question: Question) -> dict[str, Any]:
        return _as_read(
            question,
            without_membership=not self._membership_writes and not question._membership_stored,
        )

    def _transaction(self, writes: builtins.list[dict[str, Any]]) -> None:
        # A canceled transaction wrote nothing. Retry only a positively identified
        # transient conflict; every condition and its original error mapping remain.
        for attempt in range(TRANSACTION_TRIES):
            try:
                self._dynamo.meta.client.transact_write_items(TransactItems=writes)
                return
            except ClientError as error:
                if not _transaction_conflict(error) or attempt + 1 == TRANSACTION_TRIES:
                    _log_transaction_failure(error, attempt + 1)
                    raise
                time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))

    def put(self, question: Question) -> None:
        from application.questions.membership_writes import admit_write, representations

        unwithheld(question)
        membership = bool(representations(question))
        if not self._membership_writes and (membership or question._membership_stored):
            # Only disabled writes retaining an existing membership need a read.
            # The normal revision condition below still fences the whole update.
            previous = self.get(question.project_id, question.id)
            if previous is not None and previous.rev != question.rev:
                raise QuestionChanged(question.project_id, question.id)
            admit_write(question, previous)
        body = stored_json(question)
        item: dict[str, Any] = {
            "PK": f"PROJECT#{question.project_id}",
            "SK": f"QUESTION#{question.id}",
            "conversation_id": question.conversation_id,
        }
        if membership:
            item["membership_v1"] = True
        if len(body.encode()) > INLINE_MOST:
            # Named by its content: two writes of one question never point at each
            # other's body. Written before the item, so the item never points at none.
            digest = hashlib.sha256(body.encode()).hexdigest()[:16]
            item["body_key"] = f"{question_folder(question.project_id, question.id)}{digest}.json"
            self._bodies.put_json(item["body_key"], body)
            item["question"] = _without_rows(question)
        else:
            item["question"] = body
        item["rev"] = question.rev + 1
        try:
            if question.conversation_id:
                old = self._held_with(question, item)
            else:
                old = self._put_alone(question, item)
        except QuestionChanged:
            # The body written for a write refused: not what the item points at.
            self._drop_unheld(item)
            raise
        question._rev += 1
        question._membership_stored = membership
        replaced = old.get("body_key")
        if replaced and replaced != item.get("body_key"):
            try:
                self._bodies.delete(replaced)
            except Exception:
                # Left over until the project is deleted, its folder with it.
                log.warning("question body %s not deleted", replaced, exc_info=True)

    def settle_overdue(self, read: Question, settled: Question) -> bool:
        """`settled` (read past its deadline, failed) kept only while the question is the
        write `read` was (its rev): a result that came late is not taken back."""
        return settle_if_unchanged(self, read, settled)

    def _put_alone(self, question: Question, item: dict[str, Any]) -> dict[str, Any]:
        if question._admitted and question.rev == 0:
            try:
                self._transaction(
                    [
                        self._admission_books.confirm(question),
                        {
                            "Put": {
                                "TableName": self._table.name,
                                "Item": item,
                                **self._as_read(question),
                            }
                        },
                    ]
                )
            except ClientError as error:
                reasons = error.response.get("CancellationReasons") or []
                if reasons and reasons[0].get("Code") == "ConditionalCheckFailed":
                    raise Refused(429, "질문 접수 시간이 지났습니다. 다시 요청하세요.") from error
                if len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed":
                    raise QuestionChanged(question.project_id, question.id) from error
                raise
            return {}
        try:
            put = self._table.put_item(Item=item, ReturnValues="ALL_OLD", **self._as_read(question))
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise QuestionChanged(question.project_id, question.id) from error
            raise
        return dict(put.get("Attributes", {}))

    def _drop_unheld(self, item: dict[str, Any]) -> None:
        mine = item.get("body_key")
        if not mine:
            return
        now = self._table.get_item(
            Key={"PK": item["PK"], "SK": item["SK"]},
            ProjectionExpression="body_key",
            ConsistentRead=True,
        ).get("Item", {})
        if now.get("body_key") != mine:
            self._bodies.delete(mine)

    def _read(self, item: dict[str, Any]) -> Question:
        from application.questions.membership_writes import representations

        found = self._body(item)
        found._membership_stored = bool(item.get("membership_v1") or representations(found))
        return found.at_rev(int(item.get("rev", 0)))

    def _body(self, item: dict[str, Any]) -> Question:
        if "body_key" not in item:
            return Question.model_validate_json(item["question"], context=STORED)
        started = time.monotonic()
        body = self._bodies.get_json(item["body_key"])
        # One line per body read from S3, for what polling a conversation with one costs:
        # the question by a hash of its id, never its words.
        line = {
            "question_hash": hashlib.sha256(item["SK"].encode()).hexdigest()[:12],
            "bytes": len(body.encode()),
            "ms": int((time.monotonic() - started) * 1000),
        }
        log.info("question.body_read %s", json.dumps(line, sort_keys=True))
        return Question.model_validate_json(body, context=STORED)

    def get(self, project_id: str, question_id: str) -> Question | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"QUESTION#{question_id}"},
            ConsistentRead=True,
        ).get("Item")
        return self._read(item) if item else None

    def list(self, project_id: str, limit: int) -> builtins.list[Question]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("QUESTION#"),
            "ScanIndexForward": False,
        }
        # A page holds `Limit` items or 1 MB, whichever is less: large questions fill one
        # before the limit, so the next page is asked for what is left.
        questions: list[Question] = []
        while len(questions) < limit:
            page = self._table.query(**query, Limit=limit - len(questions))
            questions += [self._read(i) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return questions

    def _held_with(self, question: Question, item: dict[str, Any]) -> dict[str, Any]:
        """The question written and held by its conversation in one write (a transaction):
        never a question that is there and listed nowhere. A conversation it leaves lets
        it go in the same write. What the item was before, for the body it pointed at."""
        key = {"PK": item["PK"], "SK": item["SK"]}
        old: dict[str, Any] = self._table.get_item(
            Key=key, ProjectionExpression="body_key, conversation_id", ConsistentRead=True
        ).get("Item", {})

        # The resource's client takes plain values, as the table does.
        def conversation(conversation_id: str) -> dict[str, Any]:
            return {
                "PK": f"PROJECT#{question.project_id}",
                "SK": f"CONVERSATION#{conversation_id}",
            }

        writes: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self._table.name,
                    "Item": item,
                    **self._as_read(question),
                }
            },
            {
                "Update": {
                    "TableName": self._table.name,
                    "Key": conversation(question.conversation_id),
                    "UpdateExpression": "ADD question_ids :id",
                    "ConditionExpression": "attribute_exists(SK)",
                    "ExpressionAttributeValues": {":id": {question.id}},
                }
            },
        ]
        left = old.get("conversation_id")
        if left and left != question.conversation_id:
            writes.append(
                {
                    "Update": {
                        "TableName": self._table.name,
                        "Key": conversation(left),
                        "UpdateExpression": "DELETE question_ids :id",
                        "ExpressionAttributeValues": {":id": {question.id}},
                    }
                }
            )
        admitted = question._admitted and question.rev == 0
        if admitted:
            writes.append(self._admission_books.confirm(question))
        try:
            self._transaction(writes)
        except ClientError as error:
            reasons = error.response.get("CancellationReasons") or []
            if admitted and reasons and reasons[-1].get("Code") == "ConditionalCheckFailed":
                raise Refused(429, "질문 접수 시간이 지났습니다. 다시 요청하세요.") from error
            if reasons and reasons[0].get("Code") == "ConditionalCheckFailed":
                raise QuestionChanged(question.project_id, question.id) from error
            if len(reasons) > 1 and reasons[1].get("Code") == "ConditionalCheckFailed":
                raise ConversationMissing(question.project_id, question.conversation_id) from error
            raise
        return old

    def in_conversation(self, project_id: str, conversation_id: str) -> builtins.list[Question]:
        """The questions the conversation holds, each read by its key: not every question
        of the project filtered, and read at once (strongly), so one just asked is there
        when the screen polls."""
        held = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CONVERSATION#{conversation_id}"},
            ProjectionExpression="question_ids",
            ConsistentRead=True,
        ).get("Item", {})
        keys = [
            {"PK": f"PROJECT#{project_id}", "SK": f"QUESTION#{i}"}
            for i in sorted(held.get("question_ids", set()))
        ]
        questions: list[Question] = []
        for start in range(0, len(keys), 100):
            ask: dict[str, Any] = {
                self._table.name: {"Keys": keys[start : start + 100], "ConsistentRead": True}
            }
            while ask:
                page = self._dynamo.batch_get_item(RequestItems=ask)
                items = page["Responses"].get(self._table.name, [])
                questions += [self._read(i) for i in items]
                ask = page.get("UnprocessedKeys") or {}
        mine = [q for q in questions if q.conversation_id == conversation_id]
        return sorted(mine, key=lambda q: q.asked_at)


class DynamoConversationRepository:
    """PK PROJECT#{project}, SK CONVERSATION#{id}; created_by is a top-level filter."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, conversation: Conversation) -> None:
        # Its fields set, the questions it holds (question_ids) kept: they are the
        # question store's, added as each is asked.
        self._table.update_item(
            Key={
                "PK": f"PROJECT#{conversation.project_id}",
                "SK": f"CONVERSATION#{conversation.id}",
            },
            UpdateExpression="SET created_by = :by, conversation = :conversation",
            ExpressionAttributeValues={
                ":by": conversation.created_by,
                ":conversation": conversation.model_dump_json(),
            },
        )

    def get(self, project_id: str, conversation_id: str) -> Conversation | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"CONVERSATION#{conversation_id}"},
            ConsistentRead=True,
        ).get("Item")
        return self._read(item) if item else None

    @staticmethod
    def _read(item: dict[str, Any]) -> Conversation:
        conversation = Conversation.model_validate_json(item["conversation"])
        return conversation.model_copy(
            update={"title": item.get("display_title", conversation.title)}
        )

    def rename(self, project_id: str, conversation_id: str, title: str) -> Conversation | None:
        # Keep the chosen title separate from activity writes, which may hold an older
        # conversation. The condition prevents recreating a deleted conversation.
        try:
            result = self._table.update_item(
                Key={"PK": f"PROJECT#{project_id}", "SK": f"CONVERSATION#{conversation_id}"},
                UpdateExpression="SET display_title = :title",
                ConditionExpression="attribute_exists(conversation)",
                ExpressionAttributeValues={":title": title},
                ReturnValues="ALL_NEW",
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return self._read(result["Attributes"])

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("CONVERSATION#"),
            "FilterExpression": Attr("created_by").eq(user),
        }
        found: list[Conversation] = []
        while True:
            page = self._table.query(**query)
            found += [self._read(i) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return sorted(found, key=lambda c: c.updated_at, reverse=True)
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def hold_in_conversations(table: Any, project_id: str, *, apply: bool) -> dict[str, int]:
    """Each conversation of the project given the questions of it written before they
    were held (question_ids): once, and again at no cost. `apply` False only counts."""
    query: dict[str, Any] = {
        "ConsistentRead": True,
        "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
        & Key("SK").begins_with("QUESTION#"),
        "ProjectionExpression": "SK, conversation_id",
    }
    by_conversation: dict[str, set[str]] = {}
    while True:
        page = table.query(**query)
        for item in page["Items"]:
            if item.get("conversation_id"):
                by_conversation.setdefault(item["conversation_id"], set()).add(
                    item["SK"].removeprefix("QUESTION#")
                )
        if "LastEvaluatedKey" not in page:
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    held = 0
    for conversation_id, ids in sorted(by_conversation.items()):
        if not apply:
            continue
        try:
            table.update_item(
                Key={"PK": f"PROJECT#{project_id}", "SK": f"CONVERSATION#{conversation_id}"},
                UpdateExpression="ADD question_ids :ids",
                ConditionExpression="attribute_exists(SK)",
                ExpressionAttributeValues={":ids": ids},
            )
            held += 1
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    count = held if apply else len(by_conversation)
    return {"conversations": count, "questions": sum(len(i) for i in by_conversation.values())}
