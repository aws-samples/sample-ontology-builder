from datetime import UTC, datetime

import pytest

from application.documents.collection_store import Collection, CollectionImport
from application.documents.collections import prefix
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import original_key, save_analysis
from application.knowledge.knowledge_store import publish_version
from application.projects.access import Role
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import DocumentAnalysis, DocumentSource, DocumentStatement, Evidence
from core.knowledge.model import Concept


@pytest.fixture
def review_world(app, client, as_user):
    from packages.apps.api.tests.test_knowledge_evidence import world

    kept = world.__wrapped__(app, client, as_user)
    document = kept.document("review")
    text = "Profile means seven days. Profile means thirty days."
    kept.state.document_files.write(original_key(document), text.encode(), "text/markdown")
    document = document.model_copy(
        update={
            "file_version": kept.state.document_files.stat(original_key(document)).version,
        }
    )
    kept.state.documents.put(document)
    pipeline = DocumentPipeline(
        kept.state.documents,
        kept.state.document_files,
        kept.state.artifacts,
        kept.state.knowledge,
        kept.state.knowledge_changes,
        "fake",
        query_factory=None,
        model_client=None,
    )

    def analyze(version=1, meaning="Profile means seven days."):
        current = kept.state.documents.get(kept.project, document.id).model_copy(
            update={
                "analysis_version": version,
            }
        )
        kept.state.documents.put(current)
        at = text.index(meaning)
        analysis = DocumentAnalysis(
            project_id=kept.project,
            document_id=document.id,
            version=version,
            created_at=datetime.now(UTC),
            model="fake",
            prompt_version="fake",
            statements=[
                DocumentStatement(
                    id="s",
                    kind="definition",
                    term="Profile",
                    text=meaning,
                    evidence=Evidence(segment=0, start=at, end=at + len(meaning), quote=meaning),
                )
            ],
        )
        save_analysis(kept.state.document_files, analysis)
        return current, analysis

    def propose(version=1, meaning="Profile means seven days."):
        current, analysis = analyze(version, meaning)
        return pipeline._propose(current, analysis, kept.snapshot())

    return kept, document, analyze, propose


def test_remembered_exclusion_survives_reanalysis_and_unrelated_knowledge_then_can_be_cleared(
    review_world,
    client,
    as_user,
):
    world, _, _, propose = review_world
    [id] = propose()
    response = client.post(
        world.base + f"/changes/{id}/discard",
        json={
            "remember": True,
            "reason": "This is not the business definition.",
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 200, response.text
    assert propose(2) == []
    current = world.snapshot()
    publish_version(
        world.state.artifacts,
        world.state.knowledge,
        current.model_copy(
            update={
                "version": current.version + 1,
                "concepts": [Concept(name="unrelated", label="Unrelated")],
            }
        ),
        origin="other",
        applied="approved",
        replaces=current.version,
    )
    assert propose(3) == []
    assert propose(4, "Profile means thirty days.")
    remembered = client.get(world.base + "/changes/remembered", headers=as_user("alice")).json()[
        "items"
    ]
    assert len(remembered) == 1 and remembered[0]["change_id"] == id
    item = remembered[0]
    reopened = client.post(
        world.base + "/changes/remembered/reopen",
        json={
            "scope": item["scope"],
            "key": item["key"],
            "change_id": id,
        },
        headers=as_user("alice"),
    )
    assert reopened.status_code == 200
    assert propose(5)
    assert world.state.knowledge_changes.get(world.project, id).status == "discarded"


def test_ordinary_withdrawal_is_not_a_permanent_rejection(review_world, client, as_user):
    world, _, _, propose = review_world
    [id] = propose()
    assert (
        client.post(world.base + f"/changes/{id}/discard", headers=as_user("alice")).status_code
        == 200
    )
    [new] = propose(2)
    assert new != id
    assert (
        client.get(world.base + "/changes/remembered", headers=as_user("alice")).json()["items"]
        == []
    )


@pytest.fixture(params=["memory", "dynamo"])
def rejection_world(review_world, request, monkeypatch):
    world, _, _, propose = review_world
    [id] = propose()
    if request.param == "memory":
        yield world, id
        return
    import boto3
    from moto import mock_aws

    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="review-race",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        knowledge = DynamoKnowledgeRepository("review-race")
        active = world.state.knowledge.active(world.project)
        knowledge.claim(active)
        knowledge.activate(active, None)
        changes = DynamoChangeRepository("review-race")
        changes.put(world.state.knowledge_changes.get(world.project, id))
        world.state.knowledge, world.state.knowledge_changes = knowledge, changes
        yield world, id


def test_a_changed_definition_or_a_racing_publication_cannot_install_stale_rejection(
    rejection_world,
    client,
    as_user,
    monkeypatch,
):
    world, id = rejection_world
    changes = world.state.knowledge_changes
    put = changes.put

    def race(change, claimed=None):
        if change.rejection:
            current = world.snapshot()
            publish_version(
                world.state.artifacts,
                world.state.knowledge,
                current.model_copy(
                    update={
                        "version": current.version + 1,
                        "concepts": [Concept(name="other", label="Other")],
                    }
                ),
                origin="race",
                applied="approved",
                replaces=current.version,
            )
        return put(change, claimed)

    monkeypatch.setattr(changes, "put", race)
    result = client.post(
        world.base + f"/changes/{id}/discard",
        json={
            "remember": True,
            "reason": "Do not repeat",
        },
        headers=as_user("alice"),
    )
    assert result.status_code == 409
    assert changes.get(world.project, id).status == "pending"
    assert changes.rejections(world.project)[0] == []
    monkeypatch.setattr(changes, "put", put)
    retry = client.post(
        world.base + f"/changes/{id}/discard",
        json={"remember": True, "reason": "Do not repeat"},
        headers=as_user("alice"),
    )
    assert retry.status_code == 200, retry.text


def test_a_viewer_cannot_install_memory_even_for_their_own_proposal(review_world, client, as_user):
    world, _, _, propose = review_world
    [id] = propose()
    world.state.projects.add_member(world.project, "viewer", Role.VIEWER)
    change = world.state.knowledge_changes.get(world.project, id)
    world.state.knowledge_changes.put(change.model_copy(update={"author": "viewer"}))
    result = client.post(
        world.base + f"/changes/{id}/discard",
        json={
            "remember": True,
            "reason": "No",
        },
        headers=as_user("viewer"),
    )
    assert result.status_code == 403
    assert world.state.knowledge_changes.get(world.project, id).status == "pending"


def test_collection_list_marks_pending_and_applied_and_refuses_an_old_reading(
    review_world,
    client,
    as_user,
):
    import json

    world, document, analyze, _ = review_world
    document = document.model_copy(
        update={
            "source": DocumentSource(
                collection_id="c",
                import_id="i",
                path="review.md",
                fingerprint="content-reader",
            )
        }
    )
    world.state.documents.put(document)
    records = world.state.document_collection_records
    records.put(
        Collection(
            id="c",
            project_id=world.project,
            name="Manual",
            created_by="alice",
            created_at=datetime.now(UTC),
            active_import="i",
            document_ids=[document.id],
        ),
        None,
    )
    item = records.put_import(
        CollectionImport(
            id="i",
            collection_id="c",
            project_id=world.project,
            created_by="alice",
            created_at=datetime.now(UTC),
            phase="review",
        ),
        None,
    )
    doc, analysis = analyze()
    groups = proposal_groups([(doc, analysis)])
    world.state.document_files.put_json(
        prefix(world.project, "c", "i") + "/proposals.json",
        json.dumps(groups),
    )
    path = f"/projects/{world.project}/document-collections/imports/i"
    page = client.get(path + "?part=proposals", headers=as_user("alice")).json()
    [group] = page["items"]
    selected = {group["id"]: group["alternatives"][0]["id"]}
    made = client.post(
        path + "/proposals",
        json={
            "version": item.version,
            "selections": selected,
            "review_token": page["review_token"],
        },
        headers=as_user("alice"),
    )
    assert made.status_code == 200, made.text
    id = made.json()["change_ids"][0]
    waiting = client.get(path + "?part=proposals", headers=as_user("alice")).json()
    assert waiting["items"] == [] and waiting["counts"]["pending"] == 1
    refused = client.post(
        world.base + f"/changes/{id}/discard",
        json={
            "remember": True,
            "reason": "Do not repeat this definition",
        },
        headers=as_user("alice"),
    )
    assert refused.status_code == 200, refused.text
    hidden = client.get(path + "?part=proposals", headers=as_user("alice")).json()
    assert hidden["items"] == [] and hidden["counts"]["rejected"] == 1
    decision = refused.json()["rejection"]
    assert (
        client.post(
            world.base + "/changes/remembered/reopen",
            json={
                "scope": decision["scope"],
                "key": decision["key"],
                "change_id": id,
            },
            headers=as_user("alice"),
        ).status_code
        == 200
    )
    refreshed = client.get(path + "?part=proposals", headers=as_user("alice")).json()
    restored = client.post(
        path + "/proposals",
        json={
            "version": records.get_import(world.project, "i").version,
            "selections": selected,
            "review_token": refreshed["review_token"],
        },
        headers=as_user("alice"),
    )
    assert restored.status_code == 200, restored.text
    id = restored.json()["change_ids"][0]
    assert world.apply(world.state.knowledge_changes.get(world.project, id)).status_code == 200
    applied = client.get(
        path + "?part=proposals&include_resolved=true", headers=as_user("alice")
    ).json()
    assert applied["items"][0]["alternatives"][0]["state"] == "applied"
    stale = client.post(
        path + "/proposals",
        json={
            "version": records.get_import(world.project, "i").version,
            "selections": selected,
            "review_token": page["review_token"],
        },
        headers=as_user("alice"),
    )
    assert stale.status_code == 409
