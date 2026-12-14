from datetime import UTC, datetime

import boto3
import pytest
from moto import mock_aws

from adapters.persistence.expansion_store import DynamoExpansionRepository
from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
from application.artifacts import InMemoryArtifactStore
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.knowledge_store import KnowledgeVersion, VersionConflict
from core.knowledge.edit import TermAdd
from core.knowledge.model import TermKnowledge


@pytest.fixture(params=["memory", "dynamo"])
def repository(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryExpansionRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="expansion",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoExpansionRepository("expansion")


def test_rows_are_project_scoped_and_conditional_updates_are_atomic(repository):
    repository.transact("p", {"a": None, "b": None}, {"a": {"n": 1}, "b": {"n": 1}})
    assert repository.get("other", "a") is None
    with pytest.raises(ExpansionConflict):
        repository.transact("p", {"a": 2, "b": 1}, {"a": {"n": 2}, "b": {"n": 2}})
    assert repository.get("p", "b").data == {"n": 1}
    repository.transact("p", {"a": 1}, {"a": {"n": 2}})
    assert repository.get("p", "a").revision == 2


def test_each_write_moves_the_project_s_registry_revision_once_written_a_refused_one_not(
    repository,
):
    """What a reader keeps a read of the rows by (question_runner._definitions_held): each
    write moves it, read as it is now (DynamoDB: consistently, for every process); a write
    refused moves nothing; another project's is its own, and no page of rows reads it."""
    assert repository.revision("p") == 0
    repository.transact("p", {"a": None}, {"a": {"n": 1}})
    written = repository.revision("p")
    assert written > 0
    repository.transact("p", {"a": 1}, {}, {"a"})
    deleted = repository.revision("p")
    assert deleted > written
    with pytest.raises(ExpansionConflict):
        repository.transact("p", {"a": 1}, {"a": {"n": 2}})
    assert repository.revision("p") == deleted
    assert repository.revision("other") == 0
    assert repository.page("p", "", 100) == ([], None)


def test_reconciliation_writes_check_the_active_knowledge_in_the_same_transaction(repository):
    current = [1]
    if isinstance(repository, DynamoExpansionRepository):

        def point(version):
            repository._table.put_item(
                Item={"PK": "PROJECT#p", "SK": "KNOWLEDGE#active", "version": version}
            )
    else:
        repository.knowledge_version = lambda project: current[0] if project == "p" else None

        def point(version):
            current[0] = version

    point(1)
    repository.transact("p", {"case": None}, {"case": {"state": "open"}}, knowledge_version=1)
    point(2)
    with pytest.raises(ExpansionConflict):
        repository.transact("p", {"case": 1}, {"case": {"state": "resolved"}}, knowledge_version=1)
    assert repository.get("p", "case").data["state"] == "open"


@pytest.mark.parametrize("repository", ["dynamo"], indirect=True)
def test_pending_change_supersession_cannot_write_after_the_knowledge_changes(repository):
    from adapters.persistence.change_store import DynamoChangeRepository
    from application.knowledge.change_store import ChangeBusy, new_change_set
    from core.knowledge.edit import MetricUpdate

    changes = DynamoChangeRepository("expansion")
    pending = new_change_set(
        "p",
        [MetricUpdate(metric="old", label="Changed")],
        title="Old change",
        author="alice",
        base_version=1,
    )
    changes.put(pending)
    token = changes.claim("p", pending.id)
    repository._table.put_item(Item={"PK": "PROJECT#p", "SK": "KNOWLEDGE#active", "version": 3})
    with pytest.raises(ChangeBusy):
        changes.put(
            pending.model_copy(
                update={"status": "discarded", "superseded": {"knowledge_version": 2}}
            ),
            claimed=token,
        )
    assert changes.get("p", pending.id).status == "pending"
    changes.release("p", pending.id, token)


def test_replayed_observations_do_not_duplicate_candidates_or_sources(repository):
    registry = ExpansionRegistry(repository, InMemoryArtifactStore())
    change = TermAdd(
        term=TermKnowledge(
            term="Customer",
            meaning="Account holder",
            source="document:d",
            added_by="u",
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )

    def observe(source):
        return registry.observe(
            "p",
            change,
            source_kind="document",
            source_id=source,
            content_version="1",
            locator="statement",
            extractor="v1",
            run_id="r",
            knowledge_version=1,
        )

    a, b = observe("a"), observe("b")
    assert a.id == b.id
    assert observe("a").supports == 2
    cases, _ = registry.cases("p")
    assert len(cases) == 1
    first, following = registry.supports("p", a.id, limit=1, at=1)
    assert len(first) == 1 and following is None


# The pointer transaction is DynamoDB's: the store alone, not its stand-in.
@pytest.mark.parametrize("repository", ["dynamo"], indirect=True)
def test_dynamo_publication_checks_registry_generation_in_the_pointer_transaction(repository):
    repository.transact("p", {"SEMANTIC": None}, {"SEMANTIC": {}})
    knowledge = DynamoKnowledgeRepository("expansion")
    version = KnowledgeVersion(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        origin="test",
        applied="approved",
        snapshot_key="snapshot",
        ontology_key="ontology",
        mapping_key="mapping",
        tables=0,
        joins=0,
        metrics=0,
        valid_metrics=0,
        source_revision=0,
        registry_revision=1,
    )
    knowledge.claim(version)
    repository.transact("p", {"SEMANTIC": 1}, {"SEMANTIC": {}})
    with pytest.raises(VersionConflict):
        knowledge.activate(version, None)
    assert knowledge.pointer("p") is None
    knowledge.activate(version.model_copy(update={"registry_revision": 2}), None)
    assert knowledge.pointer("p") == 1


def test_new_candidates_do_not_write_a_project_wide_semantic_row(repository):
    registry = ExpansionRegistry(repository, InMemoryArtifactStore())
    from core.knowledge.edit import ConceptAdd

    candidates = []
    for i in range(8):
        candidates.append(
            registry.observe(
                "p",
                ConceptAdd(name=f"concept{i}", label=f"Concept {i}"),
                source_kind="person",
                source_id="owner",
                content_version="1",
                locator=str(i),
                extractor="test",
                run_id="r",
                knowledge_version=0,
            )
        )
    assert repository.get("p", "SEMANTIC") is None
    assert all(repository.get("p", "SEMANTIC#" + c.case_id).revision == 1 for c in candidates)


# The pointer transaction is DynamoDB's: the store alone, not its stand-in.
@pytest.mark.parametrize("repository", ["dynamo"], indirect=True)
def test_case_guard_survives_unrelated_candidates_but_refuses_its_own_changes(repository):
    repository.transact("p", {"SEMANTIC#case": None}, {"SEMANTIC#case": {}})
    knowledge = DynamoKnowledgeRepository("expansion")
    version = KnowledgeVersion(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        origin="test",
        applied="approved",
        snapshot_key="s",
        ontology_key="o",
        mapping_key="m",
        tables=0,
        joins=0,
        metrics=0,
        valid_metrics=0,
        registry_guards={"SEMANTIC#case": 1},
    )
    knowledge.claim(version)
    repository.transact("p", {"SEMANTIC#other": None}, {"SEMANTIC#other": {}})
    knowledge.activate(version, None)
    repository.transact("p", {"SEMANTIC#case": 1}, {"SEMANTIC#case": {}})
    with pytest.raises(VersionConflict):
        knowledge.activate(version.model_copy(update={"version": 2}), 1)
    assert knowledge.pointer("p") == 1
