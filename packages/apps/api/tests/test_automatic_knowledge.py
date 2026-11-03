from datetime import UTC, datetime

from application.knowledge.knowledge_store import load_snapshot, publish_version
from application.projects.access import Role
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.registration import snapshot_decisions
from core.sources.value_semantics import ValueObservation


def snapshot(project, *, exclusions=0, observations=0):
    return KnowledgeSnapshot(
        project_id=project,
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.users",
                name="users",
                database="db",
                source_id="source",
                columns=[
                    ColumnKnowledge(name=f"flag_{i}", type="string", proposed_exclusion="Y")
                    for i in range(exclusions)
                ]
                + [
                    ColumnKnowledge(
                        name=f"code_{i}",
                        type="string",
                        values=["_", "A"],
                        proposed_no_value_marker="_",
                        source_description="_ = Normal" if i < 5 else "",
                        value_observations=[ValueObservation(value="_", count=25, share=0.25)],
                    )
                    for i in range(observations)
                ],
            )
        ],
        metrics=[],
        concepts=[],
        joins=[],
        code_domains=[],
    )


def test_symbol_observations_do_not_become_decisions_or_execution_rules():
    known = snapshot("p", observations=173)
    assert snapshot_decisions(known) == []
    assert all(
        c.excludes_rows_when is None and c.no_value_marker is None for c in known.tables[0].columns
    )
    assert all(c.value_observations[0].value == "_" for c in known.tables[0].columns)


def test_priority_decisions_do_not_hide_independent_risks_and_deferral_is_shared_and_scoped(
    app, client, as_user
):
    project = client.post("/projects", json={"name": "Decisions"}, headers=as_user("alice")).json()[
        "id"
    ]
    app.state.projects.add_member(project, "bob", Role.EDITOR)
    app.state.projects.add_member(project, "vera", Role.VIEWER)
    known = snapshot(project, exclusions=100)
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        known,
        origin="test",
        applied="automatic",
        replaces=None,
    )
    root = f"/projects/{project}/knowledge/decisions"
    first = client.get(root, headers=as_user("alice")).json()
    assert first["total"] == 100 and len(first["items"]) == 3
    assert first["budget_exceeded"]
    all_items = client.get(root + "?limit=100&include_deferred=true", headers=as_user("bob")).json()
    assert len(all_items["items"]) == 100
    selected = first["items"][0]
    body = {
        "id": selected["id"],
        "basis": selected["basis"],
        "revision": 0,
        "state": "deferred",
        "assignee": "bob",
        "reason": "Use current policy until the source owner responds",
    }
    assert client.put(root + "/state", json=body, headers=as_user("vera")).status_code == 403
    assert client.put(root + "/state", json=body, headers=as_user("alice")).status_code == 200
    assert client.put(root + "/state", json=body, headers=as_user("bob")).status_code == 409
    shared = client.get(root + "?limit=100&include_deferred=true", headers=as_user("bob")).json()
    deferred = next(item for item in shared["items"] if item["id"] == selected["id"])
    assert (deferred["state"], deferred["assignee"]) == ("deferred", "bob")
    assert client.get(root, headers=as_user("bob")).json()["total"] == 99
    assert app.state.knowledge.active(project).version == 1
    assert (
        load_snapshot(app.state.artifacts, app.state.knowledge.active(project))
        .tables[0]
        .columns[0]
        .excludes_rows_when
        is None
    )
    refreshed = known.model_copy(update={"version": 2, "analysis_runs": ["repeated"]})
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        refreshed,
        origin="repeat",
        applied="approved",
        replaces=1,
    )
    assert client.get(root, headers=as_user("bob")).json()["total"] == 99
    changed = refreshed.model_copy(deep=True)
    changed.version = 3
    column = selected["members"][0].removeprefix("db.users.")
    next(c for c in changed.tables[0].columns if c.name == column).proposed_exclusion = "N"
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        changed,
        origin="changed",
        applied="approved",
        replaces=app.state.knowledge.active(project).version,
    )
    assert client.get(root, headers=as_user("bob")).json()["total"] == 100
    assert (
        client.put(
            root + "/state", json={**body, "revision": 1}, headers=as_user("bob")
        ).status_code
        == 409
    )
    other = snapshot("another", exclusions=100)
    assert snapshot_decisions(other)[0]["basis"] != snapshot_decisions(known)[0]["basis"]


def test_exclusion_scope_change_tracks_the_actual_sql_and_decision_basis():
    from core.knowledge.edit import apply_changes
    from core.query.plan import compile_plan
    from core.tests.test_exclusion_scope_row import ANALYSED, COUNT, ROW

    known = ANALYSED.model_copy(deep=True)
    column = known.table("dw.users").columns[1]
    column.proposed_exclusion_scope = "row"
    assert compile_plan(known, COUNT).sql != compile_plan(apply_changes(known, [ROW]), COUNT).sql
    [decision] = snapshot_decisions(known)
    assert decision["id"] == "exclusion_scope:dw.users.test_yn"
    column.proposed_exclusion_scope = "entity"
    assert snapshot_decisions(known) == []
    column.excludes_rows_when = None
    column.proposed_exclusion = "Y"
    entity_basis = snapshot_decisions(known)[0]["basis"]
    column.proposed_exclusion_scope = "row"
    assert snapshot_decisions(known)[0]["basis"] != entity_basis


def test_rejected_metric_does_not_resurface_as_a_registry_decision(app):
    from application.knowledge.expansion_intake import ExpansionIntake
    from core.knowledge.edit import ProposalReject, apply_changes
    from core.knowledge.model import MetricAnalysisObservation, MetricKnowledge
    from knoria_api.knowledge_decisions import all_decisions

    known = snapshot("p")
    known.metrics = [
        MetricKnowledge(
            id="db.users.revenue",
            table="db.users",
            name="revenue",
            label="Revenue",
            aggregation="sum",
            target_column="amount",
            time_column=None,
        )
    ]
    known = _scoped(app, known)
    known.metrics[0].proposed = known.metrics[0].model_copy(update={"aggregation": "avg"})
    known.metrics[0].proposed_by = "first"
    known.metrics[0].analysis_observation = MetricAnalysisObservation(
        run_id="first", basis_key="sum", proposal_key="avg", confirmations=["prior", "first"]
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        known,
        origin="test",
        applied="approved",
        replaces=None,
    )
    intake = ExpansionIntake(
        app.state.expansion_registry,
        mode="review",
        identifiers=app.state.identifiers,
        knowledge=app.state.knowledge,
    )
    intake.analysis(known, "first", "source")
    assert len(all_decisions(app.state, "p")[0]) == 1
    rejected = apply_changes(known, [ProposalReject(metric=known.metrics[0].id)])
    rejected.version = 2
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        rejected,
        origin="reject",
        applied="approved",
        replaces=1,
    )
    assert all_decisions(app.state, "p")[0] == []
    known.version = 3
    assert intake.analysis(known, "repeat", "source") == []
    assert all_decisions(app.state, "p")[0] == []
    # A different confirmed computation in a published version remains reviewable.
    different = rejected.model_copy(deep=True)
    different.version = 3
    different.metrics[0].proposed = different.metrics[0].model_copy(update={"aggregation": "count"})
    different.metrics[0].proposed_by = "different"
    different.metrics[0].analysis_observation = MetricAnalysisObservation(
        run_id="different",
        basis_key="sum",
        proposal_key="count",
        confirmations=["prior-different", "different"],
    )
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        different,
        origin="different",
        applied="approved",
        replaces=2,
    )
    assert intake.analysis(different, "different", "source")
    assert len(all_decisions(app.state, "p")[0]) == 1


def test_metric_wording_changes_do_not_create_calculation_decisions(app):
    from application.knowledge.expansion_intake import ExpansionIntake
    from core.knowledge.model import MetricKnowledge
    from knoria_api.knowledge_decisions import all_decisions

    known = snapshot("p")
    known.metrics = [
        MetricKnowledge(
            id="db.users.revenue",
            table="db.users",
            name="revenue",
            label="Revenue",
            aggregation="sum",
            target_column="amount",
            time_column=None,
        )
    ]
    known = _scoped(app, known)
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        known,
        origin="test",
        applied="approved",
        replaces=None,
    )
    updated = known.model_copy(deep=True)
    updated.version = 2
    updated.metrics[0].label = "Total revenue"
    updated.metrics[0].description = "Amount collected"
    updated.metrics[0].synonyms = ["Receipts"]
    publish_version(
        app.state.artifacts,
        app.state.knowledge,
        updated,
        origin="wording",
        applied="approved",
        replaces=1,
    )
    intake = ExpansionIntake(
        app.state.expansion_registry,
        mode="review",
        identifiers=app.state.identifiers,
        knowledge=app.state.knowledge,
    )
    assert intake.analysis(updated, "wording", "source") == []
    assert all_decisions(app.state, "p")[0] == []


def _scoped(app, known):
    from core.knowledge.identifier_references import remap_references
    from core.knowledge.identifiers import FIRST_VERSION_SCOPED

    known = remap_references(
        known,
        {
            t.id: app.state.identifiers.table(known.project_id, t.source_id, t.database, t.name).id
            for t in known.tables
        },
    )
    return known.model_copy(
        update={
            "identifier_format": "scoped-v1",
            "schema_version": 3,
            "identifier_manifest": FIRST_VERSION_SCOPED,
        }
    )
