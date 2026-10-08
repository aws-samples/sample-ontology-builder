"""The one place a model client is made. Outside Lambda a Bedrock API key the environment
holds is dropped first: an agent harness sets AWS_BEARER_TOKEN_BEDROCK (a key of another
account) in every shell, and boto3 prefers it to the operator's AWS profile, so the
model would be asked as someone else. The deployed functions hold no such key and are
left as they are. Which account answers is said by the scripts that ask
(scripts/model_account.py), which call STS; this needs no network."""

import logging
import os
from functools import cache
from typing import Any

import boto3
from botocore.config import Config

log = logging.getLogger(__name__)

KEY = "AWS_BEARER_TOKEN_BEDROCK"


def drop_foreign_key() -> bool:
    """Drop the key outside Lambda; whether one was dropped."""
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return False
    dropped = os.environ.pop(KEY, None) is not None
    if dropped:
        log.info("bedrock.key_dropped")  # asked as the profile, not the shell's key
    return dropped


def model_client(config: Config | None = None, session: boto3.Session | None = None) -> Any:
    """A bedrock-runtime client asked as the profile's credentials."""
    drop_foreign_key()
    return (session or boto3.Session()).client("bedrock-runtime", config=config)


# A question's model calls: a person waits, and the worker has 900 s for the question and
# every path it passes to. A call waits at most 120 s for its answer (the largest prompt
# answers well inside it) and is asked 3 times in all, the client waiting between them as
# the service throttles; past that the path is refused as model.busy (query/context.py).
QUESTION_CONFIG = Config(
    connect_timeout=10,
    read_timeout=120,
    retries={"mode": "adaptive", "max_attempts": 3},
)


@cache
def question_client() -> Any:
    """The question path's client, made once: its adaptive retries learn the rate."""
    return model_client(QUESTION_CONFIG)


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
