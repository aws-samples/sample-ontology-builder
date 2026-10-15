"""Conditional identity assignments in the existing project table."""

import uuid
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.persistence.source_epoch import advance, conflicted
from application.knowledge import identifier_store as identifier_rules
from application.knowledge.identifier_store import (
    IdentifierConflict,
    MemberIdentity,
    MemberKind,
    MigrationRun,
    ReferenceReviewRecord,
    TableIdentity,
    locator,
)
from core.knowledge.reference_reviews import ReferenceReview

RUNS_AS = {"DynamoIdentifierRepository": ("api", "worker")}


class DynamoIdentifierRepository:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def reference_reviews(self, project: str) -> list[ReferenceReviewRecord]:
        request: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{project}")
            & Key("SK").begins_with("IDENTIFIER#REFERENCE_REVIEW#"),
            "ConsistentRead": True,
        }
        rows: list[ReferenceReviewRecord] = []
        while True:
            page = self._table.query(**request)
            rows.extend(ReferenceReviewRecord.model_validate_json(i["body"]) for i in page["Items"])
            if "LastEvaluatedKey" not in page:
                return rows
            request["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def save_reference_review(
        self, project: str, review: ReferenceReview, expected: int
    ) -> ReferenceReviewRecord:
        if expected < 0:
            raise ValueError("Expected revision must be nonnegative")
        record = ReferenceReviewRecord(
            project_id=project,
            review=review.model_copy(update={"revision": expected + 1}),
            revision=expected + 1,
        )
        item = {
            **self._key(project, "REFERENCE_REVIEW#" + review.key),
            "body": record.model_dump_json(),
            "revision": record.revision,
        }
        head: dict[str, Any] = {
            "TableName": self._table.name,
            "Item": item,
            "ConditionExpression": "#revision = :expected"
            if expected
            else "attribute_not_exists(PK)",
        }
        if expected:
            head.update(
                ExpressionAttributeNames={"#revision": "revision"},
                ExpressionAttributeValues={":expected": expected},
            )
        event = {
            **self._key(project, f"REFERENCE_REVIEW_EVENT#{review.key}#{record.revision:06d}"),
            "body": record.model_dump_json(),
        }
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {"Put": head},
                    self._put(event),
                    advance(self._table.name, project),
                ]
            )
        except ClientError as error:
            if conflicted(error):
                raise IdentifierConflict("Reference review changed") from error
            raise
        return record

    def _key(self, project: str, key: str) -> dict[str, str]:
        return {"PK": f"PROJECT#{project}", "SK": f"IDENTIFIER#{key}"}

    def _get(self, project: str, key: str) -> dict[str, Any] | None:
        found: dict[str, Any] | None = self._table.get_item(
            Key=self._key(project, key), ConsistentRead=True
        ).get("Item")
        return found

    def _put(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "Put": {
                "TableName": self._table.name,
                "Item": item,
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    def table(
        self,
        project: str,
        source: str,
        database: str,
        name: str,
        *,
        proposed_id: str | None = None,
    ) -> TableIdentity:
        location = "TABLE_LOCATION#" + locator(source, database, name)
        previous = self._get(project, location)
        if previous:
            if previous.get("retired"):
                raise IdentifierConflict(
                    "Retired physical location requires explicit new registration"
                )
            found = TableIdentity.model_validate_json(previous["body"])
            if (found.project_id, found.source_id, found.database, found.name) != (
                project,
                source,
                database,
                name,
            ):
                raise IdentifierConflict("Table registry location does not match its record")
            if proposed_id is not None and proposed_id != found.id:
                raise IdentifierConflict("The registry changed after the manifest was prepared")
            return found
        made = TableIdentity(
            id=proposed_id or "table_" + uuid.uuid4().hex,
            project_id=project,
            source_id=source,
            database=database,
            name=name,
            created_at=datetime.now(UTC),
        )
        item = {
            **self._key(project, location),
            "body": made.model_dump_json(),
            "identity": made.id,
            "revision": made.revision,
        }
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    self._put(item),
                    self._put(
                        {
                            **self._key(project, "TABLE_ID#" + made.id),
                            "body": made.model_dump_json(),
                            "revision": made.revision,
                        }
                    ),
                ]
            )
        except ClientError as error:
            if not conflicted(error):
                raise
            previous = self._get(project, location)
            if previous and not previous.get("retired"):
                found = TableIdentity.model_validate_json(previous["body"])
                if (proposed_id is None or proposed_id == found.id) and (
                    found.project_id,
                    found.source_id,
                    found.database,
                    found.name,
                ) == (
                    project,
                    source,
                    database,
                    name,
                ):
                    return found
            raise IdentifierConflict("Table registration raced with another assignment") from error
        return made

    def member(
        self,
        project: str,
        source: str,
        kind: MemberKind,
        local_key: str,
        *,
        existing_id: str | None = None,
        seed: bool = False,
    ) -> MemberIdentity:
        location = "MEMBER#" + locator(source, kind, local_key)
        previous = self._get(project, location)
        if previous:
            found = MemberIdentity.model_validate_json(previous["body"])
            if (found.project_id, found.source_id, found.kind, found.local_key) != (
                project,
                source,
                kind,
                local_key,
            ):
                raise IdentifierConflict("Member registry location does not match its record")
            if not seed and existing_id is not None and existing_id != found.id:
                raise IdentifierConflict("The member already has another persistent ID")
            return found
        made = MemberIdentity(
            id=existing_id or f"{kind}_{uuid.uuid4().hex}",
            project_id=project,
            source_id=source,
            kind=kind,
            local_key=local_key,
        )
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    self._put({**self._key(project, location), "body": made.model_dump_json()}),
                    self._put(
                        {
                            **self._key(project, f"MEMBER_ID#{kind}#{locator(made.id)}"),
                            "body": made.model_dump_json(),
                        }
                    ),
                ]
            )
        except ClientError as error:
            if not conflicted(error):
                raise
            previous = self._get(project, location)
            if previous:
                found = MemberIdentity.model_validate_json(previous["body"])
                if (found.project_id, found.source_id, found.kind, found.local_key) == (
                    project,
                    source,
                    kind,
                    local_key,
                ) and (seed or existing_id is None or existing_id == found.id):
                    return found
            raise IdentifierConflict("Member registration raced with another assignment") from error
        return made

    def rename(self, identity: TableIdentity, database: str, name: str) -> TableIdentity:
        old_key = self._key(identity.project_id, "TABLE_LOCATION#" + identity.location)
        new_key = self._key(
            identity.project_id,
            "TABLE_LOCATION#" + locator(identity.source_id, database, name),
        )
        if old_key == new_key:
            found = self.table(identity.project_id, identity.source_id, database, name)
            if found != identity:
                raise IdentifierConflict("Table identity changed")
            return identity
        changed = identity.model_copy(
            update={
                "database": database,
                "name": name,
                "revision": identity.revision + 1,
            }
        )
        values = {":revision": identity.revision, ":identity": identity.id}
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {**old_key, "retired": True, "identity": identity.id},
                            "ConditionExpression": (
                                "#revision = :revision AND #identity = :identity"
                            ),
                            "ExpressionAttributeNames": {
                                "#revision": "revision",
                                "#identity": "identity",
                            },
                            "ExpressionAttributeValues": values,
                        }
                    },
                    self._put(
                        {
                            **new_key,
                            "body": changed.model_dump_json(),
                            "identity": changed.id,
                            "revision": changed.revision,
                        }
                    ),
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._key(identity.project_id, "TABLE_ID#" + identity.id),
                                "body": changed.model_dump_json(),
                                "revision": changed.revision,
                            },
                            "ConditionExpression": "#revision = :revision",
                            "ExpressionAttributeNames": {"#revision": "revision"},
                            "ExpressionAttributeValues": {":revision": identity.revision},
                        }
                    },
                ]
            )
        except ClientError as error:
            if conflicted(error):
                raise IdentifierConflict("Table identity or the destination changed") from error
            raise
        return changed

    def migration(self, project: str, id: str) -> MigrationRun | None:
        stored = self._get(project, "MIGRATION#" + id)
        if stored is None:
            return None
        found = MigrationRun.model_validate_json(stored["body"])
        if (found.project_id, found.id) != (project, id):
            raise IdentifierConflict("Migration registry scope does not match")
        return found

    def start_migration(self, run: MigrationRun) -> MigrationRun:
        try:
            self._table.put_item(
                Item={
                    **self._key(run.project_id, "MIGRATION#" + run.id),
                    "body": run.model_dump_json(),
                    "revision": run.revision,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as error:
            if not conflicted(error):
                raise
            previous = self.migration(run.project_id, run.id)
            if previous and (
                previous.manifest_key,
                previous.base_version,
                previous.source_revision,
            ) == (
                run.manifest_key,
                run.base_version,
                run.source_revision,
            ):
                return previous
            raise IdentifierConflict("Migration ID already has another basis") from error
        return run

    def claim_migration(self, project: str, id: str) -> str:
        token, now = uuid.uuid4().hex, datetime.now(UTC)
        try:
            self._table.update_item(
                Key=self._key(project, "MIGRATION#" + id),
                UpdateExpression="SET lease_token = :token, lease_at = :now",
                ConditionExpression=(
                    "attribute_exists(PK) AND "
                    "(attribute_not_exists(lease_token) OR lease_at < :stale)"
                ),
                ExpressionAttributeValues={
                    ":token": token,
                    ":now": now.isoformat(),
                    ":stale": (now - identifier_rules.MIGRATION_LEASE).isoformat(),
                },
            )
        except ClientError as error:
            if conflicted(error):
                raise IdentifierConflict("Another request is preparing this migration") from error
            raise
        return token

    def renew_migration(self, project: str, id: str, token: str) -> None:
        try:
            self._table.update_item(
                Key=self._key(project, "MIGRATION#" + id),
                UpdateExpression="SET lease_at = :now",
                ConditionExpression="lease_token = :token",
                ExpressionAttributeValues={":now": datetime.now(UTC).isoformat(), ":token": token},
            )
        except ClientError as error:
            if conflicted(error):
                raise IdentifierConflict("Migration lease changed") from error
            raise

    def save_migration(self, run: MigrationRun, token: str) -> MigrationRun:
        current = self.migration(run.project_id, run.id)
        if current is None or (
            current.manifest_key,
            current.base_version,
            current.source_revision,
        ) != (
            run.manifest_key,
            run.base_version,
            run.source_revision,
        ):
            raise IdentifierConflict("Migration basis is immutable")
        updated = run.model_copy(update={"revision": run.revision + 1})
        try:
            self._table.update_item(
                Key=self._key(run.project_id, "MIGRATION#" + run.id),
                UpdateExpression="SET #body = :body, #revision = :next",
                ConditionExpression="lease_token = :token AND #revision = :revision",
                ExpressionAttributeNames={"#body": "body", "#revision": "revision"},
                ExpressionAttributeValues={
                    ":body": updated.model_dump_json(),
                    ":next": updated.revision,
                    ":revision": run.revision,
                    ":token": token,
                },
            )
        except ClientError as error:
            if conflicted(error):
                raise IdentifierConflict("Migration changed") from error
            raise
        return updated

    def release_migration(self, project: str, id: str, token: str) -> None:
        try:
            self._table.update_item(
                Key=self._key(project, "MIGRATION#" + id),
                UpdateExpression="REMOVE lease_token, lease_at",
                ConditionExpression="lease_token = :token",
                ExpressionAttributeValues={":token": token},
            )
        except ClientError as error:
            if not conflicted(error):
                raise
