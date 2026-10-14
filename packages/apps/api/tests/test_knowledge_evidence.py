from datetime import UTC, datetime

import pytest

from application.documents.collection_store import Collection
from application.documents.document_store import analysis_key, original_key
from application.knowledge import evidence
from application.knowledge.change_evidence import save as save_evidence
from application.knowledge.change_store import new_change_set
from application.knowledge.knowledge_store import load_snapshot, publish_version
from application.projects.access import Role
from core.documents.model import Document, DocumentSource
from core.knowledge.edit import MetricAdd, MetricDefinition, RelationTypeAdd, TermAdd, TermUpdate
from core.knowledge.model import (
    Concept,
    KnowledgeSnapshot,
    RelationType,
    TableKnowledge,
    TermKnowledge,
)


@pytest.fixture
def world(app, client, as_user):
    project = client.post("/projects", json={"name": "evidence"}, headers=as_user("alice")).json()[
        "id"
    ]
    state = app.state
    now = datetime.now(UTC)
    snapshot = KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=now,
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    publish_version(
        state.artifacts, state.knowledge, snapshot, origin="seed", applied="approved", replaces=None
    )
    state.published = lambda *args: None

    class World:
        def __init__(self):
            self.project, self.state = project, state
            self.base = f"/projects/{project}/knowledge"

        def document(self, id, source=None):
            document = Document(
                id=id,
                project_id=project,
                name=f"{id}.md",
                media_type="text/markdown",
                uploaded_by="alice",
                uploaded_at=now,
                status="analyzed",
                analysis_version=1,
                source=source,
            )
            state.documents.put(document)
            state.document_files.put_json(analysis_key(project, id, 1), "{}")
            state.document_files.write(original_key(document), b"definition", "text/markdown")
            return document

        def proposal(
            self, refs, name="Active", meaning="Paid in 7 days", origin=None, update=False
        ):
            term = TermKnowledge(
                term=name, meaning=meaning, source=refs[0], added_by="alice", added_at=now
            )
            proposal = new_change_set(
                project,
                [TermUpdate(term=name, meaning=meaning) if update else TermAdd(term=term)],
                title="definition",
                author="alice",
                base_version=state.knowledge.pointer(project),
                origin=origin or refs[0].split("#")[0],
                evidence_by_change={0: refs},
                evidence=refs,
            )
            state.knowledge_changes.put(proposal)
            return proposal

        def impact(self, proposal):
            return client.post(
                self.base + "/impact",
                json={"applies": [proposal.id], "run": False},
                headers=as_user("alice"),
            )

        def apply(self, proposal, reading=None):
            if reading is None:
                result = self.impact(proposal)
                assert result.status_code == 200, result.text
                reading = result.json()
            return client.post(
                self.base + f"/changes/{proposal.id}/apply",
                json={
                    "base_version": reading["base_version"],
                    "impact_token": reading["impact_token"],
                },
                headers=as_user("alice"),
            )

        def delete(self, document):
            return client.delete(
                f"/projects/{project}/documents/{document.id}", headers=as_user("alice")
            )

        def report(self, **params):
            response = client.get(self.base + "/evidence", params=params, headers=as_user("alice"))
            assert response.status_code == 200, response.text
            return response.json()

        def snapshot(self):
            return load_snapshot(state.artifacts, state.knowledge.active(project))

    return World()


def ref(document):
    return f"document:{document.id}#analysis-1/segment-0"


def test_deleting_one_source_preserves_other_support_then_opens_one_stable_review(world):
    a, b = world.document("a"), world.document("b")
    proposal = world.proposal([ref(a), ref(b)])
    assert world.apply(proposal).status_code == 200
    version = world.snapshot().version
    assert world.delete(a).status_code == 204
    supported = world.report(needs_review=False)["definitions"][0]
    assert (supported["status"], supported["available"], supported["total"]) == ("supported", 1, 2)
    assert {s["state"] for s in supported["sources"]} == {"withdrawn", "available"}
    assert world.report()["total"] == 0
    assert world.delete(b).status_code == 204
    report = world.report()
    assert report["total"] == 1
    item = report["definitions"][0]
    assert item["status"] == "needs_review"
    assert item["ownership"] == "document"  # Approval did not make it personally authored.
    assert item["definition"] == "Paid in 7 days"
    assert world.report()["definitions"][0]["review_id"] == item["review_id"]
    assert world.snapshot().version == version
    assert world.snapshot().terms[0].meaning == "Paid in 7 days"


def test_missing_pending_evidence_is_refused_by_impact_and_old_apply(world):
    a = world.document("a")
    proposal = world.proposal([ref(a)])
    reading = world.impact(proposal).json()
    assert world.delete(a).status_code == 204
    assert world.apply(proposal, reading).status_code == 409
    impact = world.impact(proposal)
    assert impact.status_code == 422
    assert impact.json()["detail"]["code"] == "knowledge.evidence_unavailable"
    assert impact.json()["detail"]["change_id"] == proposal.id
    assert world.state.knowledge_changes.get(world.project, proposal.id).status == "pending"
    assert not world.snapshot().terms


def test_delete_between_verification_and_activation_does_not_publish(world, monkeypatch):
    import knoria_api.knowledge_changes as changes

    a = world.document("a")
    proposal = world.proposal([ref(a)])
    reading = world.impact(proposal).json()

    def verify(*_):
        def run(before, after):
            assert world.delete(a).status_code == 204
            return after

        return run

    monkeypatch.setattr(changes, "_verify", verify)
    assert world.apply(proposal, reading).status_code == 409
    assert world.snapshot().version == 1
    assert world.state.knowledge_changes.get(world.project, proposal.id).status == "pending"


def test_personal_confirmation_preserves_definition_and_records_reason(world, client, as_user):
    a = world.document("a")
    assert world.apply(world.proposal([ref(a)])).status_code == 200
    assert world.delete(a).status_code == 204
    report = world.report()
    item = report["definitions"][0]
    body = {
        "target": item["target"],
        "review_id": item["review_id"],
        "version": report["version"],
        "source_revision": report["source_revision"],
        "reason": "The business owner confirms this definition.",
    }
    world.state.projects.add_member(world.project, "vera", Role.VIEWER)
    assert (
        client.post(world.base + "/evidence/retain", json=body, headers=as_user("vera")).status_code
        == 403
    )
    response = client.post(world.base + "/evidence/retain", json=body, headers=as_user("alice"))
    assert response.status_code == 200, response.text
    assert world.report()["total"] == 0
    assert world.report(needs_review=False)["definitions"][0]["status"] == "personal"
    assert world.snapshot().terms[0].meaning == "Paid in 7 days"
    ledger = evidence.read(world.state.artifacts, world.project, response.json()["version"])
    assert ledger.definitions["term:active"].reason == body["reason"]
    assert ledger.definitions["term:active"].decided_by == "alice"
    assert (
        client.post(
            world.base + "/evidence/retain", json=body, headers=as_user("alice")
        ).status_code
        == 409
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_synonym_edit_does_not_become_personal_but_definition_edit_does(
    world, client, as_user, legacy
):
    a = world.document("a")
    assert world.apply(world.proposal([ref(a)])).status_code == 200

    def edit(change):
        impact = client.post(
            world.base + "/impact",
            json={"changes": [change], "run": False},
            headers=as_user("alice"),
        ).json()
        return client.post(
            world.base + "/changes",
            json={
                "changes": [change],
                "apply": True,
                "base_version": impact["base_version"],
                "impact_token": impact["impact_token"],
            },
            headers=as_user("alice"),
        )

    assert (
        edit(
            {
                "kind": "term.update",
                "term": "Active",
                "meaning": "Paid in 7 days",
                "synonyms": ["Paying"],
            }
        ).status_code
        == 201
    )
    if legacy:
        for version in world.state.knowledge.list(world.project):
            world.state.artifacts.delete(evidence.key(world.project, version.version))
    assert world.delete(a).status_code == 204
    assert world.report()["definitions"][0]["ownership"] == "document"
    assert (
        edit({"kind": "term.update", "term": "Active", "meaning": "Paid in 30 days"}).status_code
        == 201
    )
    assert world.report()["total"] == 0
    assert world.report(needs_review=False)["definitions"][0]["ownership"] == "person"


def test_metric_full_form_relabel_preserves_document_authorship(
    world, client, as_user, monkeypatch
):
    import knoria_api.knowledge_changes as changes

    monkeypatch.setattr(changes, "_verify", lambda *_: lambda before, after: after)
    initial = world.snapshot()
    seeded = initial.model_copy(
        update={
            "version": 2,
            "tables": [
                TableKnowledge(
                    id="db.events",
                    source_id="s",
                    database="db",
                    name="events",
                    columns=[],
                )
            ],
        }
    )
    publish_version(
        world.state.artifacts,
        world.state.knowledge,
        seeded,
        origin="seed",
        applied="approved",
        replaces=initial.version,
    )
    a = world.document("metric")
    proposal = new_change_set(
        world.project,
        [
            MetricAdd(
                table="db.events",
                name="counted",
                definition=MetricDefinition(
                    label="Count",
                    aggregation="count",
                ),
            )
        ],
        title="Metric",
        author="alice",
        base_version=2,
        origin=f"document:{a.id}",
        evidence_by_change={0: [ref(a)]},
    )
    world.state.knowledge_changes.put(proposal)
    assert world.apply(proposal).status_code == 200
    # The same shape as web metricUpdate(), including the unchanged calculation.
    form = {
        "kind": "metric.update",
        "metric": "db.events.counted",
        "label": "Events",
        "description": "",
        "synonyms": ["Occurrences"],
        "aggregation": "count",
        "filters": [],
        "clear_target": True,
        "clear_time": True,
    }
    reading = client.post(
        world.base + "/impact", json={"changes": [form], "run": False}, headers=as_user("alice")
    ).json()
    applied = client.post(
        world.base + "/changes",
        json={
            "changes": [form],
            "apply": True,
            "base_version": reading["base_version"],
            "impact_token": reading["impact_token"],
        },
        headers=as_user("alice"),
    )
    assert applied.status_code == 201, applied.text
    assert world.delete(a).status_code == 204
    item = world.report()["definitions"][0]
    assert item["target"] == "metric:db.events.counted"
    assert (item["ownership"], item["status"]) == ("document", "needs_review")


@pytest.mark.parametrize("difference", ["domain", "range", "description", None])
def test_only_matching_relation_definitions_can_supply_another_source(world, difference):
    initial = world.snapshot()
    seeded = initial.model_copy(
        update={
            "version": 2,
            "concepts": [
                Concept(name=name, label=name) for name in ("person", "product", "organization")
            ],
        }
    )
    publish_version(
        world.state.artifacts,
        world.state.knowledge,
        seeded,
        origin="seed",
        applied="approved",
        replaces=initial.version,
    )
    a, b = world.document("original"), world.document("other")
    for document in (a, b):
        relation = RelationType(
            name="works_for",
            label="Works for",
            domain="person",
            range="organization",
            description="Employment",
            source=f"document:{document.id}",
        )
        if document.id == b.id and difference:
            relation = relation.model_copy(
                update={
                    difference: "Different meaning" if difference == "description" else "product"
                }
            )
        proposal = new_change_set(
            world.project,
            [RelationTypeAdd(relation=relation)],
            title="Relation",
            author="alice",
            base_version=world.snapshot().version,
            origin=f"document:{document.id}",
            evidence_by_change={0: [ref(document)]},
        )
        world.state.knowledge_changes.put(proposal)
        response = world.apply(proposal)
        assert response.status_code == 200, response.text
    assert world.delete(a).status_code == 204
    relation = world.report(needs_review=False)["definitions"][0]
    assert relation["target"] == "relation_type:works_for"
    assert relation["available"] == (0 if difference else 1)
    assert relation["status"] == ("needs_review" if difference else "supported")


def test_missing_original_is_not_supported_by_an_analysis_file(world):
    a = world.document("original")
    assert world.apply(world.proposal([ref(a)])).status_code == 200
    world.state.document_files.delete_prefix(original_key(a))
    assert world.state.document_files.stat(analysis_key(world.project, a.id, 1)) is not None
    item = world.report()["definitions"][0]
    assert item["status"] == "needs_review"
    assert (item["sources"][0]["state"], item["sources"][0]["missing_part"]) == (
        "missing",
        "original",
    )


def test_delete_racing_with_reanalysis_returns_conflict_and_keeps_original(world, monkeypatch):
    from application.documents.document_queue import queued
    from application.documents.knowledge_input import capture_basis

    a = world.document("race")
    documents = world.state.documents
    withdraw = documents.withdraw
    revision = world.state.knowledge.source_revision(world.project)

    def race(read):
        attempt = queued(
            read, 1, knowledge_basis=capture_basis(world.state.knowledge, world.project)
        )
        documents.start(attempt, read.status, expected=read)
        return withdraw(read)

    monkeypatch.setattr(documents, "withdraw", race)
    response = world.delete(a)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "document.busy"
    assert documents.get(world.project, a.id).status == "processing"
    assert documents.withdrawn(world.project, a.id) is None
    assert world.state.knowledge.source_revision(world.project) == revision
    assert world.state.document_files.stat(original_key(a)) is not None


def test_missing_full_evidence_cannot_be_applied_from_its_preview(world):
    from application.knowledge.change_evidence import store

    a = world.document("a")
    change = store(world.state.artifacts, world.proposal([ref(a)]))
    world.state.knowledge_changes.put(change)
    world.state.artifacts.delete(change.evidence_key)
    response = world.impact(change)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "knowledge.evidence_unavailable"
    assert world.snapshot().version == 1


def test_collection_exclusion_rechecks_support_and_stale_pending_review(world):
    records = world.state.document_collection_records
    head = records.put(
        Collection(
            id="c",
            project_id=world.project,
            name="Manual",
            created_by="alice",
            created_at=datetime.now(UTC),
        ),
        None,
    )
    a = world.document("a", DocumentSource(collection_id="c", import_id="i", path="a.md"))
    head = records.put(
        head.model_copy(update={"document_ids": [a.id], "active_import": "i"}), head.version
    )
    proposal = world.proposal([ref(a)], origin="collection:c:i")
    save_evidence(world.state.artifacts, world.project, proposal.id, {0: [ref(a)]})
    assert world.apply(proposal).status_code == 200
    pending = world.proposal([ref(a)], name="Other")
    reading = world.impact(pending).json()
    records.put(head.model_copy(update={"document_ids": []}), head.version)
    assert world.apply(pending, reading).status_code == 409
    item = world.report()["definitions"][0]
    assert item["sources"][0]["state"] == "excluded"
    assert world.state.documents.get(world.project, a.id) is not None


def test_full_evidence_beyond_preview_prevents_false_last_source_loss(world):
    documents = [world.document(f"doc-{i}") for i in range(25)]
    refs = [ref(d) for d in documents]
    proposal = world.proposal(refs[:24])
    save_evidence(world.state.artifacts, world.project, proposal.id, {0: refs})
    assert world.apply(proposal).status_code == 200
    # The persisted ChangeSet remains bounded, while the version keeps all 25 links.
    assert (
        len(world.state.knowledge_changes.get(world.project, proposal.id).evidence_by_change[0])
        == 24
    )
    for document in documents[:24]:
        world.state.documents.withdraw(document)
    assert world.report()["total"] == 0
    item = world.report(needs_review=False)["definitions"][0]
    assert (item["available"], item["total"]) == (1, 25)


def test_failed_file_purge_can_be_retried_without_reviving_evidence(world, monkeypatch):
    a = world.document("a")
    assert world.apply(world.proposal([ref(a)])).status_code == 200
    remove = world.state.document_files.delete_prefix

    def fail(_):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(world.state.document_files, "delete_prefix", fail)
    with pytest.raises(RuntimeError, match="storage unavailable"):
        world.delete(a)
    assert world.report()["definitions"][0]["status"] == "needs_review"
    epoch = world.state.knowledge.source_revision(world.project)
    monkeypatch.setattr(world.state.document_files, "delete_prefix", remove)
    assert world.delete(a).status_code == 204
    assert world.state.knowledge.source_revision(world.project) == epoch
    assert world.state.document_files.stat(original_key(a)) is None


def test_legacy_lineage_is_reconstructed_through_an_automatic_publish(world):
    a = world.document("a")
    assert world.apply(world.proposal([ref(a)])).status_code == 200
    # Simulate versions made before manifests; all existing ChangeSet ids stay intact.
    for version in world.state.knowledge.list(world.project):
        world.state.artifacts.delete(evidence.key(world.project, version.version))
    before = world.snapshot()
    after = before.model_copy(
        update={"version": 3, "analysis_runs": ["later"], "base_language": "en"}
    )
    publish_version(
        world.state.artifacts,
        world.state.knowledge,
        after,
        origin="translation",
        applied="automatic",
        replaces=before.version,
    )
    assert world.delete(a).status_code == 204
    item = world.report()["definitions"][0]
    assert item["ownership"] == "document"
    assert item["status"] == "needs_review"


def test_missing_legacy_decision_is_not_permanently_cached_or_assumed_personal(world):
    a = world.document("a")
    proposal = world.proposal([ref(a)])
    assert world.apply(proposal).status_code == 200
    version = world.snapshot().version
    world.state.artifacts.delete(evidence.key(world.project, version))
    change_key = (world.project, proposal.id)
    saved = world.state.knowledge_changes._items.pop(change_key)
    report = world.report()
    assert not report["complete"]
    assert report["definitions"][0]["status"] == "unverified"
    assert report["definitions"][0]["ownership"] == "unknown"
    world.state.knowledge_changes._items[change_key] = saved
    assert world.report()["total"] == 0
    assert world.report(needs_review=False)["definitions"][0]["status"] == "supported"


def test_evidence_paging_refuses_a_source_change_between_pages(world, client, as_user):
    a = world.document("a")
    for name in ("Active", "Paying"):
        assert world.apply(world.proposal([ref(a)], name=name)).status_code == 200
    report = world.report(needs_review=False, limit=1)
    assert report["next"] == 1
    assert world.delete(a).status_code == 204
    response = client.get(
        world.base + "/evidence",
        params={
            "needs_review": False,
            "start": 1,
            "limit": 1,
            "version": report["version"],
            "revision": report["source_revision"],
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 409


def test_reanalysis_does_not_retarget_a_pinned_citation(world):
    a = world.document("a")
    assert world.apply(world.proposal([ref(a)])).status_code == 200
    world.state.documents.put(a.model_copy(update={"analysis_version": 2}))
    world.state.document_files.put_json(analysis_key(world.project, a.id, 2), "{}")
    world.state.document_files.delete_prefix(analysis_key(world.project, a.id, 1))
    item = world.report()["definitions"][0]
    assert item["sources"][0]["analysis_version"] == 1
    assert item["sources"][0]["state"] == "missing"


def test_legacy_warehouse_history_does_not_download_every_snapshot(world, monkeypatch):
    state = world.state
    initial = state.knowledge.active(world.project)
    snapshot = world.snapshot()
    for number in range(2, 26):
        version = initial.model_copy(
            update={
                "version": number,
                "base_version": number - 1,
                "snapshot_key": f"legacy/v{number}/snapshot.json",
                "origin": f"analysis:run-{number}",
                "evidence_key": "",
            }
        )
        state.knowledge.claim(version)
        state.artifacts.put_json(
            version.snapshot_key, snapshot.model_copy(update={"version": number}).model_dump_json()
        )
        state.knowledge.activate(version, number - 1)
    reads = []
    original = state.artifacts.get_json

    def read(key):
        reads.append(key)
        return original(key)

    monkeypatch.setattr(state.artifacts, "get_json", read)
    assert world.report()["complete"]
    assert [key for key in reads if key.endswith("/snapshot.json")] == ["legacy/v25/snapshot.json"]


def test_an_intervening_different_definition_blocks_reuse_of_an_older_owner(world):
    a, b = world.document("a"), world.document("b")
    assert world.apply(world.proposal([ref(a)], meaning="A")).status_code == 200
    assert world.apply(world.proposal([ref(b)], meaning="B", update=True)).status_code == 200
    current = world.snapshot()
    restored = current.model_copy(
        update={
            "version": 4,
            "terms": [current.terms[0].model_copy(update={"meaning": "A"})],
        }
    )
    publish_version(
        world.state.artifacts,
        world.state.knowledge,
        restored,
        origin="analysis:restored",
        applied="approved",
        replaces=current.version,
    )
    item = world.report()["definitions"][0]
    assert item["status"] == "unverified"
    assert item["ownership"] == "unknown"
