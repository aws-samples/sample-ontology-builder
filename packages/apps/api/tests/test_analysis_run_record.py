"""A published analysis is never made failed by its own record: a record its store
refuses is written with its counts and version alone, and a failure after the version is
written leaves the run succeeded, the failure said (a 69-table source's run had ended
failed though its knowledge version was published)."""

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


def connect(client, as_user, name="p"):
    project = client.post("/projects", json={"name": name}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    [source] = client.app.state.sources.list(project)
    [run] = client.app.state.analyses.list(project, source.id)
    return project, run


def test_a_publish_record_its_store_refuses_is_kept_as_its_counts(
    app, client, as_user, monkeypatch
):
    pipeline = app.state.analysis_starter._pipeline
    put = pipeline.runs.put
    refused = []

    def refuses_the_whole_record(run):
        if run.knowledge_version is not None and run.stage == "publish" and not refused:
            refused.append(run.id)
            raise RuntimeError("Item size has exceeded the maximum allowed size")
        return put(run)

    monkeypatch.setattr(pipeline.runs, "put", refuses_the_whole_record)
    _, run = connect(client, as_user)
    assert refused == [run.id]
    assert (run.status, run.knowledge_version) == ("succeeded", 1)


def test_a_failure_after_the_version_is_written_leaves_the_run_succeeded(app, client, as_user):
    pipeline = app.state.analysis_starter._pipeline
    project, run = connect(client, as_user)
    said = pipeline.fail(
        {
            "project_id": project,
            "run_id": run.id,
            "error": {"Error": "ValidationException", "Cause": "Item size exceeded"},
        }
    )
    assert said == {"status": "succeeded"}
    after = pipeline.runs.get(project, run.id)
    assert (after.status, after.knowledge_version) == ("succeeded", 1)
    assert "ValidationException" in after.error


def test_the_version_the_run_made_is_found_when_its_record_never_said_it(app, client, as_user):
    pipeline = app.state.analysis_starter._pipeline
    project, run = connect(client, as_user)
    unsaid = run.model_copy(update={"status": "running", "knowledge_version": None})
    pipeline.runs.put(unsaid)
    assert pipeline.fail({"project_id": project, "run_id": run.id, "error": {}}) == {
        "status": "succeeded"
    }
    assert pipeline.runs.get(project, run.id).knowledge_version == 1


def test_a_run_that_published_nothing_still_fails(app, client, as_user):
    pipeline = app.state.analysis_starter._pipeline
    project, run = connect(client, as_user)
    other = run.model_copy(update={"id": "analysis-unpublished", "knowledge_version": None})
    pipeline.runs.put(other)
    assert pipeline.fail({"project_id": project, "run_id": other.id, "error": {}}) == {
        "status": "failed"
    }
    assert pipeline.runs.get(project, other.id).status == "failed"
