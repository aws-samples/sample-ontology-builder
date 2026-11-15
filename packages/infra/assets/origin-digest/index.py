"""Deployment-only digest; CloudFormation and the API receive no plaintext origin secret."""

import hashlib
from typing import Any

import boto3
from botocore.exceptions import ClientError


def handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    props = event["ResourceProperties"]
    physical = "origin-digest-" + hashlib.sha256(props["SecretArn"].encode()).hexdigest()
    if event["RequestType"] == "Delete":
        return {"PhysicalResourceId": physical}
    arguments = {"SecretId": props["SecretArn"]}
    if props.get("VersionId"):
        arguments["VersionId"] = props["VersionId"]
    try:
        value = boto3.client("secretsmanager").get_secret_value(**arguments)
    except ClientError as error:
        if error.response["Error"]["Code"] == "ResourceNotFoundException":
            raise ValueError(
                "The configured origin secret version is unavailable. "
                "Preserve its staging label or follow the explicit rotation runbook."
            ) from None
        raise
    secret = value["SecretString"]
    if not isinstance(secret, str) or not secret:
        raise ValueError("The origin verification secret is empty.")
    return {
        "PhysicalResourceId": physical,
        "Data": {
            "Digest": hashlib.sha256(secret.encode()).hexdigest(),
            "VersionId": value["VersionId"],
        },
    }
