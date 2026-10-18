import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    from conversation_latency import ColdBudget, summarize
    from model_budget import BudgetSpent
finally:
    sys.path.pop(0)


def test_report_distinguishes_usage_missing_hits_tokens_and_slow_failures():
    rows = [
        {
            "arm": "A",
            "elapsed_ms": 100,
            "usage": {"inputTokens": 100, "cacheWriteInputTokens": 10},
        },
        {"arm": "A", "elapsed_ms": 200, "usage": {"cacheReadInputTokens": 110}},
        {"arm": "A", "elapsed_ms": 300, "grade": {"invalid": 1}},
    ]
    report = summarize(rows)["A"]
    assert report["calls"] == 3 and report["usage_missing"] == 1
    assert report["cache_hit_calls"] == 1
    assert report["cache_read_token_share"] == 0.5
    assert report["p95_ms"] == 300 and report["invalid_or_uncompiled"] == 1
    assert summarize([])["B"]["p95_ms"] is None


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
