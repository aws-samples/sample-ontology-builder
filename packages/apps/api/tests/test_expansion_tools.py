from datetime import UTC, datetime

import pytest

from application.knowledge.knowledge_store import publish_version
from core.knowledge.model import Concept, KnowledgeSnapshot


@pytest.fixture
def project(app, client, as_user, monkeypatch):
    monkeypatch.setattr(
        app.state,
        "connection_settings",
        app.state.connection_settings.model_copy(update={"knowledge_review_mode": "review"}),
    )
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
    assert client.get(base + "/cases", headers=as_user("alice")).json()["items"] == []
    assert client.get(base + "/cases?include_resolved=true", headers=as_user("alice")).json()[
        "items"
    ]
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


def test_large_assets_register_bounded_pages_and_resume_without_duplicate_supports(
    project, app, client, as_user
):
    from application.knowledge.expansion_assets import asset_digest
    from application.knowledge.expansion_models import DomainAsset

    asset = DomainAsset(
        id="asset-batch",
        version=1,
        title="Batch",
        description="",
        digest="",
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        definitions=[
            {
                "kind": "concept",
                "name": f"c{i}",
                "label": f"Concept {i}",
                "description": f"Definition {i}",
            }
            for i in range(45)
        ],
    )
    asset = asset.model_copy(update={"digest": asset_digest(asset)})
    body = asset.model_dump(mode="json")
    base = f"/projects/{project}/knowledge/review/assets/import"
    legacy = client.post(base, headers=as_user("alice"), json=body)
    assert legacy.status_code == 422
    registry = app.state.expansion_registry
    assert registry.records.get(project, "ASSET#asset-batch#00000001") is None
    first = client.post(base + "?start=0", headers=as_user("alice"), json=body)
    assert first.status_code == 200, first.text
    assert len(first.json()["candidate_ids"]) == 20 and first.json()["next"] == 20
    second = client.post(base + "?start=20", headers=as_user("alice"), json=body).json()
    repeated = client.post(base + "?start=20", headers=as_user("alice"), json=body).json()
    assert second["candidate_ids"] == repeated["candidate_ids"]
    assert all(registry.candidate(project, id).supports == 1 for id in repeated["candidate_ids"])
    last = client.post(base + "?start=40", headers=as_user("alice"), json=body).json()
    assert len(last["candidate_ids"]) == 5 and last["next"] is None
    assert app.state.knowledge.pointer(project) == 1


def test_reconciliation_recognizes_current_definition_without_hiding_an_alternative(
    project, app, client, as_user
):
    from core.knowledge.edit import ConceptAdd

    registry = app.state.expansion_registry

    def observe(description, run):
        return registry.observe(
            project,
            ConceptAdd(name="customer", label="Customer", description=description),
            source_kind="person",
            source_id="alice",
            content_version="1",
            locator=run,
            extractor="test",
            run_id=run,
            knowledge_version=1,
        )

    known = observe("A person who purchases products", "current")
    other = observe("An account registered in CRM", "other")
    response = client.post(
        f"/projects/{project}/knowledge/review/reconcile", headers=as_user("alice"), json={}
    )
    assert response.status_code == 200, response.text
    assert response.json()["matched"] == 1
    assert registry.candidate(project, known.id).status == "adopted"
    assert registry.candidate(project, other.id).status == "open"
    assert registry.review(project, known.case_id).state == "open"
    assert app.state.knowledge.pointer(project) == 1


def term_world(app, client, as_user, monkeypatch, synonyms):
    from packages.apps.api.tests.test_knowledge_evidence import world

    monkeypatch.setattr(
        app.state,
        "connection_settings",
        app.state.connection_settings.model_copy(update={"knowledge_review_mode": "review"}),
    )
    kept = world.__wrapped__(app, client, as_user)
    doc = kept.document("original")
    proposal = kept.proposal(
        [f"document:{doc.id}#analysis-1/segment-0"], name="Active", meaning="Paid in seven days"
    )
    change = proposal.changes[0].model_copy(
        update={"term": proposal.changes[0].term.model_copy(update={"synonyms": synonyms})}
    )
    proposal = proposal.model_copy(update={"changes": [change]})
    app.state.knowledge_changes.put(proposal)
    assert kept.apply(proposal).status_code == 200
    return kept


def test_term_support_automation_preserves_confirmed_aliases(app, client, as_user, monkeypatch):
    from application.knowledge.expansion_suggestions import MATCHER_VERSION
    from core.knowledge.edit import TermAdd
    from core.knowledge.model import TermKnowledge

    world = term_world(app, client, as_user, monkeypatch, ["Engaged customer"])
    doc = world.document("new-support")
    registry = app.state.expansion_registry
    registry.observe(
        world.project,
        TermAdd(
            term=TermKnowledge(
                term="Active",
                meaning="Paid in seven days",
                synonyms=[],
                source=f"document:{doc.id}",
                added_by="alice",
                added_at=datetime.now(UTC),
            )
        ),
        source_kind="document",
        source_id=doc.id,
        content_version="1",
        locator="term",
        extractor="test",
        run_id="new",
        knowledge_version=2,
        references=[f"document:{doc.id}#analysis-1/segment-0"],
    )
    report = registry.artifact(
        world.project,
        {
            "project_id": world.project,
            "reviewed_by": "alice",
            "matcher": MATCHER_VERSION,
            "precision": 1,
            "labelled": 10,
            "positive_labels": 5,
            "predicted_same": 5,
            "same_recall": 1,
            "false_same": 0,
        },
    )
    base = world.base + "/review"
    policy = client.put(
        base + "/automation",
        headers=as_user("alice"),
        json={"enabled": True, "kinds": ["term"], "scopes": [{}], "evaluation_key": report},
    )
    assert policy.status_code == 200, policy.text
    result = client.post(
        base + "/automation/run", headers=as_user("alice"), json={"dry_run": False}
    )
    assert result.status_code == 200 and result.json()["applied"] == 1, result.text
    assert world.snapshot().terms[0].synonyms == ["Engaged customer"]


def test_asset_term_aliases_survive_export_import_and_apply(app, client, as_user, monkeypatch):
    world = term_world(app, client, as_user, monkeypatch, ["Client", "Buyer"])
    base = world.base + "/review"
    export = client.post(
        base + "/assets/export",
        headers=as_user("alice"),
        json={"title": "Terms", "selected": {"terms": ["Active"]}},
    )
    assert export.status_code == 200, export.text
    asset = export.json()["asset"]
    assert asset["definitions"][0]["synonyms"] == ["Client", "Buyer"]
    response = client.post(base + "/assets/import", headers=as_user("alice"), json=asset)
    assert response.status_code == 200, response.text
    candidate = app.state.expansion_registry.candidate(
        world.project, response.json()["candidate_ids"][0]
    )
    import json

    stored = json.loads(app.state.artifacts.get_json(candidate.payload_key))
    assert stored["term"]["synonyms"] == ["Client", "Buyer"]
    case = app.state.expansion_registry.review(world.project, candidate.case_id)
    decision = client.post(
        base + f"/cases/{case.id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": case.revision,
            "selected": [
                {
                    "id": candidate.id,
                    "semantic_revision": candidate.semantic_revision,
                    "support_revision": candidate.support_revision,
                }
            ],
            "action": "adopt",
            "reason": "Reviewed aliases",
            "operation_id": "aliases",
        },
    )
    assert decision.status_code == 200, decision.text
    id = decision.json()["id"]
    reading = client.get(base + f"/decisions/{id}/impact", headers=as_user("alice"))
    assert reading.status_code == 200, reading.text
    applied = client.post(
        base + f"/decisions/{id}/apply",
        headers=as_user("alice"),
        json={key: reading.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    assert world.snapshot().terms[0].synonyms == ["Client", "Buyer"]
