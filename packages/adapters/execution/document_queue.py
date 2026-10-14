"""The analysis queue deployed: an SQS FIFO queue whose message groups are its lanes (one
by default), so one document a lane is analyzed at a time in the order asked
(application.documents.document_queue), its tickets an atomic counter beside the project
records, its turns taken by the DocumentQueue state machine (app-stack.ts).

A FIFO queue hands out no message of a group while one of it is taken and not deleted:
the state machine takes the next only once the document before has ended and its message
is deleted, whichever execution takes it. Sending starts an execution to take one; one
that finds the queue empty, or its document's turn still taken by another, ends."""

import json
import time
from collections.abc import Callable
from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.documents.document_queue import (
    WIDTH_LEASE_SECONDS,
    QueueJob,
    job_of,
    width_of,
)
from core.documents.model import Document

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {"SqsDocumentQueue": ("api", "worker"), "DynamoModelCalls": ("worker",)}

# A FIFO message group is a lane: its documents one at a time, in order. A document's
# lane is its ticket's, so lanes fill evenly (KNORIA_DOCUMENT_LANES; 1: one line).
GROUP = "documents"
# The counter's item: in the project table, outside every project's partition (no
# project's erasure, scan or notification reads it).
COUNTER = {"PK": "QUEUE#documents", "SK": "TICKETS"}
# Messages SendMessageBatch takes at once.
BATCH = 10


class SqsDocumentQueue:
    def __init__(
        self, queue_url: str, table_name: str, dispatcher_arn: str, lanes: int = 1
    ) -> None:
        self._url, self._dispatcher = queue_url, dispatcher_arn
        self.lanes = max(1, lanes)
        self._sqs = boto3.client("sqs")
        self._sfn = boto3.client("stepfunctions")
        self._table = boto3.resource("dynamodb").Table(table_name)

    def tickets(self, count: int) -> list[int]:
        if count <= 0:
            return []
        found = self._table.update_item(
            Key=COUNTER,
            UpdateExpression="ADD issued :count",
            ExpressionAttributeValues={":count": count},
            ReturnValues="UPDATED_NEW",
        )
        last = int(found["Attributes"]["issued"])
        return list(range(last - count + 1, last + 1))

    def serving(self) -> int:
        item = self._table.get_item(Key=COUNTER, ConsistentRead=True).get("Item") or {}
        return int(item.get("serving", 0))

    def serve(self, ticket: int) -> None:
        try:
            self._table.update_item(
                Key=COUNTER,
                UpdateExpression="SET serving = :ticket",
                ConditionExpression="attribute_not_exists(serving) OR serving < :ticket",
                ExpressionAttributeValues={":ticket": ticket},
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def send(self, jobs: list[QueueJob]) -> None:
        for at in range(0, len(jobs), BATCH):
            entries: list[dict[str, Any]] = [
                {
                    "Id": str(n),
                    "MessageBody": job.model_dump_json(),
                    "MessageGroupId": f"{GROUP}-{job.ticket % self.lanes}",
                    "MessageDeduplicationId": job.dedupe,
                }
                for n, job in enumerate(jobs[at : at + BATCH])
            ]
            sent = self._sqs.send_message_batch(QueueUrl=self._url, Entries=entries)
            if sent.get("Failed"):
                raise RuntimeError(f"document queue refused {len(sent['Failed'])} job(s)")
        # A turn for each lane the jobs are in: whatever execution takes a lane's next
        # job; one more ends at once (its lane's job is taken, or none is left).
        for _ in range(min(self.lanes, len(jobs))):
            self._sfn.start_execution(stateMachineArn=self._dispatcher, input="{}")


class DynamoModelCalls:
    """The stage's model calls at once (document_queue.ModelCalls) in one item beside the
    tickets: each running document's width and until when it holds it, written with the
    item's revision so two waves reserving at once do not both take what is left."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)
        self.KEY = {"PK": "QUEUE#documents", "SK": "MODEL_CALLS"}

    def _write(self, change: Callable[[dict[str, tuple[int, float]]], int | None]) -> int | None:
        for _ in range(8):
            item = self._table.get_item(Key=self.KEY, ConsistentRead=True).get("Item") or {}
            revision = int(item.get("revision", 0))
            held = {
                d: (int(v["w"]), float(v["until"]))
                for d, v in json.loads(str(item.get("held", "{}"))).items()
            }
            now = time.time()
            held = {d: v for d, v in held.items() if v[1] > now}
            result = change(held)
            try:
                self._table.put_item(
                    Item={
                        **self.KEY,
                        "held": json.dumps({d: {"w": w, "until": u} for d, (w, u) in held.items()}),
                        "revision": revision + 1,
                    },
                    ConditionExpression="attribute_not_exists(revision) OR revision = :seen",
                    ExpressionAttributeValues={":seen": revision},
                )
                return result
            except ClientError as error:
                if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
        return None

    def reserve(self, document: str, floor: int) -> int:
        def take(held: dict[str, tuple[int, float]]) -> int:
            width = width_of(held, document, floor, time.time())
            held[document] = (width, time.time() + WIDTH_LEASE_SECONDS)
            return width

        # Contended past its retries: the floor alone, which never goes past the bound.
        return self._write(take) or floor

    def release(self, document: str) -> None:
        self._write(lambda held: held.pop(document, None) and None)


class QueuedDocumentStarter:
    """The API's DocumentAnalysisStarter: a document's ticket, then its job queued."""

    def __init__(self, queue: SqsDocumentQueue) -> None:
        self.queue = queue

    def ticket(self) -> int:
        return self.queue.tickets(1)[0]

    def start(self, document: Document) -> None:
        self.queue.send([job_of(document)])

    def serving(self) -> int:
        return self.queue.serving()
