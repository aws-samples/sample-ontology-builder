import json

import boto3
from moto import mock_aws

from adapters.execution.document_queue import SqsDocumentQueue
from application.documents.document_queue import QueueJob


@mock_aws
def test_jobs_are_queued_in_order_a_lane_a_message_group_and_a_turn_a_lane(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    boto3.client("dynamodb").create_table(
        TableName="t",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ["PK", "SK"]],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
    )
    url = boto3.client("sqs").create_queue(
        QueueName="documents.fifo", Attributes={"FifoQueue": "true"}
    )["QueueUrl"]
    sfn = boto3.client("stepfunctions")
    arn = sfn.create_state_machine(
        name="turns",
        definition=json.dumps({"StartAt": "S", "States": {"S": {"Type": "Succeed"}}}),
        roleArn="arn:aws:iam::123456789012:role/r",
    )["stateMachineArn"]
    queue = SqsDocumentQueue(url, "t", arn, lanes=2)
    tickets = queue.tickets(3)
    assert tickets == [1, 2, 3] and queue.tickets(1) == [4]
    jobs = [
        QueueJob(
            project_id="p", document_id=f"d{t}", started_at="2026-10-14T00:00:00+00:00", ticket=t
        )
        for t in tickets
    ]
    queue.send(jobs)
    got = boto3.client("sqs").receive_message(
        QueueUrl=url, MaxNumberOfMessages=10, AttributeNames=["MessageGroupId"]
    )["Messages"]
    groups = {json.loads(m["Body"])["document_id"]: m["Attributes"]["MessageGroupId"] for m in got}
    assert groups == {"d1": "documents-1", "d2": "documents-0", "d3": "documents-1"}
    # One turn started a lane the jobs are in.
    assert len(sfn.list_executions(stateMachineArn=arn)["executions"]) == 2
    assert queue.serving() == 0
    queue.serve(2)
    queue.serve(1)  # never back
    assert queue.serving() == 2


@mock_aws
def test_widths_are_shared_through_one_item_and_given_back(monkeypatch):
    from adapters.execution.document_queue import DynamoModelCalls

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    boto3.client("dynamodb").create_table(
        TableName="t",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ["PK", "SK"]],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
    )
    calls = DynamoModelCalls("t")
    assert calls.reserve("long", 3) == 30
    assert calls.reserve("short", 3) == 3
    assert calls.reserve("long", 3) == 27
    calls.release("short")
    assert calls.reserve("long", 3) == 30
