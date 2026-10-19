"""The document vectors in S3 Vectors (one index, Knoria-Data's DocumentVectorIndex): each
capability of application.documents.document_vectors.VectorIndex a class of its own, so
each role runs, and is granted, only what it does (docs/aws-calls.txt)."""

from typing import Any

import boto3
from botocore.config import Config

from application.documents.document_vectors import StoredVector, VectorHit

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "VectorPut": ("worker",),
    "VectorDelete": ("worker", "api"),
    # The answerer: agent chat's search_documents, through its in-process MCP backend. The
    # worker: a registered evaluation's agent (the EvaluationWorker function alone may, by
    # its IAM condition on lambda:SourceFunctionArn).
    "VectorQuery": ("api", "mcp", "answerer", "worker"),
}
# Vectors per PutVectors and keys per DeleteVectors (the service's limit, 500 each).
BATCH = 500
# A search runs in the API's request (29 s, API Gateway) after the query's embedding:
# a query that does not answer within seconds is retried once, then the search fails.
QUERY_CONFIG = Config(
    connect_timeout=2, read_timeout=4, retries={"mode": "standard", "total_max_attempts": 2}
)
# Writes run in the worker; the index takes up to 1,000 writes a second: throttling waits.
WRITE_CONFIG = Config(
    connect_timeout=5, read_timeout=30, retries={"mode": "adaptive", "max_attempts": 6}
)


def _client(index_arn: str, config: Config) -> Any:
    # arn:aws:s3vectors:<region>:<account>:bucket/<bucket>/index/<index>
    parts = index_arn.split(":")
    if len(parts) != 6 or parts[2] != "s3vectors" or "/index/" not in parts[5]:
        raise ValueError(f"Not a vector index ARN: {index_arn!r}")
    return boto3.client("s3vectors", region_name=parts[3], config=config)


class VectorPut:
    def __init__(self, index_arn: str) -> None:
        self.index_arn = index_arn
        self._s3vectors = _client(index_arn, WRITE_CONFIG)

    def __call__(self, vectors: list[StoredVector]) -> None:
        for at in range(0, len(vectors), BATCH):
            self._s3vectors.put_vectors(
                indexArn=self.index_arn,
                vectors=[
                    {"key": v.key, "data": {"float32": v.data}, "metadata": v.metadata}
                    for v in vectors[at : at + BATCH]
                ],
            )


class VectorDelete:
    def __init__(self, index_arn: str, *, interactive: bool = False) -> None:
        self.index_arn = index_arn
        # The API deletes in a person's request; the worker in its own time.
        self._s3vectors = _client(index_arn, QUERY_CONFIG if interactive else WRITE_CONFIG)

    def __call__(self, keys: list[str]) -> None:
        # A key that is not there is no error: deleting again is free.
        for at in range(0, len(keys), BATCH):
            self._s3vectors.delete_vectors(indexArn=self.index_arn, keys=keys[at : at + BATCH])


class VectorQuery:
    """The nearest vectors under a metadata filter (which needs s3vectors:GetVectors beside
    QueryVectors, as returning their metadata does)."""

    def __init__(self, index_arn: str) -> None:
        self.index_arn = index_arn
        self._s3vectors = _client(index_arn, QUERY_CONFIG)

    def __call__(
        self, vector: list[float], expression: dict[str, Any], top_k: int
    ) -> list[VectorHit]:
        response = self._s3vectors.query_vectors(
            indexArn=self.index_arn,
            topK=top_k,
            queryVector={"float32": vector},
            filter=expression,
            returnMetadata=True,
            returnDistance=True,
        )
        return [
            VectorHit(str(v["key"]), float(v["distance"]), dict(v.get("metadata") or {}))
            for v in response.get("vectors", [])
        ]
