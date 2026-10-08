"""Conversations and the questions asked in them, answers included."""

import builtins
import hashlib
import json
import logging
import random
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, Self

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from pydantic import BaseModel, PrivateAttr, model_validator

from knoria_api.artifacts import ArtifactStore
from knoria_core.knowledge.model import STORED
from knoria_core.query.answer import Answer
from knoria_core.query.path import parallel_types

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "DynamoConversationRepository": ("answerer", "api"),
    "DynamoQuestionRepository": ("answerer", "api", "steward", "worker"),
    "hold_in_conversations": ("operator",),  # knoria_ops hold-conversations
}


log = logging.getLogger(__name__)

# DynamoDB refuses an item over 400 KB (its names and values in UTF-8 bytes). A question
# larger than this, its answer's rows and all, keeps its body in S3 and the item a key to
# it: stored at any size, rather than left running when its answer cannot be written.
INLINE_MOST = 350_000

# chat: not a question about the data (a greeting), replied to in words. split: asking
# independent computations, answered as its parts (Question.parts), each on its own.
# cancelled: stopped by its asker while it was answered (Question.cancel_requested).
QuestionStatus = Literal[
    "running",
    "answered",
    "needs_clarification",
    "clarified",
    "not_answerable",
    "failed",
    "chat",
    "split",
    "cancelled",
]


class QuestionChanged(Exception):
    """The question was written since it was read (its rev moved): read it again."""

    def __init__(self, project_id: str, question_id: str) -> None:
        super().__init__(f"question {question_id} of {project_id} was written since it was read")
        self.project_id, self.question_id = project_id, question_id


class ConversationMissing(Exception):
    """A question asked in a conversation that is not there: not written."""

    code = "question.conversation_missing"

    def __init__(self, project_id: str, conversation_id: str) -> None:
        super().__init__(f"[{self.code}] {project_id}: 대화 {conversation_id}가 없습니다.")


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
    # Each column's type as the engine said it, as an answer's (Answer.column_types).
    column_types: list[str] = []
    rows: list[list[str | None]] = []
    message: str = ""
    # When it was asked for: past its deadline unanswered, it failed (deadlines.py).
    started_at: datetime | None = None
    # More rows than an answer shows: its rows are the first of them, not compared.
    truncated: bool = False
    # Whether its result equals the QuerySpec answer's, compared as in the evaluation.
    same_as_answer: bool | None = None
    elapsed_ms: int = 0

    @model_validator(mode="after")
    def _types_parallel(self) -> Self:
        parallel_types(self.columns, self.column_types)
        return self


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
    # The paths tried before the one now trying that did not answer, in order.
    tried: list[str] = []
    # When the worker began it: its deadline counts from here, or from asked_at before
    # (an invoke can wait in Lambda's queue).
    started_at: datetime | None = None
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
    # A question split in parts (status split): the parts' ids, in order. A part: the
    # question it was split from. A part is asked at its question's time, in its
    # conversation, by its person: it reads that day and that history, and its scope.
    parts: list[str] = []
    parent_id: str = ""
    # The model it is answered with, picked by its asker among Settings.model_choices
    # when it was taken in; "": asked before a model was picked, answered by the default.
    model_id: str = ""
    # Its asker stopped it while it ran (cancel_question): the answer loop stops at its
    # next path or query, and the question ends cancelled.
    cancel_requested: bool = False
    # How many times it was written, as the store holds it: the item's own attribute,
    # never in the stored body nor what makes two questions the same (one owner). A put
    # names the rev it read, and one read before the last write is refused
    # (QuestionChanged). 0: not stored yet, or stored by a release before revs, which any
    # write may take. Kept by model_copy; a put that succeeds sets it on the question it
    # wrote, so its writer's next write names it.
    _rev: int = PrivateAttr(default=0)

    @property
    def rev(self) -> int:
        return self._rev

    def __eq__(self, other: object) -> bool:
        # The same question whichever write of the store it was read at.
        return isinstance(other, Question) and self.__dict__ == other.__dict__

    __hash__ = None  # type: ignore[assignment]

    def at_rev(self, rev: int) -> Self:
        """This question as the store's write `rev` holds it."""
        copied = self.model_copy()
        copied._rev = rev
        return copied


class QuestionRepository(Protocol):
    def put(self, question: Question) -> None: ...
    def get(self, project_id: str, question_id: str) -> Question | None: ...
    def list(self, project_id: str, limit: int) -> builtins.list[Question]:
        """Newest first."""

    def in_conversation(self, project_id: str, conversation_id: str) -> builtins.list[Question]:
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
        key = (question.project_id, question.id)
        stored = self._questions.get(key)
        if stored is not None and stored.rev and stored.rev != question.rev:
            raise QuestionChanged(question.project_id, question.id)
        question._rev += 1
        self._questions[key] = question.model_copy()

    def get(self, project_id: str, question_id: str) -> Question | None:
        found = self._questions.get((project_id, question_id))
        return found.model_copy() if found else None

    def settle_overdue(self, read: Question, settled: Question) -> bool:
        return _settled(self, read, settled)

    def list(self, project_id: str, limit: int) -> builtins.list[Question]:
        mine = [q for (p, _), q in self._questions.items() if p == project_id]
        return sorted(mine, key=lambda q: q.id, reverse=True)[:limit]

    def in_conversation(self, project_id: str, conversation_id: str) -> builtins.list[Question]:
        return sorted(
            (
                q
                for (p, _), q in self._questions.items()
                if p == project_id and q.conversation_id == conversation_id
            ),
            key=lambda q: q.asked_at,
        )


class InMemoryConversationRepository:
    """The DynamoDB store's stand-in for tests, held to it by test_store_contract.py:
    a stand-in that fails it is wrong, not the store."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Conversation] = {}

    def put(self, conversation: Conversation) -> None:
        self._items[(conversation.project_id, conversation.id)] = conversation

    def get(self, project_id: str, conversation_id: str) -> Conversation | None:
        return self._items.get((project_id, conversation_id))

    def of_user(self, project_id: str, user: str) -> list[Conversation]:
        mine = [c for (p, _), c in self._items.items() if p == project_id and c.created_by == user]
        return sorted(mine, key=lambda c: c.updated_at, reverse=True)


def _as_read(question: Question) -> dict[str, Any]:
    """The put's condition: the item is as `question` was read (its rev), or not there, or
    written by a release before revs."""
    return {
        "ConditionExpression": (
            "attribute_not_exists(SK) OR attribute_not_exists(rev) OR rev = :seen"
        ),
        "ExpressionAttributeValues": {":seen": question.rev},
    }


def _settled(questions: QuestionRepository, read: Question, settled: Question) -> bool:
    try:
        questions.put(settled.at_rev(read.rev))
    except QuestionChanged:
        return False
    return True


def update(
    questions: QuestionRepository,
    project_id: str,
    question_id: str,
    change: Callable[[Question], Question | None],
    *,
    tries: int = 3,
) -> Question | None:
    """`change` applied to the question as it is now, and written: read again and applied
    again when it was written in between, `tries` times. `change` sets only the fields
    its step owns, from the question it is given (never an older copy of it); None
    writes nothing. The question as written (None: not there, or nothing to write)."""
    for attempt in range(tries):
        current = questions.get(project_id, question_id)
        if current is None:
            return None
        changed = change(current)
        if changed is None:
            return None
        try:
            questions.put(changed)
        except QuestionChanged:
            if attempt + 1 == tries:
                raise
            _pause(attempt)
            continue
        return changed
    return None


def _pause(attempt: int) -> None:
    """Before reading again: longer each time, jittered (writers met each other)."""
    time.sleep(random.uniform(0, 0.05 * 2**attempt))


def stored_json(question: Question) -> str:
    """The question as it is stored: as served, and its answer's plan_crash record, which
    is never served (operators read it: knoria_ops fallthroughs)."""
    body = question.model_dump_json()
    crash = question.answer.plan_crash if question.answer is not None else None
    if crash is None:
        return body
    data = json.loads(body)
    data["answer"]["plan_crash"] = json.loads(crash.model_dump_json())
    return json.dumps(data, ensure_ascii=False)


def _without_rows(question: Question) -> str:
    """The item's `question` beside a body kept in S3: the question without its rows, for
    a release before bodies moved, which reads only the item. Without its answer when
    even that is too large."""
    kept = question.model_copy(
        update={
            "answer": question.answer and question.answer.model_copy(update={"rows": []}),
            "ontop": question.ontop and question.ontop.model_copy(update={"rows": []}),
        }
    )
    body = stored_json(kept)
    if len(body.encode()) > INLINE_MOST:
        body = kept.model_copy(update={"answer": None, "ontop": None}).model_dump_json()
    return body


class DynamoQuestionRepository:
    """PK PROJECT#{project}, SK QUESTION#{id}; ids sort by time. A question within
    INLINE_MOST bytes is the item's `question`. One over it is kept whole in `bodies`
    under its project's folder, the item holding `body_key` and, as its `question`, the
    question without its rows."""

    def __init__(self, table_name: str, bodies: ArtifactStore) -> None:
        self._dynamo = boto3.resource("dynamodb")
        self._table = self._dynamo.Table(table_name)
        self._bodies = bodies

    def put(self, question: Question) -> None:
        body = stored_json(question)
        item: dict[str, Any] = {
            "PK": f"PROJECT#{question.project_id}",
            "SK": f"QUESTION#{question.id}",
            "conversation_id": question.conversation_id,
        }
        if len(body.encode()) > INLINE_MOST:
            # Named by its content: two writes of one question never point at each
            # other's body. Written before the item, so the item never points at none.
            digest = hashlib.sha256(body.encode()).hexdigest()[:16]
            item["body_key"] = (
                f"projects/{question.project_id}/questions/{question.id}/{digest}.json"
            )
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
        return _settled(self, read, settled)

    def _put_alone(self, question: Question, item: dict[str, Any]) -> dict[str, Any]:
        try:
            put = self._table.put_item(Item=item, ReturnValues="ALL_OLD", **_as_read(question))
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
        found = self._body(item)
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
        old = self._table.get_item(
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
                    **_as_read(question),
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
        try:
            self._dynamo.meta.client.transact_write_items(TransactItems=writes)
        except ClientError as error:
            reasons = error.response.get("CancellationReasons") or []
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
        return Conversation.model_validate_json(item["conversation"]) if item else None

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
            found += [Conversation.model_validate_json(i["conversation"]) for i in page["Items"]]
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


def new_id(kind: str) -> str:
    # Microseconds: two questions of one second still sort in the order they were asked.
    return f"{kind}-{datetime.now(UTC):%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}"
