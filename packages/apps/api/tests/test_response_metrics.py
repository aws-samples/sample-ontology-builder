"""Display timing is owned, bounded, non-blocking and counted once across retries."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from application.projects.access import Role
from application.questions.agent_models import (
    AgentTurn,
    CalculationReady,
    NarrationLine,
    TurnStep,
    view,
)
from application.questions.agent_steps import close, note_ready, observe_calculation
from application.questions.response_metrics import (
    DisplayTiming,
    display_finished,
    server_finished,
)

SAMPLE = {
    "origin": "submit",
    "first_feedback_ms": 100,
    "first_result_ms": 400,
    "max_silence_ms": 900,
    "total_ms": 1300,
    "backgrounded": False,
}


def metrics(capsys):
    return [
        parsed
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{") and "_aws" in (parsed := json.loads(line))
    ]


@pytest.fixture
def ended(app, client, as_user):
    app.state.agent_chat = True
    project = client.post(
        "/projects", headers=as_user("alice"), json={"name": "Sensitive project"}
    ).json()["id"]
    admitted = client.post(
        f"/projects/{project}/chat/turns",
        headers=as_user("alice"),
        json={"request_id": "one-response-timing-test", "question": "Sensitive customer question"},
    )
    assert admitted.status_code == 202, admitted.text
    repo = app.state.agent_service.turns
    turn = repo.get(project, admitted.json()["turn"]["id"])
    turn.created_at = datetime.now(UTC) - timedelta(seconds=2)
    turn.finished_at = turn.created_at + timedelta(seconds=1)
    turn.first_result_at = turn.created_at + timedelta(milliseconds=500)
    turn.status = "completed"
    repo.save(turn)
    return turn


def send(client, as_user, turn, body=None, user="alice"):
    return client.post(
        f"/projects/{turn.project_id}/chat/turns/{turn.id}/display-timing",
        json=SAMPLE if body is None else body,
        headers=as_user(user),
    )


def test_only_owner_with_current_project_access_can_report(app, client, as_user, ended, capsys):
    assert (
        client.post(
            f"/projects/{ended.project_id}/chat/turns/{ended.id}/display-timing", json=SAMPLE
        ).status_code
        == 401
    )
    assert send(client, as_user, ended, user="bob").status_code == 404
    app.state.projects.add_member(ended.project_id, "bob", Role.VIEWER)
    assert send(client, as_user, ended, user="bob").status_code == 404
    app.state.projects.close(ended.project_id)
    assert send(client, as_user, ended).status_code == 404
    assert metrics(capsys) == []


def test_one_numeric_sample_no_names_or_identifiers(app, client, as_user, ended, capsys):
    for _ in range(3):
        response = send(client, as_user, ended)
        assert response.status_code == 204 and response.content == b""
    [line] = metrics(capsys)
    [directive] = line["_aws"]["CloudWatchMetrics"]
    assert directive["Dimensions"] == [["Origin", "Visibility", "Outcome"]]
    assert (line["Origin"], line["Visibility"], line["Outcome"]) == (
        "submit",
        "foreground",
        "completed",
    )
    assert line["DisplaySamples"] == 1
    assert line["DisplayFirstFeedbackMs"] == 100
    assert line["DisplayFirstResultMs"] == 400
    assert line["DisplayTotalMs"] == 1300
    allowed = {"_aws", "Origin", "Visibility", "Outcome"}
    assert all(isinstance(value, (int, float)) for key, value in line.items() if key not in allowed)
    text = json.dumps(line)
    assert all(value not in text for value in (ended.project_id, ended.id, "Sensitive", "alice"))
    stored = app.state.agent_service.turns.get(ended.project_id, ended.id)
    assert stored.display_timing_reported
    assert "display_timing_reported" not in view(stored).model_dump()


@pytest.mark.parametrize(
    "changes",
    [
        {"origin": "made-up"},
        {"backgrounded": "false"},
        {"total_ms": True},
        {"total_ms": 3_600_001},
        {"max_silence_ms": -1},
        {"first_feedback_ms": "10"},
        {"first_result_ms": 0.5},
        {"first_result_ms": 1500},
        {"first_feedback_ms": None},
        {"max_silence_ms": 2000},
        {"question": "Do not accept private text"},
        {"sample_count": 500},
        {"metric_name": "Injected"},
    ],
)
def test_invalid_or_arbitrary_metrics_are_rejected(client, as_user, ended, changes, capsys):
    assert send(client, as_user, ended, {**SAMPLE, **changes}).status_code == 422
    assert metrics(capsys) == []


@pytest.mark.parametrize("state", ["running", "old", "impossible"])
def test_active_old_or_impossible_observations_are_ignored(
    app, client, as_user, ended, state, capsys
):
    if state == "running":
        ended.status, ended.finished_at = "running", None
    elif state == "old":
        ended.created_at -= timedelta(days=2)
        ended.finished_at -= timedelta(days=2)
    app.state.agent_service.turns.save(ended)
    body = {**SAMPLE, "total_ms": 3_600_000} if state == "impossible" else SAMPLE
    assert send(client, as_user, ended, body).status_code == 204
    assert not app.state.agent_service.turns.get(ended.project_id, ended.id).display_timing_reported
    assert metrics(capsys) == []


def test_null_milestones_are_not_false_zero_latency(client, as_user, ended, capsys):
    body = {
        **SAMPLE,
        "first_feedback_ms": None,
        "first_result_ms": None,
        "origin": "resume",
        "backgrounded": True,
    }
    assert send(client, as_user, ended, body).status_code == 204
    [line] = metrics(capsys)
    assert "DisplayFirstFeedbackMs" not in line and "DisplayFirstResultMs" not in line
    assert line["DisplayFeedbackObserved"] == line["DisplayResultObserved"] == 0
    assert line["Origin"] == "resume" and line["Visibility"] == "backgrounded"


def test_concurrent_tabs_share_one_durable_marker(app, ended, capsys):
    repo = app.state.agent_service.turns
    sample = DisplayTiming.model_validate(SAMPLE)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(
            pool.map(
                lambda _: display_finished(repo, ended.project_id, ended.id, "alice", sample),
                range(16),
            )
        )
    assert len(metrics(capsys)) == 1


def test_emitter_failure_is_nonblocking_and_not_retried(
    app, client, as_user, ended, monkeypatch, caplog
):
    calls = []

    def broken(*_args, **_kwargs):
        calls.append(1)
        raise RuntimeError("sensitive exception content")

    monkeypatch.setattr("application.questions.response_metrics.say", broken)
    assert send(client, as_user, ended).status_code == 204
    assert send(client, as_user, ended).status_code == 204
    assert calls == [1]
    assert "response_metrics.display_failed" in caplog.text
    assert "sensitive exception content" not in caplog.text


def test_storage_failure_is_nonblocking(client, as_user, ended, monkeypatch, caplog):
    def broken(*_args, **_kwargs):
        raise RuntimeError("sensitive storage value")

    monkeypatch.setattr("application.questions.response_metrics._claim", broken)
    assert send(client, as_user, ended).status_code == 204
    assert "sensitive storage value" not in caplog.text


def test_server_milestones_are_separate_from_browser_timings(ended, capsys):
    ended.response_timing_reported = True  # saved with the winning terminal checkpoint
    ended.steps = [
        TurnStep(sequence=1, step="understanding", started_at=ended.created_at),
        TurnStep(
            sequence=2,
            step="searching_schema",
            started_at=ended.created_at + timedelta(milliseconds=200),
        ),
    ]
    ended.narration = [
        NarrationLine(
            sequence=1,
            source="agent",
            text="Sensitive text is not a metric",
            at=ended.created_at + timedelta(milliseconds=100),
        )
    ]
    server_finished(ended)
    [line] = metrics(capsys)
    assert line["ResponseFirstFeedbackMs"] == 100
    assert line["ResponseFirstResultMs"] == 500
    assert line["ResponseTotalMs"] == 1000
    assert line["ResponseMaxMilestoneGapMs"] == 500
    assert "Sensitive" not in json.dumps(line)
    assert line["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [["Outcome"]]


def test_server_never_emits_for_uncommitted_or_running_turn(ended, capsys):
    server_finished(ended)
    ended.response_timing_reported, ended.status = True, "running"
    server_finished(ended)
    assert metrics(capsys) == []


def preview(turn, *, at=200, id="preview-one"):
    return {
        "question_id": "question-one",
        "status": "running",
        "calculation_ready": {
            "id": id,
            "revision": 2,
            "ready_at": (turn.created_at + timedelta(milliseconds=at)).isoformat(),
            "expires_at": (turn.created_at + timedelta(seconds=5)).isoformat(),
        },
    }


@pytest.mark.parametrize("outcome", ["failed", "cancelled", "withheld"])
def test_withdrawn_preview_remains_feedback_but_never_an_early_result(ended, capsys, outcome):
    ended.status, ended.finished_at, ended.first_result_at = "running", None, None
    certificate = preview(ended)
    observed = ended.created_at + timedelta(milliseconds=300)
    assert observe_calculation(ended, "ask-one", certificate, observed)
    assert not observe_calculation(ended, "ask-one", certificate, observed)
    assert ended.first_result_at is None
    withdrawn = {"question_id": "question-one", "status": outcome}
    if outcome == "withheld":
        withdrawn = {"question_id": "question-one", "status": "answered", "withheld": "scope"}
    assert observe_calculation(ended, "ask-one", withdrawn, observed)
    assert ended.calculation_previews == []
    ended.status = "completed" if outcome == "withheld" else outcome
    ended.text = "No accessible result" if outcome == "withheld" else ""
    ended.finished_at = ended.created_at + timedelta(seconds=1)
    close(ended, ended.finished_at)
    ended.response_timing_reported = True
    # The observation survives the same JSON round trip as a durable checkpoint.
    restored = AgentTurn.model_validate_json(ended.model_dump_json())
    assert restored.response_preview_at == [ended.created_at + timedelta(milliseconds=200)]
    assert "response_preview_at" not in view(restored).model_dump()
    server_finished(restored)
    [line] = metrics(capsys)
    assert line["ResponseFirstFeedbackMs"] == line["ResponseFirstPreviewMs"] == 200
    assert line["ResponseMaxMilestoneGapMs"] == 800
    assert line["ResponsePreviewObserved"] == line["ResponseFeedbackObserved"] == 1
    if outcome == "withheld":
        # A final explanation is a response, but is not backdated to the withdrawn data.
        assert line["ResponseFirstResultMs"] == 1000
    else:
        assert line["ResponseResultObserved"] == 0
        assert "ResponseFirstResultMs" not in line
    assert all(secret not in json.dumps(line) for secret in ("question-one", "preview-one"))


def test_successful_preview_and_settled_result_have_separate_times(ended, capsys):
    ended.status, ended.finished_at, ended.first_result_at = "running", None, None
    observe_calculation(
        ended, "ask-one", preview(ended), ended.created_at + timedelta(milliseconds=300)
    )
    result = {"question_id": "question-one", "status": "answered"}
    settled_at = ended.created_at + timedelta(milliseconds=700)
    assert note_ready(ended, "ask-one", result, settled_at)
    observe_calculation(ended, "ask-one", result, settled_at)
    ended.status, ended.text = "completed", "The settled result"
    ended.finished_at = ended.created_at + timedelta(seconds=1)
    close(ended, ended.finished_at)
    ended.response_timing_reported = True
    server_finished(ended)
    [line] = metrics(capsys)
    assert line["ResponseFirstPreviewMs"] == line["ResponseFirstFeedbackMs"] == 200
    assert line["ResponseFirstResultMs"] == 700
    assert line["ResponseMaxMilestoneGapMs"] == 500
    assert line["ResponsePreviewObserved"] == line["ResponseResultObserved"] == 1


def test_close_preserves_active_preview_milestones_before_clearing_them(ended, capsys):
    ended.status, ended.text, ended.first_result_at = "failed", "", None
    ended.response_timing_reported = True
    ended.response_preview_at = [ended.created_at + timedelta(milliseconds=100)]
    ended.calculation_previews = [
        CalculationReady(
            part_id="question-one",
            call_id="ask-one",
            preview_id="replacement-preview",
            ready_at=ended.created_at + timedelta(milliseconds=600),
        )
    ]
    close(ended, ended.finished_at)
    assert ended.calculation_previews == []
    server_finished(ended)
    [line] = metrics(capsys)
    assert line["ResponseFirstPreviewMs"] == line["ResponseFirstFeedbackMs"] == 100
    assert line["ResponseMaxMilestoneGapMs"] == 500
    assert line["ResponseResultObserved"] == 0
    assert "ResponseFirstResultMs" not in line


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_a_failed_turn_has_no_successful_result_latency_even_after_earlier_output(
    ended, capsys, outcome
):
    ended.status = outcome
    ended.response_timing_reported = True
    server_finished(ended)
    [line] = metrics(capsys)
    assert line["ResponseResultObserved"] == line["ResponsePreviewObserved"] == 0
    assert "ResponseFirstResultMs" not in line and "ResponseFirstPreviewMs" not in line
    assert line["ResponseFirstFeedbackMs"] == 500
