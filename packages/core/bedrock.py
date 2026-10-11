"""What a model call costs: a Converse response's usage counted as every path counts it,
and its price by the model that answered. The client is made in adapters.models.bedrock."""

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Price:
    """Dollars a million tokens of one model: read fresh, written to the cache, read from
    it, and answered."""

    input: float
    write: float
    read: float
    output: float


def cached_at(input: float, output: float) -> Price:
    """A model's price with Bedrock's prompt-cache pricing: a cache write is 1.25 times an
    input token, a cache read a tenth of one."""
    return Price(input, input * 1.25, input * 0.1, output)


# Bedrock's on-demand prices; none is read from AWS here. Each says where it comes from. A
# model not here has no price: its cost is said as unknown, never as another model's (usd).
# The Claude 5 and 5.5 models: the user's Bedrock price table, 2026-10-11 (USD a million
# tokens; a cache write at the 5-minute cache's price, the cache the paths use).
HAIKU_5_5 = Price(input=0.11, write=0.1375, read=0.011, output=0.55)
SONNET_5_5 = Price(input=2.20, write=2.75, read=0.11, output=11.00)
OPUS_5_5 = Price(input=4.40, write=5.50, read=0.22, output=22.00)
SONNET_5 = Price(input=2.20, write=2.75, read=0.22, output=11.00)
OPUS_5 = Price(input=5.50, write=6.875, read=0.55, output=27.50)
# The judge model's on-demand price, $1 in / $5 out (scripts/knowledge_vs_reference.py).
HAIKU_4_5 = cached_at(1.0, 5.0)

# By the model's own id (a Bedrock model id, its inference-profile prefix dropped: model).
# The models no longer asked keep their price: stored questions and runs name them.
PRICES: dict[str, Price] = {
    "anthropic.claude-sonnet-5-5": SONNET_5_5,
    "anthropic.claude-opus-5-5": OPUS_5_5,
    "anthropic.claude-haiku-5-5": HAIKU_5_5,
    "anthropic.claude-sonnet-5": SONNET_5,
    "anthropic.claude-opus-5": OPUS_5,
    "anthropic.claude-haiku-4-5-20251001-v1:0": HAIKU_4_5,
}

# A cross-region inference profile's prefix (global., us., apac., ...): the profile routes
# to the model it names, priced as that model.
_PROFILE = re.compile(r"^[a-z]{2,6}\.(?=anthropic\.)")


def model(model_id: str) -> str:
    """The model `model_id` calls: an inference profile's prefix dropped."""
    return _PROFILE.sub("", model_id)


def price_of(model_id: str) -> Price | None:
    """`model_id`'s price (a model or its inference profile); None: not known."""
    return PRICES.get(model(model_id))


def tokens_of(usage: dict[str, Any]) -> dict[str, int]:
    """A Converse response's usage as every path counts it: read fresh, read from the
    cache, written to it (a cold question's dearest part), and answered."""
    return {
        "input": usage.get("inputTokens", 0),
        "cached": usage.get("cacheReadInputTokens", 0),
        "written": usage.get("cacheWriteInputTokens", 0),
        "output": usage.get("outputTokens", 0),
    }


def usd(tokens: dict[str, int], model_id: str) -> float | None:
    """What `tokens` (tokens_of, or their sum) cost at `model_id`'s price; None: the
    model has no price here (said as unknown, not priced as another)."""
    price = price_of(model_id)
    if price is None:
        return None
    return (
        tokens.get("input", 0) * price.input
        + tokens.get("cached", 0) * price.read
        + tokens.get("written", 0) * price.write
        + tokens.get("output", 0) * price.output
    ) / 1e6
