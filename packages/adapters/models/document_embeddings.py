"""Nova text embeddings for document retrieval; no silent input truncation."""

import json
import math
from functools import cached_property, lru_cache
from typing import Any

import boto3
from botocore.config import Config

from adapters.models.bedrock import model_client

MODEL = "amazon.nova-2-multimodal-embeddings-v1:0"
DIMENSIONS = 1024
# The answerer embeds a query of agent chat's search_documents (its in-process MCP backend).
RUNS_AS = {"DocumentEmbeddings": ("api", "worker", "mcp", "answerer")}


# Indexing runs in the worker, in its own time.
INDEX_CONFIG = Config(
    read_timeout=60, retries={"mode": "adaptive", "max_attempts": 3}, max_pool_connections=16
)
# A search's query is embedded in the API's request (29 s, API Gateway), before the index
# is asked (adapters.persistence.document_vectors.QUERY_CONFIG): an embedding that does not
# answer within seconds is asked once more, then the search fails. The two at their worst
# (2 x (2 + 5) s here, 2 x (2 + 4) s there) leave the segment reads their time.
QUERY_CONFIG = Config(
    connect_timeout=2,
    read_timeout=5,
    retries={"mode": "standard", "total_max_attempts": 2},
    max_pool_connections=16,
)


class DocumentEmbeddings:
    def __init__(
        self, model: str = MODEL, region: str = "us-east-1", *, interactive: bool = False
    ) -> None:
        self.model, self.region, self.interactive = model, region, interactive
        self._queries = lru_cache(maxsize=128)(self._embed)

    @cached_property
    def client(self) -> Any:
        # The one factory (it drops a foreign Bedrock key); the embeddings' region is theirs.
        return model_client(
            QUERY_CONFIG if self.interactive else INDEX_CONFIG,
            session=boto3.Session(region_name=self.region),
        )

    def __call__(self, text: str, purpose: str) -> list[float]:
        return (
            list(self._queries(text, purpose))
            if purpose == "TEXT_RETRIEVAL"
            else self._embed(text, purpose)
        )

    def _embed(self, text: str, purpose: str) -> list[float]:
        if not text.strip() or len(text) > 8192:
            raise ValueError("Embedding text must contain 1 to 8192 characters")
        if purpose not in {"GENERIC_INDEX", "TEXT_RETRIEVAL"}:
            raise ValueError("Unsupported document embedding purpose")
        response = self.client.invoke_model(
            modelId=self.model,
            contentType="application/json",
            accept="application/json",
            body=json.dumps(
                {
                    "schemaVersion": "nova-multimodal-embed-v1",
                    "taskType": "SINGLE_EMBEDDING",
                    "singleEmbeddingParams": {
                        "embeddingPurpose": purpose,
                        "embeddingDimension": DIMENSIONS,
                        "text": {"truncationMode": "NONE", "value": text},
                    },
                }
            ),
        )
        try:
            body = json.loads(response["body"].read())
        finally:
            response["body"].close()
        values = body.get("embeddings", [])
        if len(values) != 1 or values[0].get("truncatedCharLength") not in {None, 0}:
            raise ValueError("The embedding was incomplete")
        vector = values[0].get("embedding", [])
        if len(vector) != DIMENSIONS or any(
            type(value) not in {int, float} or not math.isfinite(value) for value in vector
        ):
            raise ValueError("Invalid document embedding")
        return [float(value) for value in vector]
