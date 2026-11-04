from datetime import UTC, datetime

import pytest

from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_publication import publish_decision
from application.knowledge.expansion_store import ExpansionConflict
from application.knowledge.knowledge_store import load_snapshot, publish_version
from application.projects.source_store import CsvConfig, Source
from core.knowledge.edit import MetricUpdate, ProposalReject, apply_changes
from core.knowledge.model import MetricKnowledge
from core.tests.test_exclusion_scope_row import ANALYSED
from packages.application.tests.test_metric_readings import keep_readings
from packages.apps.api.tests.test_automatic_knowledge import _scoped
from packages.apps.api.tests.test_registration_case_views import confirmed_proposal


def world(app, client, as_user, legacy=False):
    headers = as_user("alice")
    project = client.post(
        "/projects", json={"name": "Effective decisions"}, headers=headers
    ).json()["id"]
    known = ANALYSED.model_copy(deep=True)
    known.project_id = project
    known.metrics = [
        MetricKnowledge(
            id="dw.sales.revenue",
            name="revenue",
            table="dw.sales",
            label="Revenue",
            aggregation="sum",
            target_column="amt",
            time_column=None,
        )
    ]
    if not legacy:
        known = _scoped(app, known)
    known = confirmed_proposal(known, "initial")
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        known,
        origin="initial",
        applied="approved",
        replaces=None,
    )
    keep_readings(app.state.expansion_records, known, "initial")
    intake = ExpansionIntake(
        app.state.expansion_registry,
        mode="review",
        identifiers=app.state.identifiers,
        knowledge=app.state.knowledge,
    )
    [candidate] = intake.analysis(known, "initial", known.tables[1].source_id)
    case = app.state.expansion_registry.candidate(project, candidate).case_id
    now = datetime.now(UTC)
    app.state.sources.put(
        Source(
            id=known.tables[1].source_id,
            project_id=project,
            name="Sales",
            kind="csv_upload",
            config=CsvConfig(glue_database="dw", tables=[]),
            created_at=now,
            updated_at=now,
        )
    )
    return project, known, f"/projects/{project}/knowledge", case, headers


def decide(client, root, case, headers, action, operation, select_deferred=False):
    detail = client.get(root + f"/review/cases/{case}", headers=headers).json()
    candidate = detail["candidates"][0]
    body = {
        "revision": detail["case"]["revision"],
        "action": action,
        "reason": "Reviewed this criterion",
        "operation_id": operation,
        "selected": [
            {key: candidate[key] for key in ("id", "semantic_revision", "support_revision")}
        ],
    }
    if action == "defer" and not select_deferred:
        body["selected"] = []
    return client.post(root + f"/review/cases/{case}/decisions", json=body, headers=headers), body


def reject(app, known):
    current = app.state.knowledge.active(known.project_id)
    latest = load_snapshot(app.state.artifacts, current)
    latest.metrics[0].proposed = known.metrics[0].proposed
    rejected = apply_changes(latest, [ProposalReject(metric=known.metrics[0].id)])
    rejected.version = current.version + 1
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        rejected,
        origin="rejected",
        applied="approved",
        replaces=current.version,
    )


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("deferred", [False, True, "selected"])
def test_snapshot_rejection_blocks_write_even_after_deferral(
    app, client, as_user, legacy, deferred
):
    project, known, root, case, headers = world(app, client, as_user, legacy)
    if deferred:
        response, _ = decide(client, root, case, headers, "defer", "defer", deferred == "selected")
        assert response.status_code == 200
    reject(app, known)
    response, _ = decide(client, root, case, headers, "adopt", "old-tab-adopt")
    assert response.status_code == 409, response.text
    shown = client.get(root + f"/review/cases/{case}", headers=headers).json()
    assert shown["case"]["state"] == "resolved"
    assert shown["candidates"][0]["status"] == "rejected"
    decisions = client.get(root + "/decisions?include_deferred=true", headers=headers).json()
    assert (decisions["total"], decisions["all_total"], decisions["deferred"]) == (0, 0, 0)
    assert app.state.knowledge.active(project).version == 2


@pytest.mark.parametrize("legacy", [False, True])
def test_explicit_reopen_allows_adoption_and_clears_only_active_decline(
    app, client, as_user, legacy
):
    project, known, root, case, headers = world(app, client, as_user, legacy)
    reject(app, known)
    reopened, _ = decide(client, root, case, headers, "reopen", "reconsider")
    assert reopened.status_code == 200, reopened.text
    prepared, _ = decide(client, root, case, headers, "adopt", "adopt-reopened")
    assert prepared.status_code == 200, prepared.text
    id = prepared.json()["id"]
    impact = client.get(root + f"/review/decisions/{id}/impact", headers=headers)
    assert impact.status_code == 200, impact.text
    applied = client.post(
        root + f"/review/decisions/{id}/apply",
        headers=headers,
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    latest = load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
    assert latest.metrics[0].aggregation == "avg"
    assert latest.metrics[0].declined == []
    historical = load_snapshot(app.state.artifacts, app.state.knowledge.get(project, 2))
    assert historical.metrics[0].declined[0].aggregation == "avg"
    # An older registry adoption must not override a later canonical rejection either.
    restored = apply_changes(latest, [MetricUpdate(metric=latest.metrics[0].id, aggregation="sum")])
    restored.version = latest.version + 1
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        restored,
        origin="manual-criterion",
        applied="approved",
        replaces=latest.version,
    )
    reject(app, known)
    refused, _ = decide(client, root, case, headers, "adopt", "reuse-old-adoption")
    assert refused.status_code == 409


def test_rejection_after_preparation_blocks_impact_apply_and_idempotent_prepare(
    app, client, as_user
):
    project, known, root, case, headers = world(app, client, as_user)
    prepared, body = decide(client, root, case, headers, "adopt", "prepared-before-rejection")
    assert prepared.status_code == 200, prepared.text
    id = prepared.json()["id"]
    impact = client.get(root + f"/review/decisions/{id}/impact", headers=headers)
    assert impact.status_code == 200, impact.text
    reject(app, known)
    assert client.get(root + f"/review/decisions/{id}/impact", headers=headers).status_code == 409
    assert (
        client.post(
            root + f"/review/cases/{case}/decisions", json=body, headers=headers
        ).status_code
        == 409
    )
    applied = client.post(
        root + f"/review/decisions/{id}/apply",
        headers=headers,
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 409, applied.text
    with pytest.raises(ExpansionConflict, match="Reopen"):
        publish_decision(
            app.state.expansion_decisions,
            project,
            id,
            app.state.knowledge,
            app.state.knowledge_changes,
            lambda *_: pytest.fail("Rejected computation reached publication"),
        )
    assert app.state.knowledge.active(project).version == 2


def test_reopen_receipt_does_not_override_a_later_identical_rejection(app, client, as_user):
    project, known, root, case, headers = world(app, client, as_user)
    reject(app, known)
    reopened, _ = decide(client, root, case, headers, "reopen", "first-reconsideration")
    assert reopened.status_code == 200
    reject(app, known)
    refused, _ = decide(client, root, case, headers, "adopt", "reuse-old-reopen")
    assert refused.status_code == 409
    assert app.state.knowledge.active(project).version == 3


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("selected,old_pointer", [(False, False), (True, False), (True, True)])
def test_deferral_preserves_reopen_and_can_still_publish(
    app, client, as_user, legacy, selected, old_pointer
):
    project, known, root, case, headers = world(app, client, as_user, legacy)
    reject(app, known)
    reopened, _ = decide(client, root, case, headers, "reopen", "reopen-before-deferral")
    assert reopened.status_code == 200
    registry = app.state.expansion_registry
    [candidate] = registry.candidates(project, case)[0]
    for number in range(2):
        deferred, _ = decide(client, root, case, headers, "defer", f"postpone-{number}", selected)
        assert deferred.status_code == 200
        if not old_pointer:
            assert registry.candidate(project, candidate.id).decision_id == reopened.json()["id"]
        elif number == 0:
            # A saved record from the earlier writer overwrote the meaning pointer.
            row = registry.records.get(project, "CANDIDATE#" + candidate.id)
            registry.records.transact(
                project,
                {row.key: row.revision},
                {
                    row.key: {**row.data, "decision_id": deferred.json()["id"]},
                },
            )
        shown = client.get(root + f"/review/cases/{case}", headers=headers).json()
        assert (shown["case"]["state"], shown["candidates"][0]["status"]) == ("deferred", "open")
        counts = client.get(root + "/decisions?include_deferred=true", headers=headers).json()
        assert (counts["total"], counts["all_total"], counts["deferred"]) == (1, 1, 1)
    prepared, _ = decide(client, root, case, headers, "adopt", "adopt-after-deferral")
    assert prepared.status_code == 200, prepared.text
    path = root + f"/review/decisions/{prepared.json()['id']}"
    impact = client.get(path + "/impact", headers=headers)
    assert impact.status_code == 200, impact.text
    applied = client.post(
        path + "/apply",
        headers=headers,
        json={key: impact.json()[key] for key in ("base_version", "impact_token")},
    )
    assert applied.status_code == 200, applied.text
    assert (
        load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
        .metrics[0]
        .aggregation
        == "avg"
    )


def test_deferral_does_not_extend_reopen_past_a_new_rejection(app, client, as_user):
    _, known, root, case, headers = world(app, client, as_user)
    reject(app, known)
    assert decide(client, root, case, headers, "reopen", "reopen")[0].status_code == 200
    assert decide(client, root, case, headers, "defer", "defer", True)[0].status_code == 200
    reject(app, known)
    assert decide(client, root, case, headers, "adopt", "adopt-stale")[0].status_code == 409
    counts = client.get(root + "/decisions?include_deferred=true", headers=headers).json()
    assert counts["all_total"] == 0
