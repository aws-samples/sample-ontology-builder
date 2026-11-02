"""A removed membership ends its stream as a refusal without breaking later requests."""

import json

from application.questions.agent_loop import ModelReply
from packages.apps.answerer.tests.test_agent import Model, create, run


def test_deletion_between_project_and_scope_reads_is_one_streams_404(
    app, client, as_user, connected, monkeypatch
):
    app.state.agent_chat = True
    receipt = create(client, as_user, connected)
    service = app.state.agent_service
    service.claim(service.get(connected, receipt["turn"]["id"], "alice"))
    projects = app.state.projects
    scope_of = projects.scope_of
    checked = []

    def scope_after_deletion(project, user):
        if project == connected:
            checked.append(user)
            projects.close(project)
        return scope_of(project, user)

    monkeypatch.setattr(projects, "scope_of", scope_after_deletion)
    routing = Model(ModelReply([{"text": "private answer"}]))
    events = run(app, routing, connected, receipt["turn"]["id"])
    assert events[-1]["type"] == "error" and events[-1]["status"] == 404
    assert checked == ["alice"]
    assert "private answer" not in json.dumps(events)
    assert routing.requests == []

    # The refusal belongs to this observation; the same process can serve another project.
    other = client.post("/projects", json={"name": "other"}, headers=as_user("bob")).json()["id"]
    next_receipt = create(client, lambda _: as_user("bob"), other, nonce="agent-after-deletion")
    next_events = run(
        app, Model(ModelReply([{"text": "Ready"}])), other, next_receipt["turn"]["id"], user="bob"
    )
    assert next_events[-1]["type"] == "done"
