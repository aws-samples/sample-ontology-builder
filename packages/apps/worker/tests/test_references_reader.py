"""The deployed analysis has a model read what the columns their names leave unsaid refer to
(core.knowledge.reference_readings), unless it is turned off (Settings.read_references)."""

from types import SimpleNamespace

import pytest

from adapters.models import analysis
from application.settings import Settings
from knoria_worker import analysis_worker


@pytest.mark.parametrize("on", [True, False])
def test_the_worker_s_analysis_is_given_the_reader_unless_it_is_turned_off(monkeypatch, on):
    settings = Settings(
        auth_mode="dev", table_name="table", artifact_bucket="bucket", read_references=on
    )
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    given = analysis_worker._analysis.__wrapped__().references_fn
    assert given is (analysis.read_references_with_bedrock if on else None)


def test_the_reader_asks_the_analysis_s_model_through_the_client_of_a_short_call(monkeypatch):
    asked = []
    monkeypatch.setattr(analysis, "question_client", lambda: "client")
    monkeypatch.setattr(analysis, "get_settings", lambda: SimpleNamespace(llm_model_id="model"))
    monkeypatch.setattr(analysis, "read_references", lambda *args: asked.append(args) or "read")
    assert analysis.read_references_with_bedrock("snapshot") == "read"
    assert asked == [("snapshot", "client", "model")]
