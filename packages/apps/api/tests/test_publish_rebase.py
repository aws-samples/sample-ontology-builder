"""An analysis publishes over the version active when it publishes, not the one active
when it began: an edit applied while it verified (minutes of the source's queries) is
replayed on it, and the run succeeds, not failed by VersionConflict."""

import pytest

from application.analysis import analysis
from application.analysis.analysis import start_run
from application.knowledge.knowledge_store import VersionConflict, load_snapshot

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
RELABEL = {"kind": "table.update", "table": "game_dw.sales_txn", "label": "공통 매출"}


@pytest.fixture
def project_id(client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project


def reanalysed(app, project_id, client=None, as_user=None, connector=None):
    """A re-analysis, with a table more in the source when a connector is given."""
    [source] = app.state.sources.list(project_id)
    if connector is not None:
        connector.tables = ["sales_txn", "user_mst", "refund_txn"]
        client.post(f"/projects/{project_id}/sources/{source.id}/capture", headers=as_user("alice"))
        [source] = app.state.sources.list(project_id)
    return start_run(
        app.state.analyses, app.state.analysis_starter, source, app.state.analysis_budget_bytes
    )


def test_an_edit_applied_while_an_analysis_verifies_is_replayed_on_what_it_publishes(
    app, client, project_id, as_user, connector, monkeypatch, scoped
):
    verify_keys = analysis.verify_keys
    edited = []
    relabel = scoped(project_id, RELABEL)

    def while_verifying(snapshot, query, *published):
        if not edited:
            applied = client.post(
                f"/projects/{project_id}/knowledge/changes",
                json={"changes": [relabel], "apply": True},
                headers=as_user("alice"),
            )
            edited.append(applied.status_code)
        return verify_keys(snapshot, query, *published)

    monkeypatch.setattr(analysis, "verify_keys", while_verifying)
    run = reanalysed(app, project_id, client, as_user, connector)

    assert edited == [201]
    finished = app.state.analyses.get(project_id, run.id)
    assert finished.status == "succeeded"
    active = app.state.knowledge.active(project_id)
    # New execution knowledge waits for review; the concurrent approved edit stays active.
    assert (active.version, active.base_version) == (2, 1)
    assert finished.knowledge_version == 3
    candidate = app.state.knowledge.get(project_id, finished.knowledge_version)
    assert (candidate.status, candidate.base_version) == ("candidate", 2)
    assert "analysis.semantic_review" in finished.held_candidate
    snapshot = load_snapshot(app.state.artifacts, candidate)
    assert snapshot.table(relabel["table"]).label == "공통 매출"  # the edit replayed
    assert "refund_txn" in {t.name for t in snapshot.tables}  # and the analysis kept


def test_a_publish_that_keeps_losing_the_race_fails_after_its_tries(app, project_id, monkeypatch):
    def always(*_, **__):
        raise VersionConflict(project_id)

    monkeypatch.setattr(analysis, "publish_version", always)
    run = reanalysed(app, project_id)

    assert app.state.analyses.get(project_id, run.id).status == "failed"


@pytest.fixture
def client(reviewed_client):
    return reviewed_client
