"""The analysis queue deployed: an SQS FIFO queue whose message groups are its lanes (one
by default), so one document a lane is analyzed at a time in the order asked
(application.documents.document_queue), its tickets an atomic counter beside the project
records, its turns taken by the DocumentQueue state machine (app-stack.ts).

A FIFO queue hands out no message of a group while one of it is taken and not deleted:
the state machine takes the next only once the document before has ended and its message
is deleted, whichever execution takes it. Sending starts an execution to take one; one
that finds the queue empty, or its document's turn still taken by another, ends."""

from typing import Any

import boto3
from botocore.exceptions import ClientError

from application.documents.document_queue import QueueJob, job_of
from core.documents.model import Document

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {"SqsDocumentQueue": ("api", "worker")}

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
