from datetime import UTC, datetime

import pytest

from application.documents.collection_store import Collection, CollectionImport
from application.documents.collections import prefix
from application.documents.document_store import original_key, save_analysis
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import DocumentAnalysis, DocumentSource, DocumentStatement, Evidence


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

    return kept, document, analyze


def test_collection_list_marks_pending_and_applied_and_refuses_an_old_reading(
    review_world,
    client,
    as_user,
):
    import json

    world, document, analyze = review_world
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
