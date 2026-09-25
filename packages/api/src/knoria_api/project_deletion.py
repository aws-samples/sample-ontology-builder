"""Deleting a project, and everything it made.

The owner deletes; the project leaves every member's list at once (its memberships go
first), then what it made is erased in the worker, most derived first so a run that
stops can simply run again: the graphs, the Glue databases of its CSV sources, its files
(artifacts, documents, uploaded and imported CSV), and last its records, the project's
own record at the very end.

What belongs to a customer is never touched: an Athena/Glue source is only read, and
its query results live in the customer's own location.
"""

import contextlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import boto3
from boto3.dynamodb.conditions import Key

from knoria_api.analysis_store import AnalysisRepository
from knoria_api.csv_import import glue_database_for
from knoria_api.document_store import DocumentRepository
from knoria_api.repository import ProjectRepository
from knoria_api.source_store import SourceRepository


class Prefixes(Protocol):
    def delete_prefix(self, prefix: str) -> None: ...


class Records(Protocol):
    def erase(self, project_id: str) -> None:
        """Every record of the project, its own last."""


def busy_with(
    project_id: str,
    sources: SourceRepository,
    analyses: AnalysisRepository,
    documents: DocumentRepository,
) -> str:
    """What is still running in the project, in words; empty when nothing is."""
    for source in sources.list(project_id):
        if any(run.status == "running" for run in analyses.list(project_id, source.id)):
            return f"'{source.name}' 분석이 진행 중입니다."
    for document in documents.list(project_id):
        if document.status in ("uploaded", "processing"):
            return f"문서 '{document.name}'을(를) 분석하는 중입니다."
    return ""


@dataclass
class ProjectEraser:
    sources: SourceRepository
    documents: DocumentRepository
    records: Records
    # Each store and the prefix of the project in it.
    files: list[tuple[Prefixes, Callable[[str], str]]]
    # Drops a Glue database with its tables; none where CSV is not imported (locally).
    drop_database: Callable[[str], None] | None = None
    # Drops the project's named graphs, given its documents; none without a graph.
    drop_graphs: Callable[[str, list[str]], None] | None = None
    log: list[str] = field(default_factory=list)

    def erase(self, project_id: str) -> list[str]:
        documents = [d.id for d in self.documents.list(project_id)]
        csv = [s.id for s in self.sources.list(project_id) if s.kind == "csv_upload"]
        if self.drop_graphs:
            self.drop_graphs(project_id, documents)
            self.log.append(f"graphs: ontology, mapping, {len(documents)} documents")
        if self.drop_database:
            for source_id in csv:
                self.drop_database(glue_database_for(source_id))
                self.log.append(f"glue: {glue_database_for(source_id)}")
        for store, prefix in self.files:
            store.delete_prefix(prefix(project_id))
            self.log.append(f"files: {prefix(project_id)}")
        self.records.erase(project_id)
        self.log.append("records")
        return self.log


class DynamoRecords:
    """Every item under PROJECT#{id}; the project's own (META) last, so that until then
    a stopped run is known to be unfinished."""

    def __init__(self, table_name: str) -> None:
        self._table = boto3.resource("dynamodb").Table(table_name)

    def erase(self, project_id: str) -> None:
        pk = f"PROJECT#{project_id}"
        query: dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(pk),
            "ProjectionExpression": "PK, SK",
        }
        keys = []
        while True:
            page = self._table.query(**query)
            keys += [{"PK": i["PK"], "SK": i["SK"]} for i in page["Items"]]
            if "LastEvaluatedKey" not in page:
                break
            query["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        with self._table.batch_writer() as batch:
            for key in keys:
                if key["SK"] != "META":
                    batch.delete_item(Key=key)
        self._table.delete_item(Key={"PK": pk, "SK": "META"})


class S3Prefixes:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        self._s3 = boto3.client("s3")

    def delete_prefix(self, prefix: str) -> None:
        pages = self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=prefix
        )
        for page in pages:
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                self._s3.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})


def glue_dropper() -> Callable[[str], None]:
    glue = boto3.client("glue")

    def drop(database: str) -> None:
        with contextlib.suppress(glue.exceptions.EntityNotFoundException):
            for page in glue.get_paginator("get_tables").paginate(DatabaseName=database):
                for table in page["TableList"]:
                    glue.delete_table(DatabaseName=database, Name=table["Name"])
            glue.delete_database(Name=database)

    return drop


def graph_dropper(function_name: str) -> Callable[[str, list[str]], None]:
    """The graph lives in its VPC: the graph loader drops the project's named graphs."""
    client = boto3.client("lambda")

    def drop(project_id: str, documents: list[str]) -> None:
        response = client.invoke(
            FunctionName=function_name,
            Payload=json.dumps({"project_id": project_id, "drop": documents}),
        )
        if response.get("FunctionError"):
            raise RuntimeError(response["Payload"].read().decode()[:500])

    return drop


class EraseStarter(Protocol):
    def start(self, project_id: str) -> None: ...


class LambdaEraseStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, project_id: str) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps({"action": "delete_project", "project_id": project_id}),
        )


class InlineEraseStarter:
    """Erases before returning. Local development and tests."""

    def __init__(self, eraser: ProjectEraser) -> None:
        self._eraser = eraser

    def start(self, project_id: str) -> None:
        self._eraser.erase(project_id)


class InMemoryRecords:
    """In memory, the project itself is the record that lists it."""

    def __init__(self, projects: ProjectRepository) -> None:
        self._projects = projects

    def erase(self, project_id: str) -> None:
        self._projects.forget(project_id)
