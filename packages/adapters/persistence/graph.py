"""Neptune's SPARQL endpoint, signed with the caller's role (IAM authentication).

Only functions inside the graph VPC reach it: the loader, the graph's one writer, and
the reader, which only reads.
"""

import json
import urllib.parse
import urllib.request
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest


def _post(endpoint: str, form: dict[str, str], timeout: int) -> bytes:
    url = f"https://{endpoint}:8182/sparql"
    body = urllib.parse.urlencode(form).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if "query" in form:
        headers["Accept"] = "application/sparql-results+json"
    request = AWSRequest(method="POST", url=url, data=body, headers=headers)
    session = boto3.Session()
    SigV4Auth(session.get_credentials(), "neptune-db", session.region_name).add_auth(request)
    prepared = urllib.request.Request(url, data=body, headers=dict(request.headers), method="POST")
    with urllib.request.urlopen(prepared, timeout=timeout) as response:
        read: bytes = response.read()
    return read


def update(endpoint: str, sparql: str) -> None:
    _post(endpoint, {"update": sparql}, timeout=120)


def select(endpoint: str, sparql: str, timeout: int = 20) -> list[dict[str, Any]]:
    """The rows of a SELECT, as SPARQL JSON bindings."""
    rows: list[dict[str, Any]] = json.loads(_post(endpoint, {"query": sparql}, timeout))["results"][
        "bindings"
    ]
    return rows
