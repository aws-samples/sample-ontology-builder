from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from uuid import UUID

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError

from adapters.persistence.document_collections import DynamoCollectionRepository
from adapters.persistence.document_store import DynamoDocumentReader, DynamoDocumentRepository
from adapters.persistence.expansion_store import DynamoExpansionRepository
from adapters.persistence.repository import DynamoProjectRepository
from application.documents.collection_store import Collection, InMemoryCollectionRepository
from application.documents.document_store import InMemoryDocumentRepository
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.projects import document_access
from application.projects.access import Role
from application.projects.document_access import (
    ACCESS_EPOCH,
    CHANGE_PREFIX,
    PREFIX,
    DocumentAccess,
    DocumentGrant,
    DocumentGrantChange,
)
from application.projects.repository import InMemoryProjectRepository, Project
from application.refusals import Refused
from core.documents.model import Document, DocumentSource
from core.query.firewall import EVERYTHING, DataScope


@pytest.fixture(params=["memory", "dynamo"])
def records(request, monkeypatch):
    if request.param == "memory":
        yield InMemoryExpansionRepository()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="document-access",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": key, "AttributeType": "S"} for key in ("PK", "SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield DynamoExpansionRepository("document-access")


@pytest.fixture
def access(records):
    projects = InMemoryProjectRepository()
    now = datetime.now(UTC)
    projects.create(Project("p", "Project", "", now, now), "alice")
    projects.add_member("p", "bob", Role.OWNER)
    for user in ("reader", "second"):
        projects.add_member("p", user, Role.VIEWER)
        projects.set_scope("p", user, DataScope(tables=frozenset()))
    service = DocumentAccess(projects, records)
    service.notifications = []
    service.on_changed = service.notifications.append
    return service


def changes(records):
    rows, following = records.page("p", CHANGE_PREFIX)
    assert following is None
    return sorted(
        (DocumentGrantChange.model_validate(row.data) for row in rows),
        key=lambda change: (change.target, change.revision),
    )


@pytest.mark.parametrize("target", ["document:guide", "collection:guides"])
def test_grant_and_revocation_keep_the_previous_decision_actor_time_and_reason(access, target):
    document = Document(
        id="guide",
        project_id="p",
        name="Guide",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        source=DocumentSource(collection_id="guides", import_id="import", path="guide.txt"),
    )
    assert not access.allows("p", "reader", document)
    started = datetime.now(UTC)
    access.set_grant("p", "alice", target, ["second", "reader", "reader"], "Approved", None)
    finished = datetime.now(UTC)
    [first] = changes(access.records)
    assert first.project_id == "p" and first.target == target and first.revision == 1
    assert first.before is None
    assert first.actor == first.after.decided_by == "alice"
    assert started <= first.at <= finished
    assert first.at.tzinfo == UTC
    assert first.after.readers == ("reader", "second") and first.after.reason == "Approved"
    assert access.allows("p", "reader", document)
    stored_first = access.records.page("p", CHANGE_PREFIX)[0]

    access.set_grant("p", "bob", target, [], "Access withdrawn", 1)
    kept, second = changes(access.records)
    assert kept == first
    assert second.id != first.id and second.revision == 2 and second.at >= first.at
    assert second.before == first.after
    assert second.actor == second.after.decided_by == "bob"
    assert second.after.readers == () and second.after.reason == "Access withdrawn"
    assert access.grants("p") == {target: second.after}
    assert not access.allows("p", "reader", document)
    assert access.allows("p", "alice", document)
    assert access.records.get("p", stored_first[0].key) == stored_first[0]
    assert access.records.get("p", ACCESS_EPOCH).revision == 2
    assert access.records.page("another-project", CHANGE_PREFIX)[0] == []
    assert access.notifications == ["p", "p"]
    assert access.changes("p", "alice", target) == [first, second]
    assert access.changes("p", "bob") == [first, second]


def test_grant_history_reads_every_page_and_filters_exact_targets_within_the_project(
    access, monkeypatch
):
    start = datetime(2026, 11, 8, tzinfo=UTC)
    grant = DocumentGrant(readers=("reader",), reason="Approved", decided_by="alice")
    history = [
        DocumentGrantChange(
            id=f"{i:032x}",
            project_id="p",
            target=(
                f"collection:other-{i}"
                if i < 102
                else "document:guidebook"
                if i == 102
                else "document:guide"
            ),
            revision=2 if i == 104 else 1,
            actor="alice",
            at=start + timedelta(seconds=min(i, 103)),
            before=grant if i == 104 else None,
            after=grant,
        )
        for i in range(105)
    ]
    # Insert backwards; the final two decisions share a time and must keep id order.
    for offset in range(0, len(history), 25):
        puts = {
            f"{CHANGE_PREFIX}{change.at.isoformat()}#{change.id}": change.model_dump(mode="json")
            for change in list(reversed(history))[offset : offset + 25]
        }
        access.records.transact("p", dict.fromkeys(puts), puts)
    foreign = history[-1].model_copy(update={"project_id": "other"})
    foreign_key = f"{CHANGE_PREFIX}{foreign.at.isoformat()}#{foreign.id}"
    access.records.transact(
        "other", {foreign_key: None}, {foreign_key: foreign.model_dump(mode="json")}
    )
    # A current head is independent of its historical audit; most targets no longer exist.
    access.records.transact(
        "p", {PREFIX + "document:guide": None}, {PREFIX + "document:guide": grant.model_dump()}
    )
    page = access.records.page
    cursors = []

    def observed(project, prefix, limit=50, after=""):
        cursors.append(after)
        return page(project, prefix, limit, after)

    monkeypatch.setattr(access.records, "page", observed)

    assert access.changes("p", "alice", "document:guide") == history[-2:]
    assert len(cursors) > 1 and cursors[0] == "" and cursors[1]
    assert access.changes("p", "alice", "document:absent") == []
    assert access.changes("p", "bob") == history
    assert access.changes("p", "alice", "collection:other-0") == history[:1]
    with pytest.raises(Refused) as refused:
        access.changes("other", "alice")
    assert refused.value.status_code == 404


def test_a_project_without_grant_history_has_no_invented_decisions(access):
    assert access.changes("p", "alice") == []


@pytest.mark.parametrize(("user", "status"), [("outsider", 404), ("reader", 403), ("editor", 403)])
def test_only_project_owners_can_read_grant_history(access, monkeypatch, user, status):
    access.projects.add_member("p", "editor", Role.EDITOR)

    def unread(*args, **kwargs):
        pytest.fail("Unauthorized audit history was read")

    monkeypatch.setattr(access.records, "page", unread)
    with pytest.raises(Refused) as refused:
        access.changes("p", user)
    assert refused.value.status_code == status


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"project_id": "another-project"}, ValueError),
        ({"actor": None}, ValidationError),
        ({"unexpected": "value"}, ValidationError),
    ],
)
def test_corrupt_grant_history_is_not_silently_returned_or_skipped(access, changes, error):
    access.set_grant("p", "alice", "document:guide", ["reader"], "Approved", None)
    [row], _ = access.records.page("p", CHANGE_PREFIX)
    access.records.transact("p", {row.key: row.revision}, {row.key: row.data | changes})

    with pytest.raises(error):
        access.changes("p", "alice", "document:guide")


def test_grant_history_rejects_an_unsupported_target(access):
    with pytest.raises(ValueError, match="document or collection target"):
        access.changes("p", "alice", "table:guide")


def test_an_existing_grant_without_an_audit_can_be_changed_without_inventing_its_history(access):
    key = PREFIX + "document:guide"
    before = {"readers": ["reader"], "reason": "Legacy decision", "decided_by": "alice"}
    access.records.transact("p", {key: None}, {key: before})

    access.set_grant("p", "bob", "document:guide", [], "Withdraw legacy access", 1)

    [change] = changes(access.records)
    assert change.revision == 2
    assert change.before.readers == ("reader",)
    assert change.before.reason == "Legacy decision"
    assert change.before.decided_by == "alice"
    assert change.after.readers == ()
    assert access.records.get("p", ACCESS_EPOCH).revision == 1


@pytest.mark.parametrize(
    ("actor", "readers", "status"),
    [("outsider", ["reader"], 404), ("reader", [], 403), ("alice", ["outsider"], 422)],
)
def test_rejected_access_decisions_leave_no_grant_epoch_or_audit(access, actor, readers, status):
    with pytest.raises(Refused) as refused:
        access.set_grant("p", actor, "document:guide", readers, "Requested", None)
    assert refused.value.status_code == status
    assert access.records.page("p", "")[0] == []
    assert access.notifications == []


@pytest.mark.parametrize("revision", [None, 2])
def test_a_stale_revision_does_not_create_a_successful_decision_record(access, revision):
    access.set_grant("p", "alice", "document:guide", ["reader"], "Approved", None)
    before = access.records.page("p", "")[0]

    with pytest.raises(ExpansionConflict):
        access.set_grant("p", "bob", "document:guide", [], "Stale withdrawal", revision)

    assert access.records.page("p", "")[0] == before
    assert access.notifications == ["p"]


@pytest.mark.parametrize("existing", [False, True])
def test_competing_changes_to_the_same_grant_audit_only_the_committed_revision(
    access, monkeypatch, existing
):
    if existing:
        access.set_grant("p", "alice", "document:guide", ["reader"], "Initial", None)
    access.notifications.clear()
    revision = 1 if existing else None
    transact = access.records.transact
    raced = False

    def race(*args, **kwargs):
        nonlocal raced
        if not raced:
            raced = True
            DocumentAccess(access.projects, access.records).set_grant(
                "p", "bob", "document:guide", ["second"], "Concurrent winner", revision
            )
        return transact(*args, **kwargs)

    monkeypatch.setattr(access.records, "transact", race)
    with pytest.raises(ExpansionConflict):
        access.set_grant("p", "alice", "document:guide", [], "Concurrent loser", revision)

    recorded = changes(access.records)
    assert len(recorded) == (2 if existing else 1)
    winner = recorded[-1]
    assert winner.actor == "bob" and winner.after.reason == "Concurrent winner"
    assert winner.before == (recorded[0].after if existing else None)
    assert access.grants("p")["document:guide"].readers == ("second",)
    assert access.records.get("p", ACCESS_EPOCH).revision == len(recorded)
    assert access.notifications == []


def test_another_targets_epoch_change_retries_without_duplicating_or_rebasing_the_audit(
    access, monkeypatch
):
    access.set_grant("p", "alice", "document:guide", ["reader"], "Initial", None)
    [initial] = changes(access.records)
    transact = access.records.transact
    raced = False

    def race(*args, **kwargs):
        nonlocal raced
        if not raced:
            raced = True
            DocumentAccess(access.projects, access.records).set_grant(
                "p", "bob", "collection:other", ["second"], "Other target", None
            )
        return transact(*args, **kwargs)

    monkeypatch.setattr(access.records, "transact", race)
    access.set_grant("p", "alice", "document:guide", [], "Withdrawn", 1)

    recorded = changes(access.records)
    assert len(recorded) == 3
    [withdrawal] = [change for change in recorded if change.after.reason == "Withdrawn"]
    assert withdrawal.revision == 2 and withdrawal.before == initial.after
    assert withdrawal.after.readers == ()
    assert access.records.get("p", ACCESS_EPOCH).revision == 3
    assert access.notifications == ["p", "p"]


def test_an_existing_audit_cannot_be_overwritten_and_its_collision_rolls_back_the_grant(
    access, monkeypatch
):
    fixed = datetime(2026, 11, 8, 1, tzinfo=UTC)
    monkeypatch.setattr(document_access, "datetime", SimpleNamespace(now=lambda tz: fixed))
    monkeypatch.setattr(document_access, "uuid4", lambda: UUID(int=1))
    access.set_grant("p", "alice", "document:guide", ["reader"], "Initial", None)
    before = access.records.page("p", "")[0]

    with pytest.raises(ExpansionConflict):
        access.set_grant("p", "bob", "document:guide", [], "Audit collision", 1)

    assert access.records.page("p", "")[0] == before
    assert access.notifications == ["p"]


KEPT = DataScope(tables=frozenset({"dw.sales"}))


@pytest.fixture
def members(records):
    """The projects as one deployment holds them, with the grants and the collections."""
    if isinstance(records, InMemoryExpansionRepository):
        projects, collections = InMemoryProjectRepository(), InMemoryCollectionRepository()
        documents = InMemoryDocumentRepository()
        projects.granted_documents = partial(
            document_access.granted, records, collections, documents
        )
    else:
        projects = DynamoProjectRepository("document-access")
        collections = DynamoCollectionRepository("document-access")
        documents = DynamoDocumentRepository("document-access")
    now = datetime.now(UTC)
    projects.create(Project("p", "Project", "", now, now), "alice")
    for user in ("reader", "second", "whole"):
        projects.add_member("p", user, Role.VIEWER)
    for user in ("reader", "second"):
        assert projects.set_scope("p", user, KEPT)
    return SimpleNamespace(
        projects=projects,
        collections=collections,
        documents=documents,
        memory=isinstance(records, InMemoryExpansionRepository),
        records=records,
        grant=DocumentAccess(projects, records).set_grant,
    )


def test_a_members_scope_says_the_documents_granted_them_as_they_are_now(members):
    projects, collections = members.projects, members.collections
    assert projects.scope_of("p", "reader") == KEPT
    held = collections.put(
        Collection(
            id="manuals",
            project_id="p",
            name="Manuals",
            created_by="alice",
            created_at=datetime.now(UTC),
            document_ids=["kept"],
            retained_document_ids=["before"],
            pending_document_ids=["coming"],
        ),
        None,
    )
    members.grant("p", "alice", "document:guide", ["reader"], "Approved", None)
    members.grant("p", "alice", "collection:manuals", ["reader"], "Approved", None)
    members.grant("p", "alice", "document:payroll", ["second"], "Approved", None)

    given = projects.scope_of("p", "reader")
    assert given.tables == KEPT.tables
    assert given.documents == {"document:guide", "collection:manuals"}
    read = ("guide", "kept", "before", "coming", "later", "payroll")
    assert [given.reads_document(d) for d in read] == [True, True, True, True, False, False]
    assert projects.scope_of("p", "second").documents == {"document:payroll"}
    # What a collection holds is read now: a document added since is theirs, and one of a
    # collection gone is not.
    collections.put(held.model_copy(update={"document_ids": ["kept", "later"]}), held.version)
    assert projects.scope_of("p", "reader").reads_document("later")

    members.grant("p", "alice", "document:guide", [], "Withdrawn", 1)
    members.grant("p", "alice", "collection:manuals", ["second"], "Withdrawn", 1)
    assert projects.scope_of("p", "reader") == KEPT
    assert projects.scope_of("p", "second").reads_document("kept")


def test_an_earlier_edition_of_a_page_is_read_as_its_collection_is(members, monkeypatch):
    """A page imported again with new text is another document, and what was approved from the
    one before is still of its collection. Asked of the documents once, and only when a
    document no collection holds is asked for."""
    projects, collections = members.projects, members.collections
    now = datetime.now(UTC)

    def page(id_: str, collection: str, before: list[str]) -> Document:
        return Document(
            id=id_,
            project_id="p",
            name=f"{id_}.md",
            media_type="text/markdown",
            uploaded_by="alice",
            uploaded_at=now,
            source=DocumentSource(
                collection_id=collection,
                import_id="i",
                path=f"{id_}.md",
                previous_document_ids=before,
            ),
        )

    for name, held in (("manuals", ["third"]), ("payroll", ["pay-2"])):
        collections.put(
            Collection(
                id=name,
                project_id="p",
                name=name,
                created_by="alice",
                created_at=now,
                document_ids=held,
            ),
            None,
        )
    assert members.documents.put_new(page("third", "manuals", ["second", "first"]))
    assert members.documents.put_new(page("pay-2", "payroll", ["pay-1"]))
    members.grant("p", "alice", "collection:manuals", ["reader"], "Approved", None)
    asked: list[str] = []
    listed = type(members.documents).list
    reader = InMemoryDocumentRepository if members.memory else DynamoDocumentReader

    def counted(self, project_id, **kw):
        asked.append(project_id)
        return listed(self, project_id, **kw)

    monkeypatch.setattr(reader, "list", counted)

    given = projects.scope_of("p", "reader")
    assert given.reads_document("third") and asked == []
    assert [given.reads_document(d) for d in ("first", "second", "pay-1", "pay-2", "gone")] == [
        True,
        True,
        False,
        False,
        False,
    ]
    assert asked == ["p"]
    # What is kept of a scope, and told apart from another's, is what they hold now.
    assert sorted(given.collected) == ["third"]
    # A document granted by itself is that one alone.
    members.grant("p", "alice", "document:pay-2", ["second"], "Approved", None)
    assert not projects.scope_of("p", "second").reads_document("pay-1")


def test_what_was_granted_is_no_part_of_the_scope_kept(members):
    projects = members.projects
    members.grant("p", "alice", "document:guide", ["reader"], "Approved", None)
    # A scope read and given back (a person editing its tables) keeps no grant of its own.
    given = projects.scope_of("p", "reader")
    assert given.documents
    assert projects.set_scope("p", "reader", given)
    members.grant("p", "alice", "document:guide", [], "Withdrawn", 1)
    assert projects.scope_of("p", "reader").documents == frozenset()
    assert {m.sub: m.scope.documents for m in projects.members("p")} == dict.fromkeys(
        ("alice", "reader", "second", "whole"), frozenset()
    )
    for change in projects.scope_changes("p", "reader"):
        assert change.before.documents == change.after.documents == frozenset()


def test_grants_that_cannot_be_read_are_no_leave_to_go_on_without_them(members, monkeypatch):
    def unread(*_args):
        raise RuntimeError("the table is not answering")

    monkeypatch.setattr(document_access, "grants_of", unread)
    with pytest.raises(RuntimeError, match="not answering"):
        members.projects.scope_of("p", "reader")
    # A member of all of the data reads every document: nothing is asked of the grants.
    assert members.projects.scope_of("p", "whole") == EVERYTHING


def test_what_a_person_reads_of_the_documents_names_a_collection_they_may_read_once():
    """As a text of the knowledge names what it is taken from: of a collection not theirs to
    read whole, each page of it that is."""
    now = datetime.now(UTC)

    def held(id: str, collection: str = "", imported: str = "") -> Document:
        source = (
            DocumentSource(collection_id=collection, import_id=imported, path=f"{id}.md")
            if collection
            else None
        )
        return Document(
            id=id,
            project_id="p",
            name=f"{id}.md",
            media_type="text/markdown",
            uploaded_by="alice",
            uploaded_at=now,
            status="analyzed",
            source=source,
        )

    documents = [
        held("alone"),
        held("page-1", "manuals", "i2"),
        held("page-2", "manuals", "i2"),
        held("page-3", "others", "i7"),
        held("page-4", "others", "i7"),
    ]
    assert document_access.sources_of(documents, EVERYTHING) == {
        "document:alone",
        "collection:manuals:i2",
        "collection:others:i7",
    }
    limited = DataScope(
        tables=frozenset({"d.t"}),
        documents=frozenset({"document:page-3", "collection:manuals", "document:page-1"}),
    )
    assert document_access.sources_of(documents, limited) == {
        "collection:manuals:i2",
        "document:page-3",
    }
    assert document_access.sources_of(documents, DataScope(tables=frozenset({"d.t"}))) == set()
    assert document_access.sources_of([], EVERYTHING) == set()
