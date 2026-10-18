"""A project's records in DynamoDB and its folders in S3, as its deletion erases them: the
Records and Prefixes of application.projects.project_deletion."""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key

from application.knowledge.project_graph_store import BUCKETS
from application.projects.project_deletion import (
    ERASED,
    Deleting,
    Execution,
    ObjectVersion,
    Place,
    Removed,
    State,
    Tombstone,
    checked,
    execution_of,
    is_project_folder,
    meta_state,
    projects_of,
)

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "DynamoRecords": ("worker",),
    "S3Prefixes": ("api", "evaluator", "steward", "worker", "mcp"),
    "delete_keys": ("worker",),
}


class DynamoRecords:
    """Every item under PROJECT#{id}; the project's own (META) last, so that until then
    a stopped run is known to be unfinished."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def state(self, project_id: str) -> State:
        key = {"PK": f"PROJECT#{checked(project_id)}", "SK": "META"}
        return meta_state(self._table.get_item(Key=key, ConsistentRead=True).get("Item"))

    def erase(self, project_id: str, databases: Iterable[str] = ()) -> int:
        pk = f"PROJECT#{checked(project_id)}"
        keys = []
        partitions = [
            pk,
            *(f"PROJECT_GRAPH#{project_id}#{bucket:02d}" for bucket in range(BUCKETS)),
        ]
        for partition in partitions:
            query: dict[str, Any] = {
                "ConsistentRead": True,
                "KeyConditionExpression": Key("PK").eq(partition),
                "ProjectionExpression": "PK, SK",
            }
            while True:
                page = self._table.query(**query)
                keys += [{"PK": i["PK"], "SK": i["SK"]} for i in page["Items"]]
                if "LastEvaluatedKey" not in page:
                    break
                query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        kept = [k for k in keys if k["SK"] != ERASED]
        delete_keys(self._table, kept)
        # The tombstone after everything else: its first erasure's time kept; erased
        # again (a write landed after it), when.
        now = datetime.now(UTC).isoformat()
        again = len(kept) < len(keys)
        names = sorted(set(databases))
        self._table.update_item(
            Key={"PK": pk, "SK": ERASED},
            UpdateExpression="SET erased_at = if_not_exists(erased_at, :now)"
            + (", late_at = :now" if again else "")
            + (" ADD glue_databases :names" if names else ""),
            ExpressionAttributeValues={":now": now, **({":names": set(names)} if names else {})},
        )
        return len(kept)

    def tombstones(self) -> list[Tombstone]:
        scan: dict[str, Any] = {
            "ConsistentRead": True,
            "FilterExpression": Attr("SK").eq(ERASED),
            "ProjectionExpression": "PK, erased_at, late_at, glue_databases",
        }
        found = []
        while True:
            page = self._table.scan(**scan)
            found += [
                Tombstone(
                    item["PK"].removeprefix("PROJECT#"),
                    datetime.fromisoformat(item["erased_at"]),
                    datetime.fromisoformat(item["late_at"]) if item.get("late_at") else None,
                    tuple(sorted(item.get("glue_databases", set()))),
                )
                for item in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return found
            scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def items(self, project_id: str) -> int:
        page = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"PROJECT#{checked(project_id)}"),
            ProjectionExpression="SK",
            Limit=3,
            ConsistentRead=True,
        )
        count = min(sum(1 for i in page["Items"] if i["SK"] != ERASED), 2)
        if count:
            return count
        for bucket in range(BUCKETS):
            page = self._table.query(
                KeyConditionExpression=Key("PK").eq(f"PROJECT_GRAPH#{project_id}#{bucket:02d}"),
                ProjectionExpression="SK",
                Limit=1,
                ConsistentRead=True,
            )
            if page["Items"]:
                return 1
        return 0

    def forget(self, project_id: str) -> None:
        self._table.delete_item(Key={"PK": f"PROJECT#{checked(project_id)}", "SK": ERASED})

    def deleting(self) -> list[Deleting]:
        # The whole table, for now (hundreds of items): a sparse index on deleting_at is
        # the way once it is large.
        scan: dict[str, Any] = {
            "ConsistentRead": True,
            "FilterExpression": Attr("SK").eq("META") & Attr("deleting_at").exists(),
            "ProjectionExpression": "PK, deleting_at, erase_attempts",
        }
        found = []
        while True:
            page = self._table.scan(**scan)
            found += [
                Deleting(
                    item["PK"].removeprefix("PROJECT#"),
                    datetime.fromisoformat(item["deleting_at"]),
                    int(item.get("erase_attempts", 0)),
                )
                for item in page["Items"]
            ]
            if "LastEvaluatedKey" not in page:
                return found
            scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def tried(self, project_id: str, error: str) -> None:
        self._table.update_item(
            Key={"PK": f"PROJECT#{checked(project_id)}", "SK": "META"},
            UpdateExpression="ADD erase_attempts :one SET erase_error = :error",
            ExpressionAttributeValues={":one": 1, ":error": error[:500]},
            ConditionExpression="attribute_exists(deleting_at)",
        )


def delete_keys(table: Any, keys: list[dict[str, str]]) -> None:
    """The items, the project's own (META) last."""
    with table.batch_writer() as batch:
        for key in keys:
            if key["SK"] != "META":
                batch.delete_item(Key=key)
    for key in keys:
        if key["SK"] == "META":
            table.delete_item(Key=key)


class S3Prefixes:
    """A bucket's folders, each object with every version of it and its delete markers."""

    def __init__(self, bucket: str, client: Any = None) -> None:
        self.bucket = bucket
        self._s3 = client or boto3.client("s3")

    def versions(self, prefix: str) -> Iterator[ObjectVersion]:
        pages = self._s3.get_paginator("list_object_versions").paginate(
            Bucket=self.bucket, Prefix=prefix
        )
        for page in pages:
            for marker, entries in ((False, "Versions"), (True, "DeleteMarkers")):
                for o in page.get(entries, []):
                    if o["Key"].startswith(prefix):
                        yield ObjectVersion(
                            o["Key"], o.get("VersionId") or "null", o.get("Size", 0), marker
                        )

    def any(self, prefix: str) -> bool:
        page = self._s3.list_object_versions(Bucket=self.bucket, Prefix=prefix, MaxKeys=1)
        return bool(page.get("Versions") or page.get("DeleteMarkers"))

    def children(self, parent: str) -> list[str]:
        """The names of the folders directly under `parent`, old versions counted."""
        pages = self._s3.get_paginator("list_object_versions").paginate(
            Bucket=self.bucket, Prefix=parent, Delimiter="/"
        )
        return sorted(
            {
                p["Prefix"][len(parent) :].rstrip("/")
                for page in pages
                for p in page.get("CommonPrefixes", [])
            }
        )

    def delete_prefix(self, prefix: str) -> Removed:
        # A folder of a project, never a bucket's top level.
        if not prefix.endswith("/") or prefix.strip("/").count("/") < 1:
            raise ValueError(f"not a project's folder: {prefix!r}")
        removed = Removed()
        while True:
            # Listed again after each batch: what was deleted is not listed twice.
            batch = []
            for version in self.versions(prefix):
                batch.append(version)
                if len(batch) == 1000:
                    break
            if not batch:
                return removed
            self.delete_versions(batch, removed)

    def delete_versions(self, versions: Iterable[ObjectVersion], removed: Removed) -> Removed:
        """Exactly these versions (each object version for good, each delete marker
        taken away); a batch S3 refused in part raises, and the run can run again."""
        batch: list[ObjectVersion] = []
        for version in versions:
            batch.append(version)
            if len(batch) == 1000:
                self._delete(batch, removed)
                batch = []
        if batch:
            self._delete(batch, removed)
        return removed

    def _delete(self, batch: list[ObjectVersion], removed: Removed) -> None:
        response = self._s3.delete_objects(
            Bucket=self.bucket,
            Delete={
                "Objects": [{"Key": v.key, "VersionId": v.version_id} for v in batch],
                "Quiet": True,
            },
        )
        errors = response.get("Errors", [])
        failed = {(e["Key"], e.get("VersionId", "null")) for e in errors}
        for version in batch:
            if (version.key, version.version_id) not in failed:
                removed.add(version)
        if errors:
            first = errors[0]
            raise RuntimeError(
                f"s3://{self.bucket}: {len(errors)} versions not deleted "
                f"({first.get('Code')}: {first.get('Message')})"
            )


@dataclass
class SharedQueryResults:
    """Query results written before each project had a folder of its own: files named by
    the query, all in one folder. A query's files are the project's when every database
    it names is one of the project's own; one Athena no longer remembers, or one that
    names another project's data too, is not the project's alone and is left."""

    place: Place
    lake_bucket: str
    executions: Callable[[], Iterable[Execution]]
    client: Any = None

    def shared(self) -> Iterator[ObjectVersion]:
        """Every result file outside any project's folder."""
        store = S3Prefixes(self.place.bucket, self.client)
        for version in store.versions(self.place.parent):
            rest = version.key[len(self.place.parent) :]
            if "/" in rest and is_project_folder(rest.split("/", 1)[0]):
                continue
            yield version

    def erase(self, project_id: str, databases: set[str]) -> Removed:
        owners = dict.fromkeys(databases, project_id)
        mine = {
            e.id
            for e in self.executions()
            if projects_of(e, owners, self.lake_bucket) == {project_id}
        }
        files = [v for v in self.shared() if execution_of(v.key) in mine]
        return S3Prefixes(self.place.bucket, self.client).delete_versions(files, Removed())
