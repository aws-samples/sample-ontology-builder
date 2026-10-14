from datetime import UTC, datetime

import pytest

from application.knowledge.knowledge_store import publish_version
from core.knowledge.model import Concept, KnowledgeSnapshot


@pytest.fixture
def project(app, client, as_user):
    id = client.post("/projects", json={"name": "Registry tools"}, headers=as_user("alice")).json()[
        "id"
    ]
    snapshot = KnowledgeSnapshot(
        project_id=id,
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        metrics=[],
        concepts=[
            Concept(
                name="customer", label="Customer", description="A person who purchases products"
            )
        ],
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        snapshot,
        origin="test",
        applied="approved",
        replaces=None,
    )
    return id


def test_asset_export_excludes_physical_bindings_and_import_requires_review(
    project, client, as_user
):
    base = f"/projects/{project}/knowledge/review"
    exported = client.post(
        base + "/assets/export",
        headers=as_user("alice"),
        json={"title": "Customers", "selected": {"concepts": ["customer"]}},
    )
    assert exported.status_code == 200, exported.text
    asset = exported.json()["asset"]
    definition = asset["definitions"][0]
    assert not {"source", "bindings", "identifiers", "project_id"}.intersection(definition)
    imported = client.post(base + "/assets/import", headers=as_user("alice"), json=asset)
    assert imported.status_code == 200, imported.text
    assert len(imported.json()["candidate_ids"]) == 1
    again = client.post(base + "/assets/import", headers=as_user("alice"), json=asset)
    assert again.json()["candidate_ids"] == imported.json()["candidate_ids"]
    assert client.get(base + "/cases", headers=as_user("alice")).json()["items"]
    asset["definitions"][0]["description"] = "Different"
    rejected = client.post(base + "/assets/import", headers=as_user("alice"), json=asset)
    assert rejected.status_code == 422, rejected.text


def test_automation_is_off_without_reviewed_policy_and_cannot_publish_semantic_guesses(
    project, client, as_user
):
    base = f"/projects/{project}/knowledge/review"
    result = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": False}
    )
    assert result.status_code == 200 and result.json()["applied"] == 0
    refused = client.put(
        base + "/automation",
        headers=as_user("alice"),
        json={"enabled": True, "kinds": ["concept"], "scopes": [{}], "evaluation_key": "untrusted"},
    )
    assert refused.status_code == 422


def test_asset_versions_are_immutable(project, client, as_user):
    base = f"/projects/{project}/knowledge/review"
    first = client.post(
        base + "/assets/export",
        headers=as_user("alice"),
        json={
            "title": "Customers",
            "selected": {"concepts": ["customer"]},
        },
    ).json()["asset"]
    second = client.post(
        base + "/assets/export",
        headers=as_user("alice"),
        json={
            "title": "Customers v2",
            "selected": {"concepts": ["customer"]},
            "asset_id": first["id"],
            "expected_version": 1,
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["asset"]["version"] == 2
    stale = client.post(
        base + "/assets/export",
        headers=as_user("alice"),
        json={
            "title": "Stale",
            "selected": {"concepts": ["customer"]},
            "asset_id": first["id"],
            "expected_version": 1,
        },
    )
    assert stale.status_code == 409


def test_human_comparison_is_scoped_versioned_and_does_not_merge(project, app, client, as_user):
    from application.knowledge.expansion_comparisons import compare_basis
    from core.knowledge.edit import ConceptAdd

    registry = app.state.expansion_registry

    def observe(name, scope):
        return registry.observe(
            project,
            ConceptAdd(name=name, label="Customer account", description="Customer account holder"),
            source_kind="person",
            source_id="alice",
            content_version="1",
            locator=name,
            extractor="test",
            run_id=name,
            knowledge_version=1,
            scope=scope,
        )

    a, b = observe("account_holder", {}), observe("crm_customer", {"system": "CRM"})
    base = f"/projects/{project}/knowledge/review"
    payload = {
        "other_candidate_id": b.id,
        "basis": compare_basis(registry, project, a.id, b.id),
        "reason": "Separate CRM scope",
        "relation": "possible_same",
    }
    refused = client.post(
        base + f"/candidates/{a.id}/comparison-decisions", headers=as_user("alice"), json=payload
    )
    assert refused.status_code == 422
    payload["relation"] = "different_scope"
    stored = client.post(
        base + f"/candidates/{a.id}/comparison-decisions", headers=as_user("alice"), json=payload
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["revision"] == 1
    stale = client.post(
        base + f"/candidates/{a.id}/comparison-decisions", headers=as_user("alice"), json=payload
    )
    assert stale.status_code == 409
    assert registry.candidate(project, a.id).id != registry.candidate(project, b.id).id
    assert app.state.knowledge.pointer(project) == 1
    outsider = client.get(base + f"/candidates/{a.id}/suggestions", headers=as_user("bob"))
    assert outsider.status_code in (403, 404)


def test_zero_positive_predictions_cannot_enable_automation(project, app, client, as_user):
    from application.knowledge.expansion_suggestions import MATCHER_VERSION

    report = {
        "project_id": project,
        "reviewed_by": "alice",
        "matcher": MATCHER_VERSION,
        "precision": 1.0,
        "labelled": 10,
        "positive_labels": 5,
        "predicted_same": 0,
        "same_recall": 0,
        "false_same": 0,
    }
    key = app.state.expansion_registry.artifact(project, report)
    result = client.put(
        f"/projects/{project}/knowledge/review/automation",
        headers=as_user("alice"),
        json={"enabled": True, "kinds": ["concept"], "scopes": [{}], "evaluation_key": key},
    )
    assert result.status_code == 422


def test_automation_attaches_only_exact_available_uncontested_support(
    project, app, client, as_user
):
    from application.documents.document_store import analysis_key, original_key
    from application.knowledge.expansion_suggestions import MATCHER_VERSION
    from core.documents.model import Document
    from core.knowledge.edit import ConceptAdd

    document = Document(
        id="support",
        project_id=project,
        name="support.md",
        media_type="text/markdown",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        analysis_version=1,
    )
    app.state.documents.put(document)
    app.state.document_files.put_json(analysis_key(project, document.id, 1), "{}")
    app.state.document_files.write(original_key(document), b"Customer definition", "text/markdown")
    registry = app.state.expansion_registry

    def observe(description, run):
        return registry.observe(
            project,
            ConceptAdd(
                name="customer",
                label="Customer",
                description=description,
                source="document:support",
            ),
            source_kind="document",
            source_id="support",
            content_version="1",
            locator=run,
            extractor="test",
            run_id=run,
            knowledge_version=1,
            references=["document:support#analysis-1/segment-0"],
        )

    observe("A person who purchases products", "same")
    report = {
        "project_id": project,
        "reviewed_by": "alice",
        "matcher": MATCHER_VERSION,
        "precision": 1.0,
        "labelled": 10,
        "positive_labels": 5,
        "predicted_same": 5,
        "same_recall": 1.0,
        "false_same": 0,
    }
    key = registry.artifact(project, report)
    base = f"/projects/{project}/knowledge/review"
    policy = client.put(
        base + "/automation",
        headers=as_user("alice"),
        json={"enabled": True, "kinds": ["concept"], "scopes": [{}], "evaluation_key": key},
    )
    assert policy.status_code == 200, policy.text
    app.state.published = lambda *args: None
    preview = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": True}
    )
    assert preview.status_code == 200 and len(preview.json()["items"]) == 1, preview.text
    assert app.state.knowledge.pointer(project) == 1
    applied = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": False}
    )
    assert applied.status_code == 200 and applied.json()["applied"] == 1, applied.text
    replay = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": False}
    )
    assert replay.json()["applied"] == 0
    observe("A person who purchases products", "more")
    observe("A person registered with marketing", "conflict")
    contested = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": False}
    )
    assert contested.status_code == 200 and contested.json()["applied"] == 0
