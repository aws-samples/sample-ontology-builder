"""A measurement's model cost has a ceiling in code (scripts/model_budget.py): each call
is costed from its usage, and the call that could pass the ceiling is not made."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
from model_budget import Budgeted, BudgetSpent, cost, warmed


class Model:
    """The first call writes 100K tokens, the rest read them; 500 out each."""

    def __init__(self):
        self.calls = 0

    def converse(self, **request):
        self.calls += 1
        kind = "cacheWriteInputTokens" if self.calls == 1 else "cacheReadInputTokens"
        return {"usage": {kind: 100_000, "outputTokens": 500}}


# 100K tokens before the cache point: written the first time ($0.45 bound), read after.
REQUEST = {
    "system": [{"text": "x" * 318_000}, {"cachePoint": {"type": "default"}}],
    "messages": [],
    "inferenceConfig": {"maxTokens": 100},
}


def test_each_call_is_costed_from_its_usage_at_the_proxy_prices():
    assert cost({"cacheWriteInputTokens": 100_000, "outputTokens": 500}) == pytest.approx(0.3825)
    assert cost({"cacheReadInputTokens": 1_000_000}) == pytest.approx(0.30)


def test_the_call_that_could_pass_the_ceiling_is_not_made():
    model = Model()
    budgeted = Budgeted(model, max_usd=0.6)

    # $0.3825 written, then $0.0375 a read ($0.0375 bound + a fifth, $0.0015 of output).
    with pytest.raises(BudgetSpent) as stopped:
        for _ in range(100):
            budgeted.converse(**REQUEST)

    assert budgeted.spent <= 0.6 and model.calls >= 5
    assert f"stopped before call {model.calls + 1}" in str(stopped.value)


def test_a_prefix_not_sent_before_is_bounded_as_written():
    budgeted = Budgeted(Model(), max_usd=0.3)

    with pytest.raises(BudgetSpent, match="stopped before call 1"):
        budgeted.converse(**REQUEST)


def test_the_first_item_runs_alone_before_the_rest():
    order: list[int] = []

    got = warmed([1, 2, 3], lambda n: order.append(n) or n * 10, workers=2)

    assert got == [10, 20, 30] and order[0] == 1
