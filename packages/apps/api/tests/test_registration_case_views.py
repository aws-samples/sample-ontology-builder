import pytest

from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.knowledge_store import publish_version
from core.knowledge.edit import ProposalReject, apply_changes
from core.knowledge.merge import merge_source, replace_source
from core.knowledge.model import MetricKnowledge
from packages.application.tests.test_metric_readings import keep_readings
from packages.apps.api.tests.test_automatic_knowledge import _scoped, snapshot


def known(app, project, legacy):
    value = snapshot(project)
    value.metrics = [
        MetricKnowledge(
            id="db.users.revenue",
            name="revenue",
            table="db.users",
            label="Revenue",
            aggregation="sum",
            target_column="amount",
            time_column=None,
        )
    ]
    return value if legacy else _scoped(app, value)


def confirmed_proposal(value, run):
    """A review fixture with the same changed computation seen by two distinct runs."""
    fresh = value.model_copy(deep=True)
    fresh.metrics[0].aggregation = "avg"
    fresh.analysis_runs = [run + "-first"]
    source = next(table.source_id for table in value.tables if table.id == value.metrics[0].table)
    first = merge_source(value, fresh, source)
    return replace_source(
        first.snapshot,
        fresh.model_copy(update={"analysis_runs": [run]}),
        source,
        readings=first.readings,
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_calculation_candidates_are_not_lost_by_identifier_normalization(
    app, client, as_user, legacy
):
    project = client.post(
        "/projects", json={"name": "Calculations"}, headers=as_user("alice")
    ).json()["id"]
    base = known(app, project, legacy)
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        base,
        origin="base",
        applied="approved",
        replaces=None,
    )
    candidate = base.model_copy(deep=True)
    candidate.version = 2
    candidate.metrics[0].aggregation = "avg"
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        candidate,
        origin="new",
        applied="automatic",
        replaces=1,
        candidate=True,
    )
    intake = ExpansionIntake(
        app.state.expansion_registry,
        mode="review",
        identifiers=app.state.identifiers,
        knowledge=app.state.knowledge,
    )
    root = f"/projects/{project}/knowledge"
    assert intake.analysis(candidate, "new", "source") == []
    assert client.get(root + "/decisions", headers=as_user("alice")).json()["total"] == 0
    published = confirmed_proposal(base, "published")
    published.version = 3
    version = publish_version(
        app.state.artifacts,
        app.state.knowledge,
        published,
        origin="published",
        applied="automatic",
        replaces=1,
    )
    assert version.status == "published"
    keep_readings(app.state.expansion_records, published, "published")
    assert len(intake.analysis(published, "published", "source")) == 1
    assert client.get(root + "/decisions", headers=as_user("alice")).json()["total"] == 1
    assert len(client.get(root + "/review/cases", headers=as_user("alice")).json()["items"]) == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_rejected_metric_is_resolved_in_both_lists_and_candidate_detail(
    app, client, as_user, legacy
):
    project = client.post(
        "/projects", json={"name": "Review history"}, headers=as_user("alice")
    ).json()["id"]
    base = confirmed_proposal(known(app, project, legacy), "first")
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        base,
        origin="first",
        applied="approved",
        replaces=None,
    )
    keep_readings(app.state.expansion_records, base, "first")
    intake = ExpansionIntake(
        app.state.expansion_registry,
        mode="review",
        identifiers=app.state.identifiers,
        knowledge=app.state.knowledge,
    )
    [id] = intake.analysis(base, "first", "source")
    case_id = app.state.expansion_registry.candidate(project, id).case_id
    rejected = apply_changes(base, [ProposalReject(metric=base.metrics[0].id)])
    rejected.version = 2
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        rejected,
        origin="rejected",
        applied="approved",
        replaces=1,
    )
    root = f"/projects/{project}/knowledge"
    assert client.get(root + "/decisions", headers=as_user("alice")).json()["total"] == 0
    assert client.get(root + "/review/cases", headers=as_user("alice")).json()["items"] == []
    history = client.get(
        root + "/review/cases?include_resolved=true", headers=as_user("alice")
    ).json()
    assert history["items"][0]["state"] == "resolved"
    detail = client.get(root + f"/review/cases/{case_id}", headers=as_user("alice")).json()
    assert detail["case"]["state"] == "resolved"
    assert detail["candidates"][0]["status"] == "rejected"


def test_snapshot_projection_preserves_registry_decisions_reopened_for_source_review(app):
    from datetime import UTC, datetime

    from application.knowledge.expansion_models import ReviewCase
    from application.knowledge.registration_review import case_view

    case = ReviewCase(
        id="review",
        project_id="p",
        target_key="key",
        kind="metric.add",
        target="revenue",
        scope={},
        question="Review withdrawn evidence",
        current_decision="approved",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        state="open",
    )
    assert case_view(app.state.expansion_registry, "p", case, snapshot("p")).state == "open"
