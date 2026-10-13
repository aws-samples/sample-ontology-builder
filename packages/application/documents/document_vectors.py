"""The document vectors' index (S3 Vectors, adapters.persistence.document_vectors): what
the search asks of it, each capability on its own so a role is handed only the ones it is
granted, and the in-memory stand-in that local runs and the tests use.

The stand-in refuses what the service refuses (docs.aws.amazon.com/AmazonS3/latest/
userguide/s3-vectors-limitations.html, 2026-10-13): a test that passes on it does not send
a request the service would turn down."""

import json
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# The index's metadata that is returned but never filtered on (CfnIndex
# nonFilterableMetadataKeys in packages/infra/stacks/data-stack.ts; fixed at creation).
# Everything else (project_id, document_id, analysis_version) is filterable.
NON_FILTERABLE = ("segment", "start", "end", "source_sha256")
# The service's limits this code stays within.
MAX_KEY = 1024
FILTERABLE_BYTES = 2048
METADATA_BYTES = 40 * 1024
# One page of a query (more needs nextToken; the search never asks for more).
MAX_TOP_K = 100
# Constraints per query filter on an ENHANCED index (every bucket made since 2026-09-30):
# each value compared is one, the values of an $in each one.
MAX_FILTER_CONSTRAINTS = 100


@dataclass(frozen=True)
class StoredVector:
    key: str
    data: list[float]
    metadata: dict[str, Any]


@dataclass(frozen=True)
class VectorHit:
    key: str
    # Cosine distance: 1 - cosine similarity.
    distance: float
    metadata: dict[str, Any]


Put = Callable[[list[StoredVector]], None]
Delete = Callable[[list[str]], None]
Query = Callable[[list[float], dict[str, Any], int], list[VectorHit]]


def _refused(capability: str) -> Callable[..., Any]:
    def refuse(*_: Any) -> Any:
        raise PermissionError(f"This process does not {capability} document vectors")

    return refuse


@dataclass(frozen=True)
class VectorIndex:
    """What one process may do to the index: the worker puts and deletes, the API queries
    and deletes (a document a person deletes), MCP only queries."""

    put: Put = field(default_factory=lambda: _refused("write"))
    delete: Delete = field(default_factory=lambda: _refused("delete"))
    query: Query = field(default_factory=lambda: _refused("query"))


def constraints(expression: Any) -> int:
    """How many constraints a filter has, as the service counts them."""
    if isinstance(expression, dict):
        total = 0
        for name, value in expression.items():
            if name in {"$and", "$or"}:
                total += sum(constraints(part) for part in value)
            elif isinstance(value, dict):
                total += sum(len(v) if isinstance(v, list) else 1 for v in value.values())
            else:
                total += 1
        return total
    raise ValueError("A filter is an object")


def _matches(expression: dict[str, Any], metadata: dict[str, Any]) -> bool:
    for name, value in expression.items():
        if name == "$and":
            if not all(_matches(part, metadata) for part in value):
                return False
        elif name == "$or":
            if not any(_matches(part, metadata) for part in value):
                return False
        elif name in NON_FILTERABLE:
            raise ValueError(f"{name} is not filterable")
        elif isinstance(value, dict):
            for operator, operand in value.items():
                if operator == "$eq":
                    ok = metadata.get(name) == operand
                elif operator == "$in":
                    ok = metadata.get(name) in operand
                else:
                    raise ValueError(f"Unsupported operator {operator}")
                if not ok:
                    return False
        elif metadata.get(name) != value:
            return False
    return True


def _size(metadata: dict[str, Any]) -> int:
    return len(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode())


class InMemoryDocumentVectors:
    """The index's stand-in: one index, its dimension, cosine distance."""

    def __init__(self, dimension: int) -> None:
        self.dimension = dimension
        self.items: dict[str, StoredVector] = {}
        self.queries: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def index(self) -> VectorIndex:
        return VectorIndex(put=self.put, delete=self.delete, query=self.query)

    def put(self, vectors: list[StoredVector]) -> None:
        for vector in vectors:
            if not 1 <= len(vector.key.encode()) <= MAX_KEY:
                raise ValueError("Invalid vector key")
            if len(vector.data) != self.dimension or not all(math.isfinite(v) for v in vector.data):
                raise ValueError("Invalid vector dimensions")
            filterable = {k: v for k, v in vector.metadata.items() if k not in NON_FILTERABLE}
            if _size(filterable) > FILTERABLE_BYTES or _size(vector.metadata) > METADATA_BYTES:
                raise ValueError("Vector metadata exceeds its limit")
        with self._lock:
            for vector in vectors:
                self.items[vector.key] = vector

    def delete(self, keys: list[str]) -> None:
        # Deleting a key that is not there is no error, as in the service.
        with self._lock:
            for key in keys:
                self.items.pop(key, None)

    def query(self, vector: list[float], expression: dict[str, Any], top_k: int) -> list[VectorHit]:
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError("topK exceeds one page")
        if constraints(expression) > MAX_FILTER_CONSTRAINTS:
            raise ValueError("The filter has more constraints than a query takes")
        if len(vector) != self.dimension:
            raise ValueError("Query vector dimensions differ")
        with self._lock:
            self.queries.append(expression)
            found = [v for v in self.items.values() if _matches(expression, v.metadata)]

        def distance(stored: StoredVector) -> float:
            norm = math.sqrt(sum(a * a for a in vector) * sum(b * b for b in stored.data))
            dot = sum(a * b for a, b in zip(vector, stored.data, strict=True))
            return 1 - (dot / norm if norm else 0.0)

        ranked = sorted(((distance(v), v) for v in found), key=lambda pair: pair[0])
        return [VectorHit(v.key, d, dict(v.metadata)) for d, v in ranked[:top_k]]
