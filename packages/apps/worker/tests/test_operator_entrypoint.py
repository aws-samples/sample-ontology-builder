"""Operator dispatch cannot be reached through the application worker's entrypoint."""

from types import SimpleNamespace

import pytest

from knoria_worker import analysis_worker, operator_worker


@pytest.mark.parametrize(
    "action", sorted(set(operator_worker.ACTIONS) - set(analysis_worker.ACTIONS))
)
def test_analysis_entry_rejects_every_operator_only_action_before_reading_a_project(
    monkeypatch, action
):
    monkeypatch.setattr(
        analysis_worker, "project_open", lambda _: pytest.fail("project read before rejection")
    )
    with pytest.raises(ValueError, match="unknown action"):
        analysis_worker.handler({"action": action, "project_id": "p"}, None)


@pytest.mark.parametrize("key", ["ops-results/x.json", "projects/p/x.json", "", None])
def test_analysis_entry_rejects_result_keys_even_on_an_ordinary_action(monkeypatch, key):
    monkeypatch.setitem(
        analysis_worker.ACTIONS, "publish", lambda: pytest.fail("action started before rejection")
    )
    with pytest.raises(ValueError, match="operator result keys"):
        analysis_worker.handler({"action": "publish", "result_key": key}, None)


@pytest.mark.parametrize("action", ["delete_project", "profile", "unknown", None, []])
def test_operator_entry_rejects_unknown_actions_without_writing_a_result(monkeypatch, action):
    monkeypatch.setattr(
        operator_worker, "S3ArtifactStore", lambda _: pytest.fail("result store opened")
    )
    with pytest.raises(ValueError, match="unknown operator action"):
        operator_worker.handler({"action": action, "result_key": "ops-results/x"}, None)


def test_operator_actions_keep_the_project_deletion_fence(monkeypatch):
    monkeypatch.setattr(analysis_worker, "project_open", lambda _: False)
    monkeypatch.setitem(
        operator_worker.ACTIONS, "promote_version", lambda: pytest.fail("deleted project changed")
    )
    assert operator_worker.handler({"action": "promote_version", "project_id": "p"}, None) == {
        "skipped": "project.deleted"
    }


def test_erasure_sweep_keeps_the_invocation_deadline(monkeypatch):
    calls = []
    monkeypatch.setitem(
        operator_worker.ACTIONS,
        "redrive_erasures",
        lambda: lambda event, remaining: calls.append(remaining()) or {"redriven": []},
    )
    context = SimpleNamespace(get_remaining_time_in_millis=lambda: 123000)
    assert operator_worker.handler({"action": "redrive_erasures"}, context) == {"redriven": []}
    assert calls == [123]


def test_post_promotion_translation_continues_on_the_analysis_worker(monkeypatch):
    calls = []
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "operator")
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: SimpleNamespace(question_function_name="analysis"),
    )
    monkeypatch.setattr(
        analysis_worker,
        "translation_starter",
        lambda function: lambda project, round_: calls.append((function, project, round_)),
    )
    analysis_worker._start_translation("p")
    assert calls == [("analysis", "p", 0)]
