"""What a model call costs: a Converse response's usage counted as every path counts it,
and its price. The client is made in adapters.models.bedrock."""

from typing import Any

# Dollars a million tokens: the Sonnet-class list prices, for what a question cost (the
# worker's metrics) and what a measurement may spend (scripts/model_budget.py).
PRICES = {"input": 3.0, "write": 3.75, "read": 0.30, "output": 15.0}


def tokens_of(usage: dict[str, Any]) -> dict[str, int]:
    """A Converse response's usage as every path counts it: read fresh, read from the
    cache, written to it (a cold question's dearest part), and answered."""
    return {
        "input": usage.get("inputTokens", 0),
        "cached": usage.get("cacheReadInputTokens", 0),
        "written": usage.get("cacheWriteInputTokens", 0),
        "output": usage.get("outputTokens", 0),
    }


def usd(tokens: dict[str, int]) -> float:
    """What `tokens` (tokens_of, or their sum) cost at PRICES."""
    return (
        tokens.get("input", 0) * PRICES["input"]
        + tokens.get("cached", 0) * PRICES["read"]
        + tokens.get("written", 0) * PRICES["write"]
        + tokens.get("output", 0) * PRICES["output"]
    ) / 1e6
