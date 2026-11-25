"""The named graphs a project has in Neptune, listed beside its records: written before
the graph is (graph_loader), so a graph is never in Neptune unlisted.

Neptune keeps no catalog of graph names: listing them by a prefix reads every quad of
every project (no index on a graph's IRI), longer than a query may run on a large
install. A project's graphs are found here instead, under its own partition
(PK PROJECT#{p}, SK NAMED_GRAPH#{name}), and erased with its other records.
"""

from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from application.projects.project_deletion import checked

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): the graph
# loader, under a role of its own (GraphLoader, app-stack.ts: GetItem, Query, PutItem on
# the table), none of the roles that test follows.
RUNS_AS = {"DynamoNamedGraphs": ("none",)}

PREFIX = "NAMED_GRAPH#"


class DynamoNamedGraphs:
    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def add(self, project_id: str, names: list[str]) -> None:
        """Listed before they are written: a write that fails leaves a name with no graph
        (dropping it is a no-op), never a graph with no name."""
        pk = f"PROJECT#{checked(project_id)}"
        for name in dict.fromkeys(names):
            self._table.put_item(Item={"PK": pk, "SK": PREFIX + name})

    def names(self, project_id: str, under: str = "") -> list[str]:
        """The names listed for the project, those starting `under` if given."""
        query: dict[str, Any] = {
            "ConsistentRead": True,
            "KeyConditionExpression": Key("PK").eq(f"PROJECT#{checked(project_id)}")
            & Key("SK").begins_with(PREFIX + under),
            "ProjectionExpression": "SK",
        }
        found: list[str] = []
        while True:
            page = self._table.query(**query)
            found += [item["SK"][len(PREFIX) :] for item in page["Items"]]
            if "LastEvaluatedKey" not in page:
                return found
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
