"""Candidate knowledge versions: published beside the active one, evaluated and probed
on their own, then promoted (rolled back by promoting the one replaced) or discarded."""

import json
from types import SimpleNamespace

import pytest

from application.analysis.analysis import start_run
from application.knowledge.knowledge_store import (
    DecisionRefused,
    discard_version,
    find_version,
    load_snapshot,
    promote_version,
)

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
RELABEL = {"kind": "table.update", "table": "game_dw.sales_txn", "label": "공통 매출"}
REFUNDS = "game_dw.refund_txn.refund_txn_rows"


def in_version(app, project_id, number, name):
    """The id version `number` gives the table 'db.table' or the metric 'db.table.metric'
    (its tables are scoped): a candidate's tables are not all the active version's."""
    version = find_version(app.state.knowledge, project_id, number)
    snapshot = load_snapshot(app.state.artifacts, version)
    named = {t.id: f"{t.database}.{t.name}" for t in snapshot.tables}
    ids = {
        **{physical: id for id, physical in named.items()},
        **{f"{named[m.table]}.{m.name}": m.id for m in snapshot.metrics if m.table in named},
    }
    return ids[name]


def relabel(app, project_id):
    """RELABEL on the table as the first version names it."""
    return {**RELABEL, "table": in_version(app, project_id, 1, RELABEL["table"])}


@pytest.fixture
def project_id(client, as_user):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    return project


def _source(app, project_id):
    [source] = app.state.sources.list(project_id)
    return source


def candidate(app, client, project_id, as_user, connector):
    """A table more in the source, analysed as a candidate: the run."""
    connector.tables = ["sales_txn", "user_mst", "refund_txn"]
    source = _source(app, project_id)
    client.post(f"/projects/{project_id}/sources/{source.id}/capture", headers=as_user("alice"))
    return start_run(
        app.state.analyses,
        app.state.analysis_starter,
        _source(app, project_id),
        app.state.analysis_budget_bytes,
        candidate=True,
    )


def versions(app, project_id):
    return {v.version: v for v in app.state.knowledge.list(project_id)}


def test_republish_endpoint_reuses_analysis_and_requires_separate_activation(
    app, client, project_id, as_user, connector, monkeypatch
):
    run = candidate(app, client, project_id, as_user, connector)
    client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [relabel(app, project_id)], "apply": True},
        headers=as_user("alice"),
    )
    assert app.state.knowledge.active(project_id).version == 3
    pipeline = app.state.analysis_starter._pipeline
    monkeypatch.setattr(
        pipeline, "interpret_fn", lambda *a, **kw: pytest.fail("reuse saved interpretation")
    )
    before = {r.id for r in app.state.analyses.list(project_id, run.source_id)}
    readings = pipeline.readings.of_source(project_id, run.source_id).runs()
    # A semantic-review candidate can come from an originally automatic analysis.
    app.state.analyses.put(
        app.state.analyses.get(project_id, run.id).model_copy(
            update={"candidate": False},
        )
    )
    response = client.post(
        f"/projects/{project_id}/knowledge/versions/2/republish",
        headers=as_user("alice"),
    )
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "succeeded" and job["version"] == 4
    assert job["run_id"] == run.id and job["by"] == "alice"
    assert app.state.knowledge.active(project_id).version == 3
    found = versions(app, project_id)
    assert found[4].status == "candidate" and found[4].base_version == 3
    snapshot = load_snapshot(app.state.artifacts, found[4])
    assert snapshot.table(in_version(app, project_id, 1, "game_dw.sales_txn")).label == "공통 매출"
    assert before == {r.id for r in app.state.analyses.list(project_id, run.source_id)}
    assert pipeline.readings.of_source(project_id, run.source_id).runs() == readings
    latest = client.get(
        f"/projects/{project_id}/knowledge/versions/2/republish",
        headers=as_user("alice"),
    ).json()
    assert latest == job
    # Completing the publication released only its own source reservation.
    app.state.analyses.hold_source(run.model_copy(update={"id": "next-analysis"}))


def test_republish_refuses_concurrent_source_work_and_recovers_a_failed_job(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    app.state.publication_starter = lambda _: None
    url = f"/projects/{project_id}/knowledge/versions/2/republish"
    started = client.post(url, headers=as_user("alice"))
    assert started.status_code == 202
    assert client.post(url, headers=as_user("alice")).status_code == 409
    assert client.get(url, headers=as_user("bob")).status_code == 404
    assert client.post(url, headers=as_user("bob")).status_code == 404
    job = started.json()
    app.state.republish.finish({"project_id": project_id, "job_id": job["id"]}, failed=True)
    assert client.post(url, headers=as_user("alice")).status_code == 202


def test_republish_rejects_a_recaptured_source_before_scheduling(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    source = _source(app, project_id)
    client.post(f"/projects/{project_id}/sources/{source.id}/capture", headers=as_user("alice"))
    app.state.publication_starter = lambda _: pytest.fail("must not schedule")
    refused = client.post(
        f"/projects/{project_id}/knowledge/versions/2/republish",
        headers=as_user("alice"),
    )
    assert refused.status_code == 409


def test_a_lost_publication_response_resumes_without_making_another_version(
    app,
    client,
    project_id,
    as_user,
    connector,
    monkeypatch,
):
    candidate(app, client, project_id, as_user, connector)
    app.state.publication_starter = lambda _: None
    job = client.post(
        f"/projects/{project_id}/knowledge/versions/2/republish",
        headers=as_user("alice"),
    ).json()
    service, pipeline = app.state.republish, app.state.analysis_starter._pipeline
    save = service.jobs.put
    lost = False

    def lose_result(record):
        nonlocal lost
        if record.version is not None and not lost:
            lost = True
            raise OSError("response lost")
        save(record)

    monkeypatch.setattr(service.jobs, "put", lose_result)
    event = {"project_id": project_id, "job_id": job["id"], "round": 0}
    with pytest.raises(OSError, match="response lost"):
        service.publish(event, pipeline)
    count = len(versions(app, project_id))
    result = service.publish(event, pipeline)
    assert len(versions(app, project_id)) == count
    assert service.jobs.get(project_id, job["id"]).version == result["version"]
    assert app.state.knowledge.active(project_id).version == 1


def test_rejected_execution_start_releases_the_source_reservation(
    app,
    client,
    project_id,
    as_user,
    connector,
):
    from application.analysis.republish import PublicationStartRefused

    candidate(app, client, project_id, as_user, connector)

    def rejected(_):
        raise PublicationStartRefused("후보 준비 작업을 시작하지 못했습니다.")

    app.state.publication_starter = rejected
    url = f"/projects/{project_id}/knowledge/versions/2/republish"
    assert client.post(url, headers=as_user("alice")).status_code == 503
    assert client.get(url, headers=as_user("alice")).json()["status"] == "failed"
    app.state.publication_starter = lambda _: None
    assert client.post(url, headers=as_user("alice")).status_code == 202


def test_a_candidate_analysis_publishes_beside_the_active_version_and_questions_keep_it(
    app, client, project_id, as_user, connector, model
):
    run = candidate(app, client, project_id, as_user, connector)

    assert run.candidate and run.knowledge_version == 2
    found = versions(app, project_id)
    assert (found[2].status, found[2].base_version) == ("candidate", 1)
    assert app.state.knowledge.active(project_id).version == 1
    tables = {t.name for t in load_snapshot(app.state.artifacts, found[2]).tables}
    assert "refund_txn" in tables
    # The screen and every question read the active version still.
    body = client.get(f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")).json()[
        "data"
    ]
    assert body["version"]["version"] == 1
    assert "refund_txn" not in {t["name"] for t in body["snapshot"]["tables"]}
    model.spec = {"answerable": True, "measures": [{"metric": REFUNDS, "label": "환불 건수"}]}
    asked = client.post(
        f"/projects/{project_id}/questions",
        json={"question": "환불 건수"},
        headers=as_user("alice"),
    ).json()
    question = client.get(
        f"/projects/{project_id}/questions/{asked['id']}", headers=as_user("alice")
    ).json()
    assert question["status"] != "answered"
    listed = client.get(
        f"/projects/{project_id}/knowledge/versions", headers=as_user("alice")
    ).json()["versions"]
    assert [(v["version"], v["status"]) for v in listed] == [(2, "candidate"), (1, "published")]
    # A candidate is not restored by an editor: an operator promotes it.
    restored = client.post(
        f"/projects/{project_id}/knowledge/versions/2/restore", headers=as_user("alice")
    )
    assert restored.status_code == 409


def test_an_edit_applied_while_a_candidate_waits_is_not_lost_at_promotion(
    app, client, project_id, as_user, connector
):
    run = candidate(app, client, project_id, as_user, connector)
    # An editor's edit on the active version while v2 waits: v3, made from v1.
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [relabel(app, project_id)], "apply": True},
        headers=as_user("alice"),
    )
    assert applied.status_code == 201
    active = app.state.knowledge.active(project_id)
    assert (active.version, active.base_version) == (3, 1)
    changes = client.get(
        f"/projects/{project_id}/knowledge/versions/3/changes", headers=as_user("alice")
    ).json()
    assert changes["previous"] == 1  # what it was made from, not the candidate numbered before

    knowledge, artifacts = app.state.knowledge, app.state.artifacts
    with pytest.raises(DecisionRefused, match="republish"):
        promote_version(artifacts, knowledge, project_id, 2, by="ops", reason="평가 통과")
    assert knowledge.active(project_id).version == 3

    # The candidate's analysis published again over the active version: the edit replays.
    published = app.state.analysis_starter._pipeline.publish(
        {"project_id": project_id, "run_id": run.id}
    )
    assert published["version"] == 4
    found = versions(app, project_id)
    assert (found[4].status, found[4].base_version) == ("candidate", 3)
    assert found[2].status == "discarded" and found[2].decisions[-1].by == "analysis"
    promoted = promote_version(artifacts, knowledge, project_id, 4, by="ops", reason="평가 통과")
    assert (promoted.status, promoted.decisions[-1].replaced) == ("published", 3)
    snapshot = load_snapshot(artifacts, knowledge.active(project_id))
    assert "refund_txn" in {t.name for t in snapshot.tables}
    assert snapshot.table(in_version(app, project_id, 1, "game_dw.sales_txn")).label == "공통 매출"


def test_a_promotion_is_recorded_and_rolled_back_by_promoting_the_version_it_replaced(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    knowledge, artifacts = app.state.knowledge, app.state.artifacts
    report = f"projects/{project_id}/evaluations/20260928T000000.json"
    artifacts.put_json(report, json.dumps({"project_id": project_id, "knowledge_version": 2}))
    other = f"projects/{project_id}/evaluations/20260927T000000.json"
    artifacts.put_json(other, json.dumps({"project_id": project_id, "knowledge_version": 1}))
    with pytest.raises(DecisionRefused):
        promote_version(artifacts, knowledge, project_id, 2, by="ops", reason=" ")
    with pytest.raises(DecisionRefused, match="평가가 아닙니다"):
        promote_version(
            artifacts, knowledge, project_id, 2, by="ops", reason="EX 81%", evaluations=[other]
        )

    promoted = promote_version(
        artifacts, knowledge, project_id, 2, by="ops", reason="EX 81%", evaluations=[report]
    )
    [decision] = promoted.decisions
    assert (decision.action, decision.by, decision.reason) == ("promote", "ops", "EX 81%")
    assert (decision.evaluations, decision.replaced, decision.forced) == ([report], 1, False)
    assert knowledge.active(project_id).version == 2
    assert find_version(knowledge, project_id, 1).status == "published"  # the rollback point
    with pytest.raises(DecisionRefused, match="이미"):
        promote_version(artifacts, knowledge, project_id, 2, by="ops", reason="again")

    # Rolled back, and forward again: the same action each way.
    back = promote_version(artifacts, knowledge, project_id, 1, by="ops", reason="회귀 발견")
    assert (knowledge.active(project_id).version, back.decisions[-1].replaced) == (1, 2)
    promote_version(artifacts, knowledge, project_id, 2, by="ops", reason="고침 확인")
    assert knowledge.active(project_id).version == 2
    assert [d.reason for d in find_version(knowledge, project_id, 2).decisions] == [
        "EX 81%",
        "고침 확인",
    ]


def test_a_promotion_past_versions_published_since_drops_them_only_when_forced(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [relabel(app, project_id)], "apply": True},
        headers=as_user("alice"),
    )
    knowledge, artifacts = app.state.knowledge, app.state.artifacts
    forced = promote_version(
        artifacts, knowledge, project_id, 2, by="ops", reason="편집 버림", force=True
    )
    assert forced.decisions[-1].forced and forced.decisions[-1].replaced == 3
    assert knowledge.active(project_id).version == 2


def test_a_discarded_candidate_keeps_its_files_and_is_never_made_active(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    knowledge, artifacts = app.state.knowledge, app.state.artifacts
    with pytest.raises(DecisionRefused, match="후보가 아닙니다"):
        discard_version(knowledge, project_id, 1, by="ops", reason="x")
    discarded = discard_version(knowledge, project_id, 2, by="ops", reason="조인 회귀")
    assert discarded.status == "discarded" and discarded.decisions[-1].action == "discard"
    assert load_snapshot(artifacts, discarded).version == 2
    with pytest.raises(DecisionRefused, match="폐기"):
        promote_version(artifacts, knowledge, project_id, 2, by="ops", reason="x")
    assert knowledge.active(project_id).version == 1
    # The next version takes the number after it.
    client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [relabel(app, project_id)], "apply": True},
        headers=as_user("alice"),
    )
    assert knowledge.active(project_id).version == 3


@pytest.fixture
def worker(app, settings, monkeypatch):
    from knoria_worker import analysis_worker, operator_worker

    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(analysis_worker, "_evaluation_store", lambda _: app.state.evaluations)
    # Evaluation and probes are operator actions: the analysis worker refuses them.
    return lambda event: operator_worker.handler(event, None)


def test_a_candidate_is_evaluated_and_probed_read_only_by_the_worker(
    app, client, project_id, as_user, connector, model, worker, settings
):
    candidate(app, client, project_id, as_user, connector)
    refunds = in_version(app, project_id, 2, REFUNDS)
    model.spec = {"answerable": True, "measures": [{"metric": refunds, "label": "환불 건수"}]}
    artifacts, knowledge = app.state.artifacts, app.state.knowledge
    newest = f"projects/{project_id}/knowledge/newest.json"
    app.state.question_runner.with_newest(
        project_id, app.state.question_runner.snapshot(project_id)
    )
    kept = artifacts.get_json(newest)
    before = [v.model_dump() for v in knowledge.list(project_id)]
    case = {
        "id": "refunds",
        "question": "환불 건수",
        "gold_sql": "SELECT count(*) FROM game_dw.refund_txn",
    }

    settings.commit = "c" * 40  # deploy-app's KNORIA_COMMIT
    report = worker({"action": "evaluate", "project_id": project_id, "cases": [case], "version": 2})
    assert report["knowledge_version"] == 2
    assert report["commit"] == "c" * 40  # the build it ran on
    [scored] = report["cases"]
    assert (scored["status"], scored["match"]) == ("answered", True)
    # The active version cannot answer it: the refunds table is the candidate's.
    active = worker({"action": "evaluate", "project_id": project_id, "cases": [case]})
    assert active["knowledge_version"] == 1 and active["cases"][0]["status"] == "gold_failed"

    probed = worker(
        {
            "action": "probe",
            "project_id": project_id,
            "version": 2,
            "questions": {"total": "환불 건수"},
        }
    )
    assert probed["knowledge_version"] == 2
    assert {s["shape"]: s["outcome"] for s in probed["shapes"]}["total"] == "held"

    # Nothing of it is a question in anyone's history, and the knowledge is as it was.
    assert app.state.questions.list(project_id, 50) == []
    assert [v.model_dump() for v in knowledge.list(project_id)] == before
    assert knowledge.active(project_id).version == 1
    assert artifacts.get_json(newest) == kept
    stored = json.loads(artifacts.get_json(report["key"]))
    assert stored["knowledge_version"] == 2


def test_the_worker_promotes_and_discards_and_says_why_it_refuses(
    app, client, project_id, as_user, connector, worker
):
    candidate(app, client, project_id, as_user, connector)
    refused = worker({"action": "promote_version", "project_id": project_id, "version": 9})
    assert "refused" in refused
    promoted = worker(
        {
            "action": "promote_version",
            "project_id": project_id,
            "version": 2,
            "by": "yun",
            "reason": "EX 81%",
        }
    )
    assert (promoted["version"], promoted["replaced"], promoted["by"]) == (2, 1, "yun")
    assert app.state.knowledge.active(project_id).version == 2
    refused = worker(
        {"action": "discard_version", "project_id": project_id, "version": 2, "reason": "x"}
    )
    assert "후보가 아닙니다" in refused["refused"]


def _decide(client, as_user, project_id, number, action, user="alice", reason="검토 후 적용"):
    """`action` on candidate `number`; a promotion on the impact its editor read."""
    body: dict = {"reason": reason}
    if action == "promote":
        read = client.post(
            f"/projects/{project_id}/knowledge/impact",
            json={"candidate": number},
            headers=as_user(user),
        )
        if read.status_code == 200:
            body |= {"base_version": read.json()["base_version"]}
            body |= {"impact_token": read.json()["impact_token"]}
        else:  # refused as the promotion would be: what it is refused for is the test's
            body |= {"base_version": 0, "impact_token": "unread"}
    return client.post(
        f"/projects/{project_id}/knowledge/versions/{number}/{action}",
        json=body,
        headers=as_user(user),
    )


def test_an_editor_applies_a_candidate_from_the_screen_and_its_history_says_who_and_why(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    loaded: list[tuple[str, int]] = []
    app.state.graph_loader = lambda project, version: loaded.append((project, version))
    # What applying it changes: the candidate read against the active version.
    changes = client.get(
        f"/projects/{project_id}/knowledge/versions/2/changes", headers=as_user("alice")
    ).json()
    assert changes["previous"] == 1 and changes["version"]["status"] == "candidate"
    refunds = in_version(app, project_id, 2, "game_dw.refund_txn")
    assert (refunds, "added") in {(r["id"], r["how"]) for r in changes["reached"]}
    assert _decide(client, as_user, project_id, 2, "promote", reason="  ").status_code == 422

    promoted = _decide(client, as_user, project_id, 2, "promote")
    assert promoted.status_code == 200
    body = promoted.json()
    assert (body["version"], body["status"]) == (2, "published")
    [decision] = body["decisions"]
    assert (decision["action"], decision["by"], decision["reason"]) == (
        "promote",
        "alice",
        "검토 후 적용",
    )
    assert (decision["replaced"], decision["forced"]) == (1, False)
    assert app.state.knowledge.active(project_id).version == 2
    assert loaded == [(project_id, 2)]  # its graph, as a published version's
    listed = client.get(
        f"/projects/{project_id}/knowledge/versions", headers=as_user("alice")
    ).json()["versions"]
    assert [(v["version"], v["status"]) for v in listed] == [(2, "published"), (1, "published")]
    # Applied once: it is no candidate to apply or discard again.
    assert _decide(client, as_user, project_id, 2, "promote").status_code == 409
    assert _decide(client, as_user, project_id, 2, "discard").status_code == 409
    assert _decide(client, as_user, project_id, 9, "promote").status_code == 404


@pytest.mark.parametrize("route", ["editor", "operator"])
def test_promoting_scalar_name_evidence_starts_document_indexing(
    app, client, project_id, as_user, connector, worker, monkeypatch, route
):
    from core.knowledge.model import ColumnKnowledge
    from knoria_worker import analysis_worker

    candidate(app, client, project_id, as_user, connector)
    version = find_version(app.state.knowledge, project_id, 2)
    snapshot = load_snapshot(app.state.artifacts, version)
    assert not any(c.json_fields for t in snapshot.tables for c in t.columns)
    table = snapshot.tables[0]
    table.columns.append(
        ColumnKnowledge(name="title", type="string", label="Title", role="attribute")
    )
    table.repeated_names = {"guid": "title"}
    app.state.artifacts.put_json(version.snapshot_key, snapshot.model_dump_json())
    indexed = []
    monkeypatch.setattr(app.state, "backfill_document_fields", indexed.append)
    monkeypatch.setattr(analysis_worker, "_start_field_dictionaries", indexed.append)
    if route == "editor":
        assert _decide(client, as_user, project_id, 2, "promote").status_code == 200
    else:
        result = worker(
            {
                "action": "promote_version",
                "project_id": project_id,
                "version": 2,
                "by": "operator",
                "reason": "Review complete",
            }
        )
        assert result["version"] == 2
    assert indexed == [project_id]


def test_an_editor_discards_a_candidate_and_the_active_version_stays(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    discarded = _decide(client, as_user, project_id, 2, "discard", reason="조인이 틀림")
    assert discarded.status_code == 200
    body = discarded.json()
    assert body["status"] == "discarded"
    assert [(d["action"], d["by"], d["reason"]) for d in body["decisions"]] == [
        ("discard", "alice", "조인이 틀림")
    ]
    assert app.state.knowledge.active(project_id).version == 1
    assert _decide(client, as_user, project_id, 2, "promote").status_code == 409
    # A published version is gone back to (restore), not discarded.
    assert _decide(client, as_user, project_id, 1, "discard").status_code == 409


def test_only_an_editor_of_all_the_data_applies_or_discards_a_candidate(
    app, client, project_id, as_user, connector
):
    from application.projects.access import Role
    from core.query.firewall import DataScope

    candidate(app, client, project_id, as_user, connector)
    app.state.projects.add_member(project_id, "vic", Role.VIEWER)
    # An editor kept to part of the data (the screen gives a scope to viewers only; the
    # check is the data's, not the role's): what a candidate adds is the whole data's.
    app.state.projects.add_member(project_id, "eve", Role.EDITOR)
    app.state.projects.set_scope(
        project_id, "eve", DataScope(tables=frozenset({"game_dw.sales_txn"}))
    )
    for user, status in (("vic", 403), ("eve", 403), ("mallory", 404)):
        for action in ("promote", "discard", "republish"):
            refused = _decide(client, as_user, project_id, 2, action, user=user)
            assert refused.status_code == status, (user, action, refused.status_code)
    found = versions(app, project_id)
    assert (found[2].status, found[2].decisions) == ("candidate", [])
    assert app.state.knowledge.active(project_id).version == 1


def test_a_candidate_made_before_a_newer_version_is_not_applied_from_the_screen(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    # An editor's edit applied while v2 waits: v3, made from v1, is not in v2.
    client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"changes": [relabel(app, project_id)], "apply": True},
        headers=as_user("alice"),
    )
    refused = _decide(client, as_user, project_id, 2, "promote")
    assert refused.status_code == 409
    assert "v1에서" in refused.json()["detail"] and "v3" in refused.json()["detail"]
    assert "force" not in refused.json()["detail"]  # nothing the screen offers
    assert app.state.knowledge.active(project_id).version == 3
    assert versions(app, project_id)[2].decisions == []
    # Its changes are read against the active version: the edit it lacks is told too.
    changes = client.get(
        f"/projects/{project_id}/knowledge/versions/2/changes", headers=as_user("alice")
    ).json()
    assert changes["previous"] == 3
    # Discarding it loses nothing: still the screen's to do.
    assert _decide(client, as_user, project_id, 2, "discard").status_code == 200


@pytest.fixture
def realtime(settings):
    settings.realtime = True


def test_applying_a_candidate_notifies_the_knowledge_readers(
    realtime, app, client, project_id, as_user, connector
):
    from application.realtime import PROTOCOL

    candidate(app, client, project_id, as_user, connector)
    token = client.post("/realtime/ticket", headers=as_user("alice")).json()["ticket"]
    with client.websocket_connect("/realtime/socket", subprotocols=[PROTOCOL, token]) as socket:
        socket.send_json(
            {
                "action": "subscribe",
                "revision": 1,
                "subscriptions": [{"project_id": project_id, "topics": [{"kind": "knowledge"}]}],
            }
        )
        assert socket.receive_json()["type"] == "subscribed"
        assert _decide(client, as_user, project_id, 2, "promote").status_code == 200
        event = socket.receive_json()
        assert (event["kind"], event["project_id"]) == ("knowledge", project_id)


def test_the_graph_is_not_loaded_for_a_candidate(
    app, client, project_id, as_user, connector, settings
):
    from knoria_worker import graph_loader

    candidate(app, client, project_id, as_user, connector)
    loaded: list[str] = []

    def load_modules(endpoint, manifest, artifacts, registry=None):
        loaded.extend(manifest.graphs)
        return {kind: 0 for kind in manifest.graphs}

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("KNORIA_GRAPH_ENDPOINT", "https://graph.test")
        patch.setattr(graph_loader, "get_settings", lambda: settings)
        patch.setattr(graph_loader, "DynamoKnowledgeRepository", lambda _: app.state.knowledge)
        patch.setattr(graph_loader, "S3ArtifactStore", lambda _: app.state.artifacts)
        patch.setattr(graph_loader, "load", lambda *a: loaded.append(a[1]) or 0)
        patch.setattr(graph_loader, "load_modules", load_modules)
        patch.setattr(
            graph_loader,
            "DynamoNamedGraphs",
            lambda _: SimpleNamespace(add=lambda *a: None, names=lambda *a: []),
        )
        skipped = graph_loader.handler({"project_id": project_id, "version": 2}, None)
        assert skipped == {"loaded": False, "skipped": "candidate"} and loaded == []
        assert graph_loader.handler({"project_id": project_id, "version": 1}, None)["loaded"]
        # A number released after its activation lost: nothing to load, said so.
        missing = graph_loader.handler({"project_id": project_id, "version": 99}, None)
        assert missing == {"loaded": False, "skipped": "missing"}
    assert len(loaded) == 2  # the active version's ontology and mapping


def test_a_version_diff_reads_what_the_newest_analysis_of_each_source_measured():
    from application.analysis.analysis_store import measured_relationships, relationships_path
    from application.artifacts import InMemoryArtifactStore

    store = InMemoryArtifactStore()

    def linked(source, run, status):
        pair = {"child_table": "db.a", "parent_table": "db.b", "status": status}
        store.put_json(relationships_path("p", source, run), json.dumps({"relationships": [pair]}))

    linked("s1", "run1", "join")
    linked("s1", "run3", "failed")
    linked("s2", "run2", "shared_domain")
    found = measured_relationships(store, "p", {"s1", "s2"}, ["run1", "run2", "run3"])
    assert [r["status"] for r in found] == ["failed", "shared_domain"]


def _report(project_id, version, cases, paths):
    from datetime import UTC, datetime

    from application.questions.evaluation import CaseResult, EngineResult, EvaluationReport
    from core.query.path import Fallthrough

    def case(id, spec_match, direct_match, ontop_match=None, passed=False):
        return CaseResult(
            id=id,
            question=id,
            tags=[],
            gold_by="customer",
            status="not_answerable" if passed else "answered",
            match=spec_match,
            fallthrough=[Fallthrough(engine="queryspec", kind="shape", reason="x")]
            if passed
            else [],
            direct=EngineResult(status="answered", match=direct_match, answer_rows=1),
            ontop=None
            if ontop_match is None
            else EngineResult(status="answered", match=ontop_match, answer_rows=1),
            cascade_engine="ontop" if ontop_match is not None and passed else "queryspec",
            cascade_match=bool(ontop_match) if passed and ontop_match is not None else spec_match,
        )

    return EvaluationReport(
        project_id=project_id,
        knowledge_version=version,
        started_at=datetime(2026, 9, 28, tzinfo=UTC),
        cases=[case(*c) for c in cases],
        paths=paths,
    )


def test_a_candidate_is_compared_with_the_active_version_with_ontop_left_out_of_both():
    from application.questions.comparison import compare_reports, render

    # The active version's report ran Ontop: case "b" was answered by it in the cascade.
    active = _report(
        "p",
        1,
        [("a", True, True, True), ("b", False, False, True, True), ("gone", True, True)],
        ["queryspec", "ontop", "direct"],
    )
    candidate = _report(
        "p", 2, [("a", True, True), ("b", False, True, None, True)], ["queryspec", "direct"]
    )
    compared = compare_reports(active, candidate, active_key="ka", candidate_key="kc")

    assert compared.condition["paths"] == ["queryspec", "direct"]
    assert compared.condition["ontop"] == "excluded" and compared.condition["cases"] == 2
    assert compared.condition["only_active"] == ["gone"]
    # Without Ontop, the active cascade for "b" goes to the SQL the model wrote: unmatched.
    assert (compared.active.cascade.matched, compared.candidate.cascade.matched) == (1, 2)
    assert (compared.active.direct.matched, compared.candidate.direct.matched) == (1, 2)
    assert {(f.id, f.path, f.candidate) for f in compared.flipped} == {
        ("b", "direct", True),
        ("b", "cascade", True),
    }
    text = "\n".join(render(compared))
    assert "Ontop excluded" in text and "cascade    EX   1/2 ->   2/2  (+1)" in text


def _typed(id, spec, ontop=None, passed=False):
    """A case read by type too: `spec` and `ontop` are (match, match_v2)."""
    from application.questions.evaluation import CaseResult, EngineResult
    from core.query.path import Fallthrough

    return CaseResult(
        id=id,
        question=id,
        tags=[],
        gold_by="customer",
        status="not_answerable" if passed else "answered",
        match=spec[0],
        match_v2=spec[1],
        fallthrough=[Fallthrough(engine="queryspec", kind="shape", reason="x")] if passed else [],
        ontop=None
        if ontop is None
        else EngineResult(status="answered", match=ontop[0], match_v2=ontop[1], answer_rows=1),
    )


def _typed_report(version, cases):
    from datetime import UTC, datetime

    from application.questions.evaluation import EvaluationReport

    return EvaluationReport(
        project_id="p",
        knowledge_version=version,
        started_at=datetime(2026, 9, 28, tzinfo=UTC),
        cases=cases,
        paths=["queryspec", "ontop"],
    )


def test_a_comparison_judges_by_the_comparison_by_type_where_the_reports_were_read_so():
    from application.questions.comparison import compare_reports, render

    # "a": v1 matched it in both, v2 only in the candidate. "b": the QuerySpec passed it
    # on and Ontop answered; v1 matched it, v2 did not, in the active version's report.
    active = _typed_report(
        1,
        [
            _typed("a", (True, False), (False, False)),
            _typed("b", (False, False), (True, False), passed=True),
        ],
    )
    candidate = _typed_report(
        2,
        [
            _typed("a", (True, True), (False, False)),
            _typed("b", (False, False), (True, True), passed=True),
        ],
    )
    compared = compare_reports(active, candidate)

    assert compared.condition["verdict"] == "v2"
    assert (compared.active.queryspec.matched, compared.candidate.queryspec.matched) == (0, 1)
    assert (compared.active.ontop.matched, compared.candidate.ontop.matched) == (0, 1)
    # The cascade judges Ontop's answer by type too: matched by v1, not by v2.
    assert (compared.active.cascade.matched, compared.candidate.cascade.matched) == (0, 2)
    assert {(f.id, f.path, f.candidate) for f in compared.flipped} == {
        ("a", "queryspec", True),
        ("a", "cascade", True),
        ("b", "ontop", True),
        ("b", "cascade", True),
    }
    assert "verdict v2" in render(compared)[0]


def test_a_comparison_of_reports_kept_before_the_comparison_by_type_is_by_v1_and_says_so():
    from application.questions.comparison import compare_reports, render

    paths = ["queryspec", "ontop", "direct"]
    active = _report("p", 1, [("a", True, True, True), ("b", False, False, True, True)], paths)
    candidate = _report("p", 2, [("a", False, True, True), ("b", False, False, True, True)], paths)
    compared = compare_reports(active, candidate)

    assert compared.condition["verdict"] == "v1"
    assert (compared.active.queryspec.matched, compared.candidate.queryspec.matched) == (1, 0)
    assert (compared.active.cascade.matched, compared.candidate.cascade.matched) == (2, 1)
    assert "verdict v1" in render(compared)[0]


def test_a_comparison_of_one_report_read_by_type_and_one_not_says_it_is_mixed():
    from application.questions.comparison import compare_reports, render

    paths = ["queryspec", "ontop", "direct"]
    active = _report("p", 1, [("a", True, True, True)], paths)
    candidate = _typed_report(2, [_typed("a", (True, False), (True, True))])
    candidate.paths = ["queryspec", "ontop"]
    compared = compare_reports(active, candidate)

    assert compared.condition["paths"] == ["queryspec", "ontop"]
    assert compared.condition["verdict"] == "mixed"
    assert (compared.active.queryspec.matched, compared.candidate.queryspec.matched) == (1, 0)
    assert "judged by v1" in "\n".join(render(compared))


def test_the_cascade_judges_by_v1_unless_asked_to_judge_by_type():
    from application.questions.evaluation import cascade, verdict

    passed = _typed("b", (False, False), (True, False), passed=True)
    engines = {"ontop": passed.ontop}
    assert cascade(passed.status, passed.match, passed.fallthrough, engines) == (
        "ontop",
        True,
        True,
    )
    assert cascade(passed.status, verdict(passed), passed.fallthrough, engines, judged=verdict) == (
        "ontop",
        False,
        True,
    )


def test_an_evaluation_reports_its_cascade_by_type_from_what_its_cases_kept():
    report = _typed_report(
        1,
        [
            _typed("a", (True, True)),
            _typed("b", (False, False), (True, False), passed=True),
            _typed("c", (False, False), (True, True), passed=True),
            _typed("d", (True, None)),  # not read by type
        ],
    )
    assert report.cascade_v2 == {"a": True, "b": False, "c": True, "d": None}
    assert report.cascade_matched_v2 == 2


def test_a_promotion_keeps_the_comparison_it_was_decided_on_with_its_condition(
    app, client, project_id, as_user, connector, worker
):
    candidate(app, client, project_id, as_user, connector)
    artifacts = app.state.artifacts
    keys = {}
    for version, paths in ((1, ["queryspec", "ontop", "direct"]), (2, ["queryspec", "direct"])):
        keys[version] = f"projects/{project_id}/evaluations/x-v{version:04d}.json"
        report = _report(project_id, version, [("a", version == 2, True)], paths)
        artifacts.put_json(keys[version], report.model_dump_json())
    wrong = worker(
        {
            "action": "promote_version",
            "project_id": project_id,
            "version": 2,
            "reason": "비교",
            "compare": [keys[2], keys[2]],
        }
    )
    assert "비교한 평가는 v2과 v2" in wrong["refused"]
    promoted = worker(
        {
            "action": "promote_version",
            "project_id": project_id,
            "version": 2,
            "reason": "QuerySpec EX +1",
            "compare": [keys[1], keys[2]],
        }
    )
    assert promoted["evaluations"] == [keys[2]]
    assert promoted["comparison"]["condition"]["ontop"] == "excluded"
    [decision] = find_version(app.state.knowledge, project_id, 2).decisions
    assert decision.comparison["active"]["queryspec"]["matched"] == 0
    assert decision.comparison["candidate"]["queryspec"]["matched"] == 1


def test_a_promotion_on_runs_of_different_days_is_refused_unless_said_and_said_kept(
    app, client, project_id, as_user, connector, worker
):
    """As compare-versions: runs asked on different days ("어제" reads otherwise on each)
    are not compared unless the operator says so (other_days), and the decision keeps
    that it was said."""
    from datetime import date

    candidate(app, client, project_id, as_user, connector)
    artifacts = app.state.artifacts
    keys = {}
    for version, day in ((1, date(2026, 10, 4)), (2, date(2026, 10, 5))):
        keys[version] = f"projects/{project_id}/evaluations/d-v{version:04d}.json"
        report = _report(project_id, version, [("a", version == 2, True)], ["queryspec"])
        artifacts.put_json(
            keys[version], report.model_copy(update={"today": day}).model_dump_json()
        )
    asked = {
        "action": "promote_version",
        "project_id": project_id,
        "version": 2,
        "reason": "v2",
        "compare": [keys[1], keys[2]],
    }
    refused = worker(dict(asked))
    assert "물은 날이 다릅니다" in refused["refused"]
    assert find_version(app.state.knowledge, project_id, 2).decisions == []
    promoted = worker({**asked, "other_days": True})
    assert promoted["comparison"]["condition"]["other_days"] is True
    [decision] = find_version(app.state.knowledge, project_id, 2).decisions
    assert decision.comparison["condition"]["other_days"] is True


def test_the_versions_list_reads_a_version_never_decided_on_and_one_decided():
    import sys
    from datetime import UTC, datetime
    from pathlib import Path

    from application.knowledge.knowledge_store import KnowledgeVersion, VersionDecision

    sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
    try:
        from knoria_ops import version_line
    finally:
        sys.path.pop(0)
    at = datetime(2026, 9, 28, 1, 2, tzinfo=UTC)
    version = KnowledgeVersion(
        project_id="p",
        version=3,
        created_at=at,
        origin="run-1",
        applied="automatic",
        snapshot_key="s",
        ontology_key="o",
        mapping_key="m",
        tables=2,
        joins=1,
        metrics=4,
        valid_metrics=3,
    )
    assert version_line(version, "active").endswith("tables 2 joins 1 metrics 3/4")
    decided = version.model_copy(
        update={"decisions": [VersionDecision(action="promote", by="op", at=at, reason="ok")]}
    )
    assert version_line(decided, "active").endswith("  promote by op 2026-09-28 01:02: ok")


def test_a_commit_runs_the_tests_of_the_modules_it_changes(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
    try:
        from precommit import tests_for
    finally:
        sys.path.pop(0)
    tests = tmp_path / "packages/core/tests"
    tests.mkdir(parents=True)
    (tests / "test_link.py").write_text("from core.analysis.link import discover\n")
    (tests / "test_other.py").write_text("import core.analysis.linkage\n")
    (tests / "test_plain.py").write_text("x = 1\n")
    assert tests_for(["packages/core/analysis/link.py"], tmp_path) == [
        "packages/core/tests/test_link.py"
    ]
    assert tests_for(["packages/core/tests/test_plain.py", "scripts/x.py"], tmp_path) == [
        "packages/core/tests/test_plain.py"
    ]
    # A module imported by name from its package is imported too (intent.py's prompt pin
    # in a test reading `from core.query import intent, sparql` went unrun).
    (tests / "test_by_name.py").write_text("from core.analysis import link, other\n")
    wrapped = "from core.analysis import (\n    other,\n    link,\n)\n"
    (tests / "test_wrapped.py").write_text(wrapped)
    (tests / "test_near.py").write_text("from core.analysis import linkage\n")
    assert tests_for(["packages/core/analysis/link.py"], tmp_path) == [
        "packages/core/tests/test_by_name.py",
        "packages/core/tests/test_link.py",
        "packages/core/tests/test_wrapped.py",
    ]


def test_a_candidate_is_compared_with_ontop_in_both_when_both_ran_it():
    """Ontop serves the version asked for: a candidate's evaluation runs it, and its
    cascade (QuerySpec, then Ontop, then the SQL the model writes) is compared whole."""
    from application.questions.comparison import compare_reports, render

    paths = ["queryspec", "ontop", "direct"]
    active = _report("p", 1, [("a", True, True, True), ("b", False, False, False, True)], paths)
    candidate = _report("p", 2, [("a", True, True, True), ("b", False, False, True, True)], paths)
    compared = compare_reports(active, candidate, active_key="ka", candidate_key="kc")

    assert compared.condition["paths"] == paths
    assert compared.condition["ontop"] == "included"
    assert compared.condition["cascade"] == "queryspec then ontop then direct"
    assert (compared.active.ontop.matched, compared.candidate.ontop.matched) == (1, 2)
    # "b" passed on by the QuerySpec: Ontop answers it first, before the model's SQL.
    assert (compared.active.cascade.matched, compared.candidate.cascade.matched) == (1, 2)
    assert {(f.id, f.path, f.candidate) for f in compared.flipped} == {
        ("b", "ontop", True),
        ("b", "cascade", True),
    }
    text = "\n".join(render(compared))
    assert "Ontop included" in text and "ontop      EX   1/2 ->   2/2  (+1)" in text


def test_two_runs_asked_on_different_days_are_compared_only_when_the_operator_says_so():
    from datetime import date

    from application.questions.comparison import compare_reports

    cases = [_typed("a", (True, True), (False, False))]
    active = _typed_report(1, cases).model_copy(update={"today": date(2026, 10, 2)})
    candidate = _typed_report(2, cases).model_copy(update={"today": date(2026, 10, 3)})
    with pytest.raises(ValueError, match="물은 날이 다릅니다"):
        compare_reports(active, candidate)
    assert compare_reports(active, candidate, other_days=True).candidate.version == 2
    # Reports kept before the day was said compare as before.
    assert compare_reports(_typed_report(1, cases), _typed_report(2, cases)).active.version == 1


def test_a_discard_for_wrong_measurements_is_recorded_so_its_samples_leave_the_pool(
    app, client, project_id, as_user, connector, worker
):
    """A candidate discarded because its sizes or bounds were wrong says so on its
    decision: the scan floor's samples measured under it are dropped (scan_floor.py)."""
    candidate(app, client, project_id, as_user, connector)
    discarded = worker(
        {
            "action": "discard_version", "project_id": project_id, "version": 2,
            "reason": "bounds 10x under the scans", "measurement_defect": True,
        }
    )  # fmt: skip
    assert discarded["measurement_defect"] is True
    [decision] = find_version(app.state.knowledge, project_id, 2).decisions
    assert decision.measurement_defect


def test_two_runs_of_different_builds_are_compared_only_when_the_operator_says_so():
    """A report that named no build left a form its Ontop wrote impossible to tell
    the build's or the sampling's. A report says its build; two of different builds
    compare only when said, and the comparison keeps both."""
    from application.questions.comparison import compare_reports, render

    cases = [_typed("a", (True, True), (False, False))]
    active = _typed_report(1, cases).model_copy(update={"commit": "a" * 40})
    candidate = _typed_report(2, cases).model_copy(update={"commit": "b" * 40})
    with pytest.raises(ValueError, match="빌드가 다릅니다"):
        compare_reports(active, candidate)
    said = compare_reports(active, candidate, other_builds=True)
    assert said.condition["builds"] == ["a" * 40, "b" * 40] and said.condition["other_builds"]
    assert "--other-builds" in "\n".join(render(said))
    # One build, or a report kept before the build was said: compared as before.
    same = compare_reports(active, candidate.model_copy(update={"commit": "a" * 40}))
    assert same.condition["other_builds"] is False
    old = compare_reports(active, _typed_report(2, cases))
    assert old.condition["builds"] == ["a" * 40, ""]


@pytest.fixture
def client(reviewed_client):
    return reviewed_client


def _held_question(app, project_id, metric_id, *, confirmed=True):
    """A question answered on the active version over `metric_id`, confirmed."""
    from datetime import UTC, datetime

    from application.questions.question_store import Question
    from core.query.answer import Answer
    from core.query.spec import Measure, QuerySpec

    spec = QuerySpec(answerable=True, measures=[Measure(metric=metric_id, label="건수")])
    asked = Question(
        id="question-held", project_id=project_id, question="전체 건수", asked_by="alice",
        asked_at=datetime.now(UTC), status="answered",
        verified_id="verified-1" if confirmed else "",
        answer=Answer(question="전체 건수", knowledge_version=1, status="answered", message="",
                      spec=spec, sql="SELECT 1"),
    )  # fmt: skip
    app.state.questions.put(asked)
    return asked


def _without_metric(app, project_id, number, metric_id):
    """Candidate `number`'s knowledge with `metric_id` taken out, as a re-analysis that lost it."""
    version = find_version(app.state.knowledge, project_id, number)
    snapshot = load_snapshot(app.state.artifacts, version)
    kept = [m for m in snapshot.metrics if m.id != metric_id]
    assert len(kept) < len(snapshot.metrics)
    app.state.artifacts.put_json(
        version.snapshot_key, snapshot.model_copy(update={"metrics": kept}).model_dump_json()
    )


def test_a_candidate_that_breaks_a_confirmed_answer_is_applied_only_when_it_is_meant(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    active = load_snapshot(app.state.artifacts, app.state.knowledge.active(project_id))
    metric = active.metrics[0].id
    _held_question(app, project_id, metric)
    _without_metric(app, project_id, 2, metric)
    root = f"/projects/{project_id}/knowledge"
    read = client.post(f"{root}/impact", json={"candidate": 2}, headers=as_user("alice")).json()
    [broken] = read["differing"]
    assert (broken["how"], broken["confirmed"], read["safe"]) == ("breaks", True, False)
    body = {
        "reason": "검토",
        "base_version": read["base_version"],
        "impact_token": read["impact_token"],
    }
    refused = client.post(f"{root}/versions/2/promote", json=body, headers=as_user("alice"))
    assert refused.status_code == 409
    assert (
        refused.json()["detail"]["code"] == "knowledge.held_answers" and "전체 건수" in refused.text
    )
    # A reading of other changes, or of the version before, is not this one.
    stale = {**body, "impact_token": "other"}
    stale_read = client.post(f"{root}/versions/2/promote", json=stale, headers=as_user("alice"))
    assert stale_read.json()["detail"]["code"] == "knowledge.impact_stale"
    unread = {"reason": "검토"}
    assert (
        client.post(f"{root}/versions/2/promote", json=unread, headers=as_user("alice")).status_code
        == 422
    )
    meant = {**body, "acknowledge_unverified": True}
    promoted = client.post(f"{root}/versions/2/promote", json=meant, headers=as_user("alice"))
    assert promoted.status_code == 200 and promoted.json()["version"] == 2


def test_a_candidate_breaking_only_an_unconfirmed_answer_needs_no_consent(
    app, client, project_id, as_user, connector
):
    candidate(app, client, project_id, as_user, connector)
    active = load_snapshot(app.state.artifacts, app.state.knowledge.active(project_id))
    _held_question(app, project_id, active.metrics[0].id, confirmed=False)
    _without_metric(app, project_id, 2, active.metrics[0].id)
    assert _decide(client, as_user, project_id, 2, "promote").status_code == 200


def test_the_operator_promotion_holds_a_confirmed_answer_back_as_the_screen_does(
    app, client, project_id, as_user, connector, worker
):
    candidate(app, client, project_id, as_user, connector)
    active = load_snapshot(app.state.artifacts, app.state.knowledge.active(project_id))
    _held_question(app, project_id, active.metrics[0].id)
    _without_metric(app, project_id, 2, active.metrics[0].id)
    event = {"action": "promote_version", "project_id": project_id, "version": 2, "reason": "x"}
    refused = worker(event)
    assert "확인된 질문 1개('전체 건수')" in refused["refused"]
    assert app.state.knowledge.active(project_id).version == 1
    assert worker({**event, "meant": True})["version"] == 2
