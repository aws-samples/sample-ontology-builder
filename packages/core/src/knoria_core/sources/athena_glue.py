"""Glue Data Catalog / Athena in a customer account, reached by assuming the customer's role.

The caller runs as our DB access role; the customer role trusts that role, not the user.
"""

import re
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field, field_validator

from knoria_core.sources.catalog import Catalog, Column, Table

ROLE_ARN = re.compile(r"^arn:aws:iam::\d{12}:role/[\w+=,.@/-]{1,512}$")
REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
# The customer trust only admits sessions named text2sql-*.
SESSION_PREFIX = "text2sql-knoria-"


class SourceUnreachable(Exception):
    """The source could not be reached; the message is safe to show the user."""


class AthenaGlueAccess(BaseModel):
    """What is needed to reach the customer's catalog."""

    role_arn: str
    region: str
    external_id: str = ""

    @field_validator("role_arn")
    @classmethod
    def _role_arn(cls, value: str) -> str:
        value = value.strip()
        if not ROLE_ARN.match(value):
            raise ValueError("IAM 역할 ARN 형식이 아닙니다 (arn:aws:iam::<계정>:role/<이름>).")
        return value

    @field_validator("region")
    @classmethod
    def _region(cls, value: str) -> str:
        value = value.strip()
        if not REGION.match(value):
            raise ValueError("AWS 리전 형식이 아닙니다 (예: ap-northeast-2).")
        return value


class AthenaGlueConfig(AthenaGlueAccess):
    databases: list[str] = Field(min_length=1)
    workgroup: str = "primary"
    output_location: str

    @field_validator("output_location")
    @classmethod
    def _output_location(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("s3://") or len(value) <= len("s3://"):
            raise ValueError("Athena 결과 위치는 s3:// 로 시작해야 합니다.")
        return value if value.endswith("/") else f"{value}/"


def _describe(error: ClientError | BotoCoreError) -> str:
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code", "")
        message = error.response.get("Error", {}).get("Message", "")
        return f"{code}: {message}" if code else message
    return str(error)


def assume(access: AthenaGlueAccess, session_name: str) -> boto3.Session:
    """A session in the customer account. Raises SourceUnreachable with a user-facing reason."""
    request: dict[str, Any] = {
        "RoleArn": access.role_arn,
        "RoleSessionName": (SESSION_PREFIX + session_name)[:64],
        "DurationSeconds": 3600,
    }
    if access.external_id:
        request["ExternalId"] = access.external_id
    try:
        credentials = boto3.client("sts", region_name=access.region).assume_role(**request)[
            "Credentials"
        ]
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(f"고객 역할에 접속하지 못했습니다. {_describe(error)}") from error
    return boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=access.region,
    )


def list_databases(session: boto3.Session) -> list[str]:
    try:
        pages = session.client("glue").get_paginator("get_databases").paginate()
        return sorted(db["Name"] for page in pages for db in page["DatabaseList"])
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(
            f"Glue 데이터베이스 목록을 읽지 못했습니다. {_describe(error)}"
        ) from error


def _columns(raw: list[dict[str, Any]]) -> list[Column]:
    return [
        Column(name=c["Name"], type=c.get("Type", ""), description=c.get("Comment", ""))
        for c in raw
    ]


def _table(database: str, raw: dict[str, Any]) -> Table:
    storage = raw.get("StorageDescriptor", {})
    return Table(
        database=database,
        name=raw["Name"],
        description=raw.get("Description") or raw.get("Parameters", {}).get("comment", ""),
        table_type=raw.get("TableType", ""),
        location=storage.get("Location", ""),
        columns=_columns(storage.get("Columns", [])),
        partition_keys=_columns(raw.get("PartitionKeys", [])),
    )


def capture_catalog(session: boto3.Session, databases: list[str]) -> Catalog:
    """Every table and column of the selected databases, as the Glue catalog declares them."""
    glue = session.client("glue")
    tables: list[Table] = []
    try:
        for database in databases:
            for page in glue.get_paginator("get_tables").paginate(DatabaseName=database):
                tables += [_table(database, raw) for raw in page["TableList"]]
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(f"테이블 목록을 읽지 못했습니다. {_describe(error)}") from error
    tables.sort(key=lambda t: (t.database, t.name))
    return Catalog(captured_at=datetime.now(UTC), databases=sorted(databases), tables=tables)
