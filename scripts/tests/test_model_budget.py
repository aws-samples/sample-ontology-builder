"""A measurement's model cost has a ceiling in code (scripts/model_budget.py): each call
is costed from its usage, and the call that could pass the ceiling is not made."""

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
from model_budget import Budgeted, BudgetSpent, cost, warmed


class Model:
    """The first call writes 100K tokens, the rest read them; 500 out each."""

    def __init__(self):
        self.calls = 0

    def converse(self, **request):
        self.calls += 1
        kind = "cacheWriteInputTokens" if self.calls == 1 else "cacheReadInputTokens"
        return {"usage": {kind: 100_000, "outputTokens": 500}}


SONNET = "global.anthropic.claude-sonnet-5-5"
# 100K tokens before the cache point: written the first time ($0.33 bound), read after.
REQUEST = {
    "modelId": SONNET,
    "system": [{"text": "x" * 318_000}, {"cachePoint": {"type": "default"}}],
    "messages": [],
    "inferenceConfig": {"maxTokens": 100},
}


def test_each_call_is_costed_from_its_usage_at_its_model_s_price():
    written = {"cacheWriteInputTokens": 100_000, "outputTokens": 500}
    assert cost(written, SONNET) == pytest.approx(0.2805)
    assert cost({"cacheReadInputTokens": 1_000_000}, SONNET) == pytest.approx(0.11)
    haiku = "global.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert cost({"inputTokens": 1_000_000}, haiku) == pytest.approx(1.0)


def test_a_model_without_a_price_is_not_called():
    model = Model()
    budgeted = Budgeted(model, max_usd=100.0)

    with pytest.raises(BudgetSpent, match="no price"):
        budgeted.converse(**(REQUEST | {"modelId": "global.anthropic.claude-unknown-9"}))
    assert model.calls == 0


def test_the_call_that_could_pass_the_ceiling_is_not_made():
    model = Model()
    budgeted = Budgeted(model, max_usd=0.6)

    # $0.2805 written, then $0.0165 a read ($0.0132 bound + $0.0011 of output).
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


class Slow:
    """A call writes the 100K-token prefix unless a call before it had returned (then it
    reads it), slowly: calls started together are all cold and in flight at once, as
    prompt-ab's first calls of a side are."""

    def __init__(self):
        self.calls = 0
        self.written = False
        self._lock = threading.Lock()

    def converse(self, **request):
        with self._lock:
            self.calls += 1
            kind = "cacheReadInputTokens" if self.written else "cacheWriteInputTokens"
        time.sleep(0.2)
        with self._lock:
            self.written = True
        return {"usage": {kind: 100_000, "outputTokens": 500}}


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_calls_in_parallel_cannot_pass_the_ceiling_together(workers):
    """A cold call is bounded at $0.3311 and costs $0.2805. However many are in flight,
    what is spent stays under the ceiling; eight cold at once, a ceiling of $0.70 holds two
    (counted only on return, all eight were made: $2.24)."""
    model = Slow()
    budgeted = Budgeted(model, max_usd=0.7)

    def one(_):
        try:
            budgeted.converse(**REQUEST)
        except BudgetSpent:
            return "stopped"
        return "made"

    with ThreadPoolExecutor(workers) as pool:
        made = list(pool.map(one, range(8)))

    assert budgeted.spent <= 0.7 and budgeted.held == pytest.approx(0)
    assert model.calls == made.count("made")
    if workers == 8:
        assert model.calls == 2


def test_a_call_that_fails_holds_nothing_after():
    class Failing:
        def converse(self, **request):
            raise RuntimeError("throttled")

    budgeted = Budgeted(Failing(), max_usd=1.0)
    with pytest.raises(RuntimeError):
        budgeted.converse(**REQUEST)
    assert budgeted.held == pytest.approx(0) and budgeted.spent == 0


def test_conservative_measurement_retains_unknown_cost_and_does_not_assume_cache_hits():
    class Failing:
        calls = 0

        def converse(self, **request):
            self.calls += 1
            raise TimeoutError("response lost")

    provider = Failing()
    budget = Budgeted(provider, 10, conservative=True)
    cold = budget.bound(REQUEST)
    budget._sent(REQUEST)
    assert budget.bound(REQUEST) == cold
    with pytest.raises(TimeoutError):
        budget.converse(**REQUEST)
    assert budget.unknown == cold and budget.spent == 0 and budget.held == 0
    budget.max_usd = cold
    with pytest.raises(BudgetSpent):
        budget.converse(**REQUEST)
    assert provider.calls == 1
