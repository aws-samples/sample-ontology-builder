from datetime import UTC, datetime

import pytest

from core.knowledge.edit import TermAdd
from core.knowledge.model import STORED, TermKnowledge


@pytest.fixture
def expansion_world(app, client, as_user, monkeypatch):
    from packages.apps.api.tests.test_knowledge_evidence import world

    kept = world.__wrapped__(app, client, as_user)
    monkeypatch.setattr(
        app.state,
        "connection_settings",
        app.state.connection_settings.model_copy(update={"knowledge_review_mode": "review"}),
    )
    document = kept.document("source")
    registry = app.state.expansion_registry

    def observe(meaning="Active in seven days", run="r1"):
        return registry.observe(
            kept.project,
            TermAdd(
                term=TermKnowledge(
                    term="Active customer",
                    meaning=meaning,
                    source=f"document:{document.id}",
                    added_by="alice",
                    added_at=datetime(2026, 10, 1, tzinfo=UTC),
                )
            ),
            source_kind="document",
            source_id=document.id,
            content_version="1",
            locator="statement-1",
            extractor="test",
            run_id=run,
            knowledge_version=1,
            references=[f"document:{document.id}#analysis-1/segment-0"],
        )

    return kept, observe


def selected(candidate):
    return [
        {
            "id": candidate.id,
            "semantic_revision": candidate.semantic_revision,
            "support_revision": candidate.support_revision,
        }
    ]


def test_unavailable_denominator_is_visible_blocked_and_recovers_when_restored(
    expansion_world, app, client, as_user
):
    from application.knowledge.expansion_basis import canonical_snapshot
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.edit import MetricAdd, MetricDefinition
    from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge

    world, _ = expansion_world
    current = world.snapshot().model_copy(
        update={
            "version": 2,
            "tables": [
                TableKnowledge(
                    id="db.things",
                    database="db",
                    name="things",
                    source_id="source",
                    columns=[ColumnKnowledge(name="id", type="bigint", role="identifier")],
                )
            ],
        }
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        current,
        origin="test",
        applied="approved",
        replaces=1,
    )
    canonical = canonical_snapshot(world.snapshot(), app.state.identifiers)
    candidate = app.state.expansion_registry.observe(
        world.project,
        MetricAdd(
            table=canonical.tables[0].id,
            name="new_ratio",
            definition=MetricDefinition(
                label="New ratio", aggregation="count", divide_by="metric_missing"
            ),
        ),
        source_kind="person",
        source_id="alice",
        content_version="1",
        locator="new ratio",
        extractor="test",
        run_id="test",
        knowledge_version=2,
    )
    base = f"/projects/{world.project}/knowledge/review"
    read = client.get(base + f"/cases/{candidate.case_id}", headers=as_user("alice")).json()
    assert read["candidates"][0]["applicability"] == {
        "applicable": False,
        "issues": [{"code": "missing_denominator", "reference": "metric_missing"}],
    }
    payload = {
        "revision": read["case"]["revision"],
        "selected": selected(candidate),
        "action": "adopt",
        "reason": "Checked",
        "operation_id": "ratio",
    }
    refused = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json=payload,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "knowledge.candidate_not_applicable"
    assert app.state.expansion_registry.candidate(world.project, candidate.id).status == "open"

    repaired = current.model_copy(
        update={
            "version": 3,
            "metrics": [
                MetricKnowledge(
                    id="metric_missing",
                    name="denominator",
                    label="Denominator",
                    table="db.things",
                    aggregation="count",
                    target_column=None,
                    time_column=None,
                )
            ],
        }
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        repaired,
        origin="test",
        applied="approved",
        replaces=2,
    )
    read = client.get(base + f"/cases/{candidate.case_id}", headers=as_user("alice")).json()
    assert read["candidates"][0]["applicability"] == {"applicable": True, "issues": []}
    accepted = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json=payload,
    )
    assert accepted.status_code == 200, accepted.text


def test_review_preserves_sources_and_publishes_only_after_impact_confirmation(
    expansion_world,
    app,
    client,
    as_user,
):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    detail = client.get(base + f"/cases/{candidate.case_id}", headers=as_user("alice"))
    assert detail.status_code == 200, detail.text
    prepared = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": detail.json()["case"]["revision"],
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "Use this definition",
            "operation_id": "op1",
        },
    )
    assert prepared.status_code == 200, prepared.text
    decision = prepared.json()
    assert world.state.knowledge.pointer(world.project) == 1
    assert world.state.knowledge_changes.pending(world.project) == []
    impact = client.get(base + f"/decisions/{decision['id']}/impact", headers=as_user("alice"))
    assert impact.status_code == 200, impact.text
    applied = client.post(
        base + f"/decisions/{decision['id']}/apply",
        headers=as_user("alice"),
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["state"] == "applied"
    assert world.snapshot().terms[0].meaning == "Active in seven days"
    assert world.report(needs_review=False)["definitions"][0]["ownership"] == "document"
    # A copied or not-yet-reviewed asset is not independent evidence of the
    # definition already published from this document.
    app.state.expansion_registry.observe(
        world.project,
        TermAdd.model_validate_json(
            app.state.artifacts.get_json(candidate.payload_key),
            context=STORED,
        ),
        source_kind="asset",
        source_id="copy",
        content_version="1",
        locator="definition",
        extractor="test",
        run_id="copy",
        knowledge_version=1,
    )
    removed = client.delete(
        f"/projects/{world.project}/documents/source",
        headers=as_user("alice"),
    )
    assert removed.status_code == 204, removed.text
    reopened = client.get(base + f"/cases/{candidate.case_id}", headers=as_user("alice")).json()
    assert reopened["case"]["state"] == "open"
    assert world.snapshot().terms[0].meaning == "Active in seven days"
    report = world.report()
    item = report["definitions"][0]
    retained = client.post(
        world.base + "/evidence/retain",
        headers=as_user("alice"),
        json={
            "target": item["target"],
            "review_id": item["review_id"],
            "version": report["version"],
            "source_revision": report["source_revision"],
            "reason": "The owner confirms this definition independently.",
        },
    )
    assert retained.status_code == 200, retained.text
    assert client.get(base + "/cases", headers=as_user("alice")).json()["items"] == []
    assert (
        client.get(base + f"/cases/{candidate.case_id}", headers=as_user("alice")).json()["case"][
            "state"
        ]
        == "resolved"
    )


def test_new_alternative_invalidates_prepared_decision(expansion_world, client, as_user):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    prepared = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": 1,
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "First definition",
            "operation_id": "op1",
        },
    ).json()
    impact = client.get(
        base + f"/decisions/{prepared['id']}/impact", headers=as_user("alice")
    ).json()
    observe("Active in thirty days", "r2")
    refused = client.post(
        base + f"/decisions/{prepared['id']}/apply",
        headers=as_user("alice"),
        json={key: impact[key] for key in ("base_version", "impact_token")},
    )
    assert refused.status_code == 409, refused.text
    assert world.state.knowledge.pointer(world.project) == 1


def test_rejection_memory_survives_support_addition_and_retry_is_idempotent(
    expansion_world,
    client,
    as_user,
):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    payload = {
        "revision": 1,
        "selected": selected(candidate),
        "action": "reject",
        "reason": "Not our definition",
        "operation_id": "same-request",
    }
    first = client.post(
        base + f"/cases/{candidate.case_id}/decisions", headers=as_user("alice"), json=payload
    )
    assert first.status_code == 200, first.text
    again = client.post(
        base + f"/cases/{candidate.case_id}/decisions", headers=as_user("alice"), json=payload
    )
    assert again.json()["id"] == first.json()["id"]
    assert observe(run="r2").status == "rejected"
    assert client.get(base + "/cases", headers=as_user("alice")).json()["items"] == []


@pytest.mark.parametrize("action", ["reject", "adopt"])
def test_a_document_whose_reading_is_rejected_is_there_no_more_for_what_is_computed_by_it(
    expansion_world, app, client, as_user, monkeypatch, action
):
    """What other documents' definitions are computed by of its words is read again
    (application/documents/documents_gone.py)."""
    world, observe = expansion_world
    candidate, gone = observe(), []
    monkeypatch.setattr(app.state, "documents_gone", gone.append)
    decided = client.post(
        f"/projects/{world.project}/knowledge/review/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": 1,
            "selected": selected(candidate),
            "action": action,
            "reason": "Reviewed",
            "operation_id": "same-request",
        },
    )
    assert decided.status_code == 200, decided.text
    assert gone == ([world.project] if action == "reject" else [])


def test_counterevidence_arriving_at_activation_is_atomically_refused(
    expansion_world,
    client,
    as_user,
    monkeypatch,
):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    decision = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": 1,
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "Reviewed",
            "operation_id": "race",
        },
    ).json()
    reading = client.get(
        base + f"/decisions/{decision['id']}/impact", headers=as_user("alice")
    ).json()
    activate = world.state.knowledge.activate

    def raced(version, replaces):
        observe("Active in thirty days", "late")
        return activate(version, replaces)

    monkeypatch.setattr(world.state.knowledge, "activate", raced)
    response = client.post(
        base + f"/decisions/{decision['id']}/apply",
        headers=as_user("alice"),
        json={key: reading[key] for key in ("base_version", "impact_token")},
    )
    assert response.status_code == 409, response.text
    assert world.state.knowledge.pointer(world.project) == 1
    assert world.state.knowledge_changes.pending(world.project) == []


def test_new_alternative_can_be_reviewed_after_invalidating_a_prepared_choice(
    expansion_world,
    app,
    client,
    as_user,
):
    world, observe = expansion_world
    candidate = observe()
    decisions = app.state.expansion_decisions
    from application.knowledge.expansion_models import ReviewedCandidate

    first = decisions.prepare(
        world.project,
        candidate.case_id,
        1,
        [ReviewedCandidate(**selected(candidate)[0])],
        "adopt",
        "First",
        "alice",
        "first",
        world.snapshot(),
        0,
    )
    alternative = observe("Active in thirty days", "r2")
    case = app.state.expansion_registry.review(world.project, candidate.case_id)
    assert case.state == "open"
    response = client.post(
        f"/projects/{world.project}/knowledge/review/cases/{case.id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": case.revision,
            "selected": selected(alternative),
            "action": "adopt",
            "reason": "Review new definition",
            "operation_id": "second",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] != first.id


def test_relation_requires_one_current_definition_per_missing_concept(
    expansion_world,
    app,
    client,
    as_user,
):
    from core.knowledge.edit import ConceptAdd, RelationTypeAdd
    from core.knowledge.model import RelationType

    world, _ = expansion_world
    registry = app.state.expansion_registry

    def observe(change, run):
        return registry.observe(
            world.project,
            change,
            source_kind="person",
            source_id="alice",
            content_version="1",
            locator=run,
            extractor="test",
            run_id=run,
            knowledge_version=1,
        )

    person = observe(ConceptAdd(name="person", label="Person", description="A human"), "p1")
    alternate = observe(ConceptAdd(name="person", label="Person", description="An employee"), "p2")
    organization = observe(
        ConceptAdd(name="organization", label="Organization", description="Employer"), "o"
    )
    relation = observe(
        RelationTypeAdd(
            relation=RelationType(
                name="works_for",
                label="Works for",
                domain="person",
                range="organization",
                description="Employment",
            )
        ),
        "r",
    )
    base = f"/projects/{world.project}/knowledge/review"
    payload = {
        "revision": 1,
        "selected": selected(relation),
        "action": "adopt",
        "reason": "Employment relationship",
        "operation_id": "relation",
    }
    missing = client.post(
        base + f"/cases/{relation.case_id}/decisions", headers=as_user("alice"), json=payload
    )
    assert missing.status_code == 422
    for candidate in (person, organization):
        choice = selected(candidate)[0]
        choice["case_revision"] = registry.review(world.project, candidate.case_id).revision
        payload["selected"].append(choice)
    # Two alternative definitions cannot silently collapse into one prerequisite.
    duplicate = dict(
        payload, selected=[*payload["selected"], dict(selected(alternate)[0], case_revision=2)]
    )
    refused = client.post(
        base + f"/cases/{relation.case_id}/decisions", headers=as_user("alice"), json=duplicate
    )
    assert refused.status_code == 422, refused.text
    prepared = client.post(
        base + f"/cases/{relation.case_id}/decisions", headers=as_user("alice"), json=payload
    )
    assert prepared.status_code == 200, prepared.text
    id = prepared.json()["id"]
    impact = client.get(base + f"/decisions/{id}/impact", headers=as_user("alice"))
    assert impact.status_code == 200, impact.text
    applied = client.post(
        base + f"/decisions/{id}/apply",
        headers=as_user("alice"),
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    assert len(world.snapshot().concepts) == 2 and len(world.snapshot().relation_types) == 1
    repeated = client.post(
        base + f"/decisions/{id}/apply",
        headers=as_user("alice"),
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert repeated.status_code == 200 and world.state.knowledge.pointer(world.project) == 2


def test_failed_apply_releases_own_lease_for_retry(
    expansion_world, app, client, as_user, monkeypatch
):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    prepared = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": 1,
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "Valid",
            "operation_id": "retry",
        },
    ).json()
    impact = client.get(
        base + f"/decisions/{prepared['id']}/impact", headers=as_user("alice")
    ).json()
    from application.knowledge.knowledge_store import VersionConflict

    activate = app.state.knowledge.activate

    def fail(*args, **kwargs):
        raise VersionConflict("Temporary race")

    monkeypatch.setattr(app.state.knowledge, "activate", fail)
    body = {key: impact[key] for key in ("base_version", "impact_token")}
    response = client.post(
        base + f"/decisions/{prepared['id']}/apply", headers=as_user("alice"), json=body
    )
    assert response.status_code == 409, response.text
    assert (
        app.state.expansion_registry.records.get(world.project, "APPLY#" + prepared["id"]) is None
    )
    monkeypatch.setattr(app.state.knowledge, "activate", activate)
    retry = client.post(
        base + f"/decisions/{prepared['id']}/apply", headers=as_user("alice"), json=body
    )
    assert retry.status_code == 200, retry.text


def test_explicit_review_can_publish_without_enabling_automatic_policy(
    expansion_world, app, client, as_user, monkeypatch
):
    world, observe = expansion_world
    candidate = observe()
    base = f"/projects/{world.project}/knowledge/review"
    decision = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": 1,
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "Prepared",
            "operation_id": "observe-only",
        },
    ).json()
    reading = client.get(
        base + f"/decisions/{decision['id']}/impact", headers=as_user("alice")
    ).json()
    monkeypatch.setattr(
        app.state,
        "connection_settings",
        app.state.connection_settings.model_copy(update={"knowledge_review_mode": "observe"}),
    )
    applied = client.post(
        base + f"/decisions/{decision['id']}/apply",
        headers=as_user("alice"),
        json={key: reading[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    assert world.state.knowledge.pointer(world.project) == 2
    assert app.state.connection_settings.knowledge_review_mode == "observe"


def prepare_review(world, candidate, client, as_user):
    base = f"/projects/{world.project}/knowledge/review"
    result = client.post(
        base + f"/cases/{candidate.case_id}/decisions",
        headers=as_user("alice"),
        json={
            "revision": world.state.expansion_registry.review(
                world.project, candidate.case_id
            ).revision,
            "selected": selected(candidate),
            "action": "adopt",
            "reason": "Reviewed",
            "operation_id": "prepared-test",
        },
    )
    assert result.status_code == 200, result.text
    return base, result.json()


def test_zero_support_revision_cannot_turn_a_deleted_document_into_personal_knowledge(
    expansion_world, client, as_user
):
    world, observe = expansion_world
    candidate = observe()
    assert (
        client.delete(
            f"/projects/{world.project}/documents/source", headers=as_user("alice")
        ).status_code
        == 204
    )
    body = {
        "revision": 1,
        "selected": [{**selected(candidate)[0], "support_revision": 0}],
        "action": "adopt",
        "reason": "Wrong source revision",
        "operation_id": "zero",
    }
    base = f"/projects/{world.project}/knowledge/review"
    refused = client.post(
        base + f"/cases/{candidate.case_id}/decisions", headers=as_user("alice"), json=body
    )
    assert refused.status_code == 422, refused.text
    _, decision = prepare_review(world, candidate, client, as_user)
    normal = client.get(base + f"/decisions/{decision['id']}/impact", headers=as_user("alice"))
    assert normal.status_code == 422
    assert world.state.knowledge.pointer(world.project) == 1


@pytest.mark.parametrize("fail_journal", [False, True])
def test_publication_completion_never_overwrites_a_later_rejection(
    expansion_world, app, client, as_user, monkeypatch, fail_journal
):
    from application.knowledge.expansion_store import ExpansionConflict

    world, observe = expansion_world
    candidate = observe()
    base, decision = prepare_review(world, candidate, client, as_user)
    reading = client.get(
        base + f"/decisions/{decision['id']}/impact", headers=as_user("alice")
    ).json()
    body = {key: reading[key] for key in ("base_version", "impact_token")}
    decisions = app.state.expansion_decisions
    from application.knowledge.expansion_models import ReviewedCandidate

    def reject_latest():
        case = app.state.expansion_registry.review(world.project, candidate.case_id)
        decisions.prepare(
            world.project,
            case.id,
            case.revision,
            [],
            "reopen",
            "Recheck",
            "alice",
            "reopen",
            world.snapshot(),
            0,
        )
        case = app.state.expansion_registry.review(world.project, candidate.case_id)
        return decisions.prepare(
            world.project,
            case.id,
            case.revision,
            [ReviewedCandidate(**selected(candidate)[0])],
            "reject",
            "New exclusion",
            "alice",
            "reject",
            world.snapshot(),
            0,
        )

    latest = []
    if fail_journal:
        transact = app.state.expansion_registry.records.transact

        def interrupted(project, expected, puts, deletes=None):
            if puts.get("DECISION#" + decision["id"], {}).get("state") == "applied":
                raise ExpansionConflict("Journal write interrupted")
            return transact(project, expected, puts, deletes)

        monkeypatch.setattr(app.state.expansion_registry.records, "transact", interrupted)
        failed = client.post(
            base + f"/decisions/{decision['id']}/apply", headers=as_user("alice"), json=body
        )
        assert failed.status_code == 409 and world.state.knowledge.pointer(world.project) == 2
        monkeypatch.setattr(app.state.expansion_registry.records, "transact", transact)
        latest.append(reject_latest())
    else:
        monkeypatch.setattr(app.state, "published", lambda *_: latest.append(reject_latest()))
    completed = client.post(
        base + f"/decisions/{decision['id']}/apply", headers=as_user("alice"), json=body
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["state"] == "applied"
    current = app.state.expansion_registry.candidate(world.project, candidate.id)
    case = app.state.expansion_registry.review(world.project, candidate.case_id)
    assert current.status == "rejected" and current.decision_id == latest[0].id
    assert case.current_decision == latest[0].id and case.state == "resolved"
    assert world.state.knowledge.pointer(world.project) == 2


def test_prepared_metric_clear_does_not_erase_a_later_edit(expansion_world, app, client, as_user):
    from application.knowledge.knowledge_store import publish_version
    from core.knowledge.edit import MetricAdd, MetricDefinition
    from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge

    world, _ = expansion_world
    snapshot = world.snapshot().model_copy(
        update={
            "version": 2,
            "tables": [
                TableKnowledge(
                    id="db.sales",
                    database="db",
                    name="sales",
                    source_id="s",
                    columns=[
                        ColumnKnowledge(name="amount", type="double"),
                        ColumnKnowledge(name="day", type="date"),
                        ColumnKnowledge(name="created", type="date"),
                    ],
                )
            ],
            "metrics": [
                MetricKnowledge(
                    id="db.sales.revenue",
                    table="db.sales",
                    name="revenue",
                    label="Revenue",
                    aggregation="sum",
                    target_column="amount",
                    time_column="day",
                )
            ],
        }
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        snapshot,
        origin="seed",
        applied="approved",
        replaces=1,
    )
    table = app.state.identifiers.table(world.project, "s", "db", "sales").id
    candidate = app.state.expansion_registry.observe(
        world.project,
        MetricAdd(
            table=table,
            name="revenue",
            definition=MetricDefinition(label="Revenue", aggregation="sum", target_column="amount"),
        ),
        source_kind="person",
        source_id="alice",
        content_version="1",
        locator="metric",
        extractor="test",
        run_id="r",
        knowledge_version=2,
    )
    base, decision = prepare_review(world, candidate, client, as_user)
    prepared = app.state.expansion_decisions.changes(world.project, decision["id"])
    assert prepared[0].changes[0].clear_time
    edited = snapshot.model_copy(
        update={
            "version": 3,
            "metrics": [snapshot.metrics[0].model_copy(update={"time_column": "created"})],
        }
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        edited,
        origin="other-editor",
        applied="approved",
        replaces=2,
    )
    refused = client.get(base + f"/decisions/{decision['id']}/impact", headers=as_user("alice"))
    assert refused.status_code == 409, refused.text
    assert world.snapshot().metrics[0].time_column == "created"


def test_unrelated_case_arrival_does_not_block_activation(
    expansion_world, app, client, as_user, monkeypatch
):
    world, observe = expansion_world
    candidate = observe()
    base, decision = prepare_review(world, candidate, client, as_user)
    reading = client.get(
        base + f"/decisions/{decision['id']}/impact", headers=as_user("alice")
    ).json()
    activate = app.state.knowledge.activate

    def raced(version, replaces):
        app.state.expansion_registry.observe(
            world.project,
            TermAdd(
                term=TermKnowledge(
                    term="Unrelated",
                    meaning="Another concept",
                    source="person:other",
                    added_by="other",
                    added_at=datetime.now(UTC),
                )
            ),
            source_kind="person",
            source_id="other",
            content_version="1",
            locator="other",
            extractor="test",
            run_id="other",
            knowledge_version=1,
        )
        return activate(version, replaces)

    monkeypatch.setattr(app.state.knowledge, "activate", raced)
    result = client.post(
        base + f"/decisions/{decision['id']}/apply",
        headers=as_user("alice"),
        json={key: reading[key] for key in ("base_version", "impact_token")},
    )
    assert result.status_code == 200, result.text
