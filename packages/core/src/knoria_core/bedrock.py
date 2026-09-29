"""The one place a model client is made. Outside Lambda a Bedrock API key the environment
holds is dropped first: an agent harness sets AWS_BEARER_TOKEN_BEDROCK (a key of another
account) in every shell, and boto3 prefers it to the operator's AWS profile, so the
model would be asked as someone else. The deployed functions hold no such key and are
left as they are. Which account answers is said by the scripts that ask
(scripts/model_account.py), which call STS; this needs no network."""

import logging
import os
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
