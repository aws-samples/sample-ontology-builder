"""The one place a model client is made (core.bedrock: what a call costs). Outside Lambda a
Bedrock API key the environment holds is dropped first: an agent harness sets
AWS_BEARER_TOKEN_BEDROCK (a key of another account) in every shell, and boto3 prefers it
to the operator's AWS profile, so the model would be asked as someone else. The deployed
functions hold no such key and are left as they are. Which account answers is said by
the scripts that ask (scripts/model_account.py), which call STS; this needs no network."""

import logging
import os
from functools import cache
from typing import Any

import boto3
from botocore.config import Config

from adapters.models.forced_tool import ForcedToolAsOutput
from adapters.models.observed import ObservedClient, ObservedStreamingClient
from adapters.persistence import prompt_sets

log = logging.getLogger(__name__)

KEY = "AWS_BEARER_TOKEN_BEDROCK"


# A question's model calls: a person waits, and the worker has 900 s for the question and
# every path it passes to. A call waits at most 120 s for its answer (the largest prompt
# answers well inside it) and is asked 3 times in all. These are per-attempt timeouts,
# not a wall-clock deadline: connects and adaptive backoff also consume the worker's
# remaining time. Later paths reserve that overhead (question_runner.LATER_PATHS_BY).
# Past the retries the path is refused as model.busy (query/context.py).
QUESTION_CONFIG = Config(
    connect_timeout=10,
    read_timeout=120,
    retries={"mode": "adaptive", "total_max_attempts": 3},
)


def drop_foreign_key() -> bool:
    """Drop the key outside Lambda; whether one was dropped."""
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return False
    dropped = os.environ.pop(KEY, None) is not None
    if dropped:
        log.info("bedrock.key_dropped")  # asked as the profile, not the shell's key
    return dropped


def model_client(
    config: Config | None = None,
    session: boto3.Session | None = None,
    *,
    streaming: bool = False,
) -> Any:
    """A bedrock-runtime client asked as the profile's credentials, a forced tool call
    asked as structured output (ForcedToolAsOutput). The prompts it is sent are read
    from their stored set (core/prompts), wherever a model client is made."""
    prompt_sets.install()
    drop_foreign_key()
    observer = ObservedStreamingClient if streaming else ObservedClient
    return ForcedToolAsOutput(
        observer((session or boto3.Session()).client("bedrock-runtime", config=config))
    )


@cache
def question_client() -> Any:
    """The question path's client, made once: its adaptive retries learn the rate."""
    return model_client(QUESTION_CONFIG)
