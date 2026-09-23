"""Where sources live: settings and status in DynamoDB, captured catalogs as S3 objects.

A capture never overwrites an earlier one; the source points at its latest catalog.
"""

import json
from datetime import datetime
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Key
from pydantic import BaseModel

from knoria_core.sources.athena_glue import AthenaGlueConfig
from knoria_core.sources.catalog import Catalog


class CaptureSummary(BaseModel):
    captured_at: datetime
    table_count: int
    catalog_key: str


class Source(BaseModel):
    id: str
    project_id: str
    kind: Literal["athena_glue"]
    name: str
    config: AthenaGlueConfig
    created_at: datetime
    updated_at: datetime
    capture: CaptureSummary
    # The most recent capture failure, kept while the previous catalog stays in use.
    last_error: str = ""


class SourceRepository(Protocol):
    def put(self, source: Source) -> None: ...
    def get(self, project_id: str, source_id: str) -> Source | None: ...
    def list(self, project_id: str) -> list[Source]: ...


class CatalogStore(Protocol):
    def save(self, key: str, catalog: Catalog) -> None: ...
    def load(self, key: str) -> Catalog: ...


def catalog_key(project_id: str, source_id: str, captured_at: datetime) -> str:
    stamp = captured_at.strftime("%Y%m%dT%H%M%S%fZ")
    return f"projects/{project_id}/sources/{source_id}/catalog/{stamp}.json"


class InMemorySourceRepository:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], Source] = {}

    def put(self, source: Source) -> None:
        self._items[(source.project_id, source.id)] = source

    def get(self, project_id: str, source_id: str) -> Source | None:
        return self._items.get((project_id, source_id))

    def list(self, project_id: str) -> list[Source]:
        return [s for (p, _), s in self._items.items() if p == project_id]


class InMemoryCatalogStore:
    def __init__(self) -> None:
        self._items: dict[str, str] = {}

    def save(self, key: str, catalog: Catalog) -> None:
        self._items[key] = catalog.model_dump_json()

    def load(self, key: str) -> Catalog:
        return Catalog.model_validate_json(self._items[key])


class DynamoSourceRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def put(self, source: Source) -> None:
        self._table.put_item(
            Item={
                "PK": f"PROJECT#{source.project_id}",
                "SK": f"SOURCE#{source.id}",
                "source": source.model_dump_json(),
            }
        )

    def get(self, project_id: str, source_id: str) -> Source | None:
        item = self._table.get_item(
            Key={"PK": f"PROJECT#{project_id}", "SK": f"SOURCE#{source_id}"}
        ).get("Item")
        return Source.model_validate_json(item["source"]) if item else None

    def list(self, project_id: str) -> list[Source]:
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project_id}")
            & Key("SK").begins_with("SOURCE#")
        }
        sources: list[Source] = []
        while True:
            page = self._table.query(**query)
            sources += [Source.model_validate_json(i["source"]) for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return sources
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]


class S3CatalogStore:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        self._s3 = boto3.client("s3")

    def save(self, key: str, catalog: Catalog) -> None:
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=catalog.model_dump_json().encode(),
            ContentType="application/json",
        )

    def load(self, key: str) -> Catalog:
        body = self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        return Catalog.model_validate(json.loads(body))
