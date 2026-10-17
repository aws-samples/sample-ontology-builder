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
