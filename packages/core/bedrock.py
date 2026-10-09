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


# Bedrock's on-demand prices, as the repo has kept them; none is read from AWS here. Each
# says where it comes from. A model not here has no price: its cost is said as unknown,
# never as another model's (usd).
# The Sonnet-class list price, $3 in / $15 out (core.bedrock's one table before it was by
# model; scripts/gold_derive.py's Sonnet tier).
# TODO(price): check Claude Sonnet 5 on https://aws.amazon.com/bedrock/pricing/ (the page
# could not be read here); Anthropic's own list price for Sonnet 5 is lower.
SONNET_5_ASSUMED = Price(input=3.0, write=3.75, read=0.30, output=15.0)
# The judge model's on-demand price, $1 in / $5 out (scripts/knowledge_vs_reference.py).
HAIKU_4_5 = cached_at(1.0, 5.0)
# The Opus tier, $5 in / $25 out: scripts/gold_derive.py's assumed price for Opus 5.5.
# TODO(price): Claude Opus 5 has no price of its own in the repo; this is the Opus tier's,
# unverified. Check it on the Bedrock pricing page and replace this.
OPUS_5_UNVERIFIED = cached_at(5.0, 25.0)
OPUS_5_5_ASSUMED = cached_at(5.0, 25.0)

# By the model's own id (a Bedrock model id, its inference-profile prefix dropped: model).
PRICES: dict[str, Price] = {
    "anthropic.claude-sonnet-5": SONNET_5_ASSUMED,
    "anthropic.claude-opus-5": OPUS_5_UNVERIFIED,
    "anthropic.claude-opus-5-5": OPUS_5_5_ASSUMED,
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
