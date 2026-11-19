"""An evaluation runs a stored prompt set (core/prompts): the deployed one by default, or a
candidate named by its id, measured before it is deployed; the run records which."""

import pytest

from application.projects.access import Role
from core import prompts

from .test_evaluation_agent_path import CONFIG, case, start


@pytest.fixture
def project(client, as_user, app):
    made = client.post("/projects", json={"name": "evaluation"}, headers=as_user("alice"))
    id = made.json()["id"]
    client.post(
        f"/projects/{id}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )
    app.state.projects.add_member(id, "viewer", Role.VIEWER)
    return id


@pytest.fixture
def candidate(monkeypatch):
    texts = {**prompts.bundled(), "test/candidate-only": "a passage only the candidate has"}
    body, found = prompts.encoded(texts), prompts.set_id(texts)

    def read(set_id):
        if set_id != found:
            raise KeyError(set_id)
        return body

    monkeypatch.setattr(prompts, "reader", read)
    prompts._stored.cache_clear()
    yield found
    prompts._stored.cache_clear()
    prompts.use(None)


QUESTION = [case("How many payments were there?", [{"kind": "number", "minimum": 2}])]


def test_a_run_records_the_deployed_set_unless_another_is_named(
    client, as_user, app, project, candidate
):
    app.state.evaluation_start = lambda *_: None
    deployed = start(client, as_user, project, QUESTION)
    assert deployed["prompt_set"] == prompts.pinned_id()
    assert deployed["runtime"]["prompt_set"] == prompts.pinned_id()
    app.state.evaluations.fail_queued(project, deployed["id"], "one run at a time")
    named = start(client, as_user, project, QUESTION, prompt_set=candidate)
    assert named["prompt_set"] == candidate
    # Another set is another configuration: neither run is resumed as the other.
    assert named["runtime"]["prompt_set"] == candidate
    assert named["fingerprint"] != deployed["fingerprint"]


def test_a_set_not_stored_is_refused_before_the_run_is_made(
    client, as_user, app, project, candidate
):
    app.state.evaluation_start = lambda *_: None
    base = f"/projects/{project}/evaluations"
    [made] = [
        client.post(f"{base}/cases", json=c, headers=as_user("alice")).json() for c in QUESTION
    ]
    response = client.post(
        f"{base}/runs",
        json={"case_ids": [made["id"]], "prompt_set": "0" * 64},
        headers=as_user("alice"),
    )
    assert response.status_code == 422
    assert app.state.evaluations.runs(project) == []


def test_the_worker_runs_the_runs_set_for_that_invocation_only(
    client, as_user, app, project, candidate, monkeypatch
):
    from adapters.persistence import evaluation_store
    from application.knowledge import evaluation_runner
    from knoria_worker import analysis_worker

    settings = app.state.connection_settings
    app.state.evaluation_start = lambda *_: None
    run = start(client, as_user, project, QUESTION, prompt_set=candidate)
    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "DynamoProjectRepository", lambda _: app.state.projects)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: settings.model_copy(update={"table_name": "test", "question_function_name": ""}),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    monkeypatch.setattr(analysis_worker, "_AGENT", None)
    ran: list[str] = []

    def execute(*_args, **_kwargs):
        ran.append(prompts.active_id())
        assert prompts.text("test/candidate-only") == "a passage only the candidate has"

    monkeypatch.setattr(evaluation_runner, "execute", execute)
    done = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert done == {"run_id": run["id"]}
    assert ran == [candidate]
    # The warm container's next invocation runs the deployed set again.
    assert prompts.active_id() == prompts.pinned_id()
