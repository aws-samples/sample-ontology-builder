from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.evaluation_improvements import DynamoImprovementRepository
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.change_store import rejection_key
from application.knowledge.evaluation_improvement_store import ImprovementStore
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.knowledge_store import KnowledgeVersion, VersionConflict


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="improvements",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        table = boto3.resource("dynamodb").Table("improvements")
        table.put_item(Item={"PK": "PROJECT#p", "SK": "META"})
        yield table


def test_late_writes_cannot_recreate_a_deleted_project_and_failed_artifacts_are_removed(database):
    files = InMemoryArtifactStore()
    store = ImprovementStore(DynamoImprovementRepository("improvements"), files)
    store.put("p", "PROPOSAL:a", {"id": "a", "state": "draft"}, None)
    with pytest.raises(ExpansionConflict):
        store.put("p", "PROPOSAL:a", {"id": "a", "state": "rejected"}, None)
    assert len(files._items) == 1
    assert store.get("other", "PROPOSAL:a") is None
    store.put("p", "PROPOSAL:a", {"id": "a", "state": "rejected"}, 1)
    assert [v["state"] for v in store.history("p", "PROPOSAL:a")] == ["rejected", "draft"]
    database.update_item(
        Key={"PK": "PROJECT#p", "SK": "META"},
        UpdateExpression="SET deleting_at=:at",
        ExpressionAttributeValues={":at": "now"},
    )
    with pytest.raises(ExpansionConflict):
        store.put("p", "PROPOSAL:a", {"id": "a", "state": "verified"}, 2)
    assert len(files._items) == 2
    assert store.get("p", "PROPOSAL:a")[1]["state"] == "rejected"


def test_publication_checks_real_evaluation_and_case_revisions_in_the_pointer_transaction(database):
    repository = DynamoKnowledgeRepository("improvements")

    def version(number):
        return KnowledgeVersion(
            project_id="p",
            version=number,
            created_at=datetime.now(UTC),
            origin="test",
            applied="approved",
            snapshot_key=f"s{number}",
            ontology_key="",
            mapping_key="",
            tables=0,
            joins=0,
            metrics=0,
            valid_metrics=0,
        )

    first, next_ = version(1), version(2)
    repository.claim(first)
    repository.activate(first, None)
    repository.claim(next_)
    database.put_item(Item={"PK": "PROJECT#p", "SK": "EVALRUN#run", "revision": 1})
    database.put_item(Item={"PK": "PROJECT#p", "SK": "EVALCASE#case", "revision": 2})
    next_.evaluation_guards = {"EVALRUN#run": 1, "EVALCASE#case": 1}
    with pytest.raises(VersionConflict):
        repository.activate(next_, 1)
    assert repository.active("p").version == 1
    database.put_item(Item={"PK": "PROJECT#p", "SK": "EVALCASE#case", "revision": 1})
    next_.evaluation_guards["EVALMETA#references"] = 0
    next_.registry_guards = {"SOURCE_BLOCK#doc": 0, "SOURCE_UNIT_BLOCK#unit": 0}
    next_.document_guards = {"doc": "original"}
    next_.rejection_guards = [("document:doc", "definition")]
    database.put_item(Item={"PK": "PROJECT#p", "SK": "DOCUMENT#doc", "document": "original"})
    for item in (
        {"SK": "EXPANSION#SOURCE_BLOCK#doc", "revision": 1},
        {"SK": "EXPANSION#SOURCE_UNIT_BLOCK#unit", "revision": 1},
        {"SK": "EVALMETA#references", "revision": 1},
        {"SK": "DOCUMENT#doc", "document": "replacement"},
        {"SK": rejection_key("document:doc", "definition"), "active": True},
    ):
        database.put_item(Item={"PK": "PROJECT#p", **item})
        with pytest.raises(VersionConflict):
            repository.activate(next_, 1)
        assert repository.active("p").version == 1
        database.delete_item(Key={"PK": "PROJECT#p", "SK": item["SK"]})
        database.put_item(Item={"PK": "PROJECT#p", "SK": "DOCUMENT#doc", "document": "original"})
    repository.activate(next_, 1)
    assert repository.active("p").version == 2
