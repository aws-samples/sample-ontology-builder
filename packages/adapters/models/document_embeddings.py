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
RUNS_AS = {"DocumentEmbeddings": ("api", "worker", "mcp")}


class DocumentEmbeddings:
    def __init__(self, model: str = MODEL, region: str = "us-east-1") -> None:
        self.model, self.region = model, region
        self._queries = lru_cache(maxsize=128)(self._embed)

    @cached_property
    def client(self) -> Any:
        # The one factory (it drops a foreign Bedrock key); the embeddings' region is theirs.
        return model_client(
            Config(
                read_timeout=60,
                retries={"mode": "adaptive", "max_attempts": 3},
                max_pool_connections=16,
            ),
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
