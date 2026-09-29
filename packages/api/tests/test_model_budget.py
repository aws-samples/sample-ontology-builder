"""A measurement's model cost has a ceiling in code (scripts/model_budget.py): each call
is costed from its usage, and the call that could pass the ceiling is not made."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
from model_budget import Budgeted, BudgetSpent, cost, warmed


class Model:
    """Every call a cold write of 100K tokens and 500 out: $0.3825."""

    def __init__(self):
        self.calls = 0

    def converse(self, **request):
        self.calls += 1
        usage = {"cacheWriteInputTokens": 100_000, "outputTokens": 500, "inputTokens": 0}
        return {"usage": usage}


REQUEST = {"system": [{"text": "x" * 3180}], "messages": [], "inferenceConfig": {"maxTokens": 100}}


def test_each_call_is_costed_from_its_usage_at_the_proxy_prices():
    assert cost({"cacheWriteInputTokens": 100_000, "outputTokens": 500}) == pytest.approx(0.3825)
    assert cost({"cacheReadInputTokens": 1_000_000}) == pytest.approx(0.30)


def test_the_call_that_could_pass_the_ceiling_is_not_made():
    model = Model()
    budgeted = Budgeted(model, max_usd=1.0)

    with pytest.raises(BudgetSpent, match="stopped before call 3"):
        for _ in range(10):
            budgeted.converse(**REQUEST)

    assert model.calls == 2 and budgeted.spent == pytest.approx(0.765)


def test_the_first_item_runs_alone_before_the_rest():
    order: list[int] = []

    got = warmed([1, 2, 3], lambda n: order.append(n) or n * 10, workers=2)

    assert got == [10, 20, 30] and order[0] == 1
