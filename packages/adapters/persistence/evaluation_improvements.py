"""Improvement writes also require a live project; late jobs cannot recreate a deletion."""

import json
from typing import Any

from botocore.exceptions import ClientError

from adapters.persistence.expansion_store import DynamoExpansionReader, moved
from adapters.persistence.source_epoch import conflicted
from application.knowledge.expansion_store import ExpansionConflict, validate_transaction

RUNS_AS = {"DynamoImprovementRepository": ("api",)}


class DynamoImprovementRepository(DynamoExpansionReader):
    def transact(
        self,
        project: str,
        expected: dict[str, int | None],
        puts: dict[str, dict[str, Any]],
        deletes: set[str] | None = None,
        *,
        knowledge_version: int | None = None,
    ) -> None:
        validate_transaction(expected, puts, deletes)
        operations = [
            {
                "ConditionCheck": {
                    "TableName": self._table.name,
                    "Key": {"PK": f"PROJECT#{project}", "SK": "META"},
                    "ConditionExpression": (
                        "attribute_exists(PK) AND attribute_not_exists(deleting_at)"
                    ),
                }
            }
        ]
        if knowledge_version is not None:
            operations.append(
                {
                    "ConditionCheck": {
                        "TableName": self._table.name,
                        "Key": {"PK": f"PROJECT#{project}", "SK": "KNOWLEDGE#active"},
                        "ConditionExpression": "#version = :version",
                        "ExpressionAttributeNames": {"#version": "version"},
                        "ExpressionAttributeValues": {":version": knowledge_version},
                    }
                }
            )
        for key, revision in expected.items():
            condition = (
                {"ConditionExpression": "attribute_not_exists(PK)"}
                if revision is None
                else {
                    "ConditionExpression": "#r = :r",
                    "ExpressionAttributeNames": {"#r": "revision"},
                    "ExpressionAttributeValues": {":r": revision},
                }
            )
            if key in puts:
                operations.append(
                    {
                        "Put": {
                            "TableName": self._table.name,
                            "Item": {
                                **self._key(project, key),
                                "revision": (revision or 0) + 1,
                                "body": json.dumps(puts[key], ensure_ascii=False),
                            },
                            **condition,
                        }
                    }
                )
            else:
                operations.append(
                    {
                        ("Delete" if key in (deletes or ()) else "ConditionCheck"): {
                            "TableName": self._table.name,
                            "Key": self._key(project, key),
                            **condition,
                        }
                    }
                )
        try:
            self._table.meta.client.transact_write_items(TransactItems=operations)
        except ClientError as error:
            if conflicted(error):
                raise ExpansionConflict("프로젝트나 개선 기록이 변경되었습니다.") from error
            raise
        moved(self._table, project)
