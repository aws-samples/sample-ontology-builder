import boto3
import pytest
from moto import mock_aws

from adapters.persistence.project_graph import DynamoGraphRepository
from application.knowledge.project_graph_store import (
    GraphChanged,
    Guard,
    InMemoryGraphRepository,
    partition,
)


@pytest.fixture(params=["memory", "dynamo"])
def store(request, monkeypatch):
    now = [1000]
    values = {}
    if request.param == "memory":
        repo = InMemoryGraphRepository(
            lambda g: values.get((g.pk, g.sk, g.field)),
            clock=lambda: now[0],
        )

        def set_value(value):
            values[("PROJECT#p", "DOCUMENT#guide", "document")] = value

        yield repo, now, set_value
    else:
        monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
        with mock_aws():
            boto3.client("dynamodb").create_table(
                TableName="project-graph",
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[
                    {"AttributeName": name, "AttributeType": "S"} for name in ("PK", "SK")
                ],
                KeySchema=[
                    {"AttributeName": "PK", "KeyType": "HASH"},
                    {"AttributeName": "SK", "KeyType": "RANGE"},
                ],
            )
            repo = DynamoGraphRepository("project-graph", writable=True, clock=lambda: now[0])

            def set_value(value):
                repo.table.put_item(
                    Item={
                        "PK": "PROJECT#p",
                        "SK": "DOCUMENT#guide",
                        "document": value,
                    }
                )

            yield repo, now, set_value


def test_original_input_is_checked_in_publish_even_with_a_current_worker(store):
    repo, _now, set_value = store
    set_value("A")
    guard = Guard("PROJECT#p", "DOCUMENT#guide", "document", "A")
    a = repo.claim("p", "guide", "input-A", "first", (guard,))
    repo.publish(a, "immutable/A.json")
    b = repo.claim("p", "guide", "input-A", "second", (guard,))
    set_value("B")
    with pytest.raises(GraphChanged):
        repo.publish(b, "immutable/stale-A.json")
    assert repo.get("p", "guide").artifact == "immutable/A.json"
    set_value("A")
    c = repo.claim("p", "guide", "restored-A", "third", (guard,))
    repo.publish(c, "immutable/restored-A.json")
    with pytest.raises(GraphChanged):
        repo.publish(b, "immutable/late-B.json")
    assert repo.get("p", "guide").artifact == "immutable/restored-A.json"


def test_expired_and_cancelled_workers_cannot_replace_last_good_output(store):
    repo, now, set_value = store
    set_value("A")
    guards = (Guard("PROJECT#p", "DOCUMENT#guide", "document", "A"),)
    first = repo.claim("p", "guide", "A", "first", guards)
    repo.publish(first, "immutable/A.json")
    expired = repo.claim("p", "guide", "B", "second", guards, lease_seconds=1)
    now[0] += 2
    with pytest.raises(GraphChanged):
        repo.publish(expired, "immutable/B.json")
    cancelled = repo.claim("p", "guide", "C", "third", guards)
    repo.cancel("p", "guide")
    with pytest.raises(GraphChanged):
        repo.publish(cancelled, "immutable/C.json")
    assert repo.get("p", "guide").artifact == "immutable/A.json"
    assert repo.get("other", "guide") is None
    assert repo.heads("other") == []
    assert len(repo.heads("p")) == 1


def test_writes_use_multiple_actual_partition_keys():
    keys = {partition("p", f"document-{index}") for index in range(1000)}
    assert len(keys) == 32
    assert all(key.startswith("PROJECT_GRAPH#p#") for key in keys)
