"""The model is asked as the operator's AWS profile, never as a Bedrock API key the shell
happens to hold: an agent harness sets AWS_BEARER_TOKEN_BEDROCK (a key of another
account), and boto3 prefers it to AWS_PROFILE. The key is dropped from this process, and
the account that will answer is said, so a check's log shows whose model it asked."""

import os
import sys

KEY = "AWS_BEARER_TOKEN_BEDROCK"


def as_profile() -> str:
    """Drop the key, and the account the profile's credentials are of."""
    import boto3

    if not os.environ.get("AWS_PROFILE"):
        # With no profile boto3 would take whatever credentials it finds: another account's.
        sys.exit(
            "AWS_PROFILE is not set: put AWS_PROFILE=<profile> in ~/.config/knoria/aws.env "
            "(mise.toml reads it), or run under `mise exec --`"
        )
    dropped = os.environ.pop(KEY, None) is not None
    account: str = boto3.client("sts").get_caller_identity()["Account"]
    said = f" ({KEY} in the environment dropped)" if dropped else ""
    print(f"model asked as account {account}{said}", file=sys.stderr)
    return account
