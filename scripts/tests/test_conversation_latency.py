import json
import sys
from pathlib import Path

import pytest

from core.query.execution_policy import policy

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import conversation_latency
    from conversation_latency import ColdBudget, summarize
    from model_budget import BudgetSpent
finally:
    sys.path.pop(0)


def test_report_distinguishes_usage_missing_hits_tokens_and_slow_failures():
    rows = [
        {
            "arm": "baseline",
            "elapsed_ms": 100,
            "usage": {"inputTokens": 100, "cacheWriteInputTokens": 10},
        },
        {"arm": "baseline", "elapsed_ms": 200, "usage": {"cacheReadInputTokens": 110}},
        {"arm": "baseline", "elapsed_ms": 300, "grade": {"invalid": 1}},
    ]
    report = summarize(rows)["baseline"]
    assert report["calls"] == 3 and report["usage_missing"] == 1
    assert report["cache_hit_calls"] == 1
    assert report["cache_read_token_share"] == 0.5
    assert report["p95_ms"] == 300 and report["invalid_or_uncompiled"] == 1
    assert summarize([])["detail"]["p95_ms"] is None


@pytest.mark.parametrize("stable", [False, True])
def test_dry_comparison_renders_only_the_two_cache_arms_without_model_samples(
    monkeypatch, tmp_path, stable
):
    def forbidden(*args, **kwargs):
        pytest.fail("a dry comparison must not initialize a live model or AWS profile")

    monkeypatch.setattr(conversation_latency, "as_profile", forbidden)
    monkeypatch.setattr(conversation_latency, "model_client", forbidden)
    output = tmp_path / "dry.json"
    args = ["conversation_latency", "--out", str(output)]
    if stable:
        args.append("--stable")
    monkeypatch.setattr(sys, "argv", args)

    assert conversation_latency.main() == 0

    report = json.loads(output.read_text())
    arms = ["baseline", "stable" if stable else "detail"]
    assert report["schema"] == 2 and report["experiment"] == "prompt_cache"
    assert report["mode"] == "dry_run" and report["arms"] == arms
    assert report["planned_calls"] == 12 and report["rows"] == []
    assert report["estimated_usd"] is None
    assert report["input_equivalence"] is (not stable)
    assert list(report["request_fingerprints"]) == arms
    for arm in arms:
        assert set(report["request_fingerprints"][arm]) == {"intent", "direct", "sparql"}
        assert all(len(value) == 64 for value in report["request_fingerprints"][arm].values())
        assert report["summary"][arm]["calls"] == 0
        assert report["summary"][arm]["usage_missing"] == 0
        assert report["summary"][arm]["p50_ms"] is None
        assert report["summary"][arm]["p95_ms"] is None


@pytest.mark.parametrize("stable", [False, True])
def test_live_schedule_repeats_each_cache_request_without_executing_a_real_model(
    monkeypatch, tmp_path, stable
):
    calls = []

    class RecordedBudget:
        spent = 0

        def converse(self, **request):
            calls.append((policy().cache, request))
            return {"usage": {"inputTokens": 1}}

    client = object()
    monkeypatch.setattr(conversation_latency, "as_profile", lambda: None)
    monkeypatch.setattr(conversation_latency, "model_client", lambda config: client)
    monkeypatch.setattr(conversation_latency, "ColdBudget", lambda *args: RecordedBudget())
    monkeypatch.setattr(conversation_latency, "read_answer", lambda *args: {})
    output = tmp_path / "recorded.json"
    args = ["conversation_latency", "--live", "--out", str(output)]
    if stable:
        args.append("--stable")
    monkeypatch.setattr(sys, "argv", args)

    assert conversation_latency.main() == 0

    report = json.loads(output.read_text())
    arms = ["baseline", "stable" if stable else "detail"]
    assert report["mode"] == "live"
    assert len(calls) == len(report["rows"]) == 12
    for arm in arms:
        assert report["summary"][arm]["calls"] == 6
        assert report["summary"][arm]["usage_missing"] == 0
        assert report["summary"][arm]["tokens"]["inputTokens"] == 6
    for index in range(0, 12, 2):
        first, repeated = report["rows"][index : index + 2]
        assert first["arm"] == repeated["arm"] == calls[index][0]
        assert first["path"] == repeated["path"]
        assert first["repeat"] == 0 and repeated["repeat"] == 1
        assert calls[index] == calls[index + 1]


def test_probe_reserves_a_cold_call_and_refuses_before_exceeding_budget():
    class Client:
        def converse(self, **request):
            raise AssertionError("must refuse before invoking a model")

    budget = ColdBudget(Client(), 0.001)
    request = {
        "modelId": "global.anthropic.claude-sonnet-5-5",
        "system": [{"text": "knowledge " * 1000}, {"cachePoint": {"type": "default"}}],
        "messages": [{"role": "user", "content": [{"text": "question"}]}],
        "inferenceConfig": {"maxTokens": 8000},
    }
    cold = budget.bound(request)
    budget._sent(request)
    assert budget.bound(request) == cold
    with pytest.raises(BudgetSpent):
        budget.converse(**request)
    assert budget.calls == 0
