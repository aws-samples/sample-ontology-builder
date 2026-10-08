"""Glue Data Catalog / Athena in a customer account, reached by assuming the customer's role.

The caller runs as our DB access role; the customer role trusts that role, not the user.
An S3 table bucket is the same path: AWS lists it in Glue as the catalog
`s3tablescatalog/<bucket>` (its namespaces are the databases) and Athena queries it
there, so only the catalog differs. So is any other catalog the customer made in
Athena: a JDBC data source (PostgreSQL, MySQL … federated through Glue), a connector
(Databricks …) or another account's catalog. Those are read with Athena's own
metadata API, which lists every kind of catalog the same way.
"""

import logging
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from knoria_core.sources.catalog import Catalog, Column, Table

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "assume": ("worker",),
    "capture_catalog": ("api", "customer", "worker"),
    "capture_catalog_metadata": ("customer", "worker"),
    "list_catalog_databases": ("customer",),
    "list_databases": ("customer",),
    "require_bound": ("worker",),
}


log = logging.getLogger(__name__)

ROLE_ARN = re.compile(r"^arn:aws:iam::\d{12}:role/[\w+=,.@/-]{1,512}$")
REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
TABLE_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
TABLE_BUCKET_ARN = re.compile(r"^arn:aws:s3tables:[a-z0-9-]+:\d{12}:bucket/(?P<name>[^/]+)$")
ATHENA_CATALOG = re.compile(r"^[A-Za-z0-9_@/-]{1,256}$")
DEFAULT_CATALOG = "AwsDataCatalog"
# The customer trust only admits sessions named text2sql-*.
SESSION_PREFIX = "text2sql-knoria-"


class SourceUnreachable(Exception):
    """The source could not be reached; the message is safe to show the user."""


class AthenaGlueAccess(BaseModel):
    """What is needed to reach the customer's catalog."""

    account_mode: Literal["external", "current"] = "external"
    role_arn: str = Field(default="", validate_default=True)
    region: str
    # An S3 table bucket in the role's account; empty: the account's Glue Data Catalog.
    table_bucket: str = ""
    # A catalog the customer made in Athena (a JDBC data source, a connector);
    # empty: the account's Glue Data Catalog.
    catalog: str = ""

    @field_validator("role_arn")
    @classmethod
    def _role_arn(cls, value: str, info: ValidationInfo) -> str:
        value = value.strip()
        if not value and info.data.get("account_mode", "external") == "external":
            raise ValueError("다른 AWS 계정 연결에는 IAM 역할 ARN이 필요합니다.")
        if value and not ROLE_ARN.match(value):
            raise ValueError("IAM 역할 ARN 형식이 아닙니다 (arn:aws:iam::<계정>:role/<이름>).")
        return value

    @field_validator("region")
    @classmethod
    def _region(cls, value: str) -> str:
        value = value.strip()
        if not REGION.match(value):
            raise ValueError("AWS 리전 형식이 아닙니다 (예: ap-northeast-2).")
        return value

    @field_validator("table_bucket")
    @classmethod
    def _table_bucket(cls, value: str) -> str:
        value = value.strip()
        arn = TABLE_BUCKET_ARN.match(value)
        name = arn.group("name") if arn else value
        if name and not TABLE_BUCKET.match(name):
            raise ValueError("S3 테이블 버킷 이름 형식이 아닙니다 (소문자·숫자·하이픈 3~63자).")
        return name

    @field_validator("catalog")
    @classmethod
    def _catalog(cls, value: str) -> str:
        value = value.strip()
        if value == DEFAULT_CATALOG:
            return ""
        if value and not ATHENA_CATALOG.match(value):
            raise ValueError("Athena 카탈로그 이름 형식이 아닙니다 (영문·숫자·_·-·@).")
        return value

    @model_validator(mode="after")
    def _one_catalog(self) -> AthenaGlueAccess:
        if self.account_mode == "current" and self.role_arn:
            raise ValueError("현재 계정 연결에는 IAM 역할 ARN을 지정하지 않습니다.")
        if self.table_bucket and self.catalog:
            raise ValueError("S3 테이블 버킷과 Athena 카탈로그는 함께 지정할 수 없습니다.")
        return self

    @property
    def glue_catalog_id(self) -> str | None:
        """The Glue catalog to read; None: the account's own."""
        if not self.table_bucket:
            return None
        if self.account_mode == "current":
            raise ValueError("현재 계정의 S3 Tables 카탈로그에는 실행 계정 ID가 필요합니다.")
        account = self.role_arn.split(":")[4]
        return f"{account}:s3tablescatalog/{self.table_bucket}"

    @property
    def athena_catalog(self) -> str:
        if self.table_bucket:
            return f"s3tablescatalog/{self.table_bucket}"
        return self.catalog or DEFAULT_CATALOG


class AthenaGlueConfig(AthenaGlueAccess):
    # How the person chose to connect; a JDBC database and a connector are both a catalog
    # made in Athena, and only this tells them apart on the screen.
    connection: Literal["glue", "s3tables", "jdbc", "connector"] | None = None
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


def external_id(project_id: str) -> str:
    """The External ID every session of a project carries. Knoria makes it, never the
    person connecting: a customer role whose trust requires it admits that project alone."""
    return f"knoria-{project_id}"


def assume(access: AthenaGlueAccess, project_id: str, policy: str | None = None) -> boto3.Session:
    """A session in the customer account for one project. Raises SourceUnreachable with a
    user-facing reason. `policy`: an inline session policy (scope_policy.session_policy)
    the session is held to besides the role's."""
    request: dict[str, Any] = {
        "RoleArn": access.role_arn,
        "RoleSessionName": (SESSION_PREFIX + project_id)[:64],
        "DurationSeconds": 3600,
        "ExternalId": external_id(project_id),
        **({"Policy": policy} if policy else {}),
    }
    try:
        assumed = boto3.client("sts", region_name=access.region).assume_role(**request)
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(f"고객 역할에 접속하지 못했습니다. {_describe(error)}") from error
    credentials = assumed["Credentials"]
    if policy:
        # How much of what AWS takes the scope's policy used (percent of the packed limit).
        log.info("scope.session packed_percent=%s", assumed.get("PackedPolicySize"))
    return boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=access.region,
    )


def require_bound(
    access: AthenaGlueAccess, project_id: str, trusted: Mapping[str, str] | None = None
) -> None:
    """Refuse a role every project could reach: one whose trust does not check the
    External ID, so that another person's project naming it would read this data too.

    Asked of AWS itself: a session with an External ID no project has is refused only by
    a trust that checks it. `trusted`: role -> the one project the deployment admits it
    for without the check (connected before it existed); named by any other project, it
    is asked like any role.
    """
    if (trusted or {}).get(access.role_arn) == project_id:
        return
    try:
        boto3.client("sts", region_name=access.region).assume_role(
            RoleArn=access.role_arn,
            RoleSessionName=f"{SESSION_PREFIX}check",
            DurationSeconds=900,
            ExternalId=f"knoria-check-{uuid.uuid4().hex}",
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "AccessDenied":
            return
        raise SourceUnreachable(f"고객 역할을 확인하지 못했습니다. {_describe(error)}") from error
    except BotoCoreError as error:
        raise SourceUnreachable(f"고객 역할을 확인하지 못했습니다. {_describe(error)}") from error
    raise SourceUnreachable(
        "이 역할의 신뢰 정책이 External ID를 확인하지 않아, 다른 프로젝트도 이 역할로 접속할 수 "
        f'있습니다. 신뢰 정책의 Condition에 "sts:ExternalId": "{external_id(project_id)}"를 '
        "넣은 뒤 다시 연결하세요."
    )


def _in_catalog(catalog_id: str | None) -> dict[str, str]:
    return {"CatalogId": catalog_id} if catalog_id else {}


def list_databases(session: boto3.Session, catalog_id: str | None = None) -> list[str]:
    try:
        pages = (
            session.client("glue")
            .get_paginator("get_databases")
            .paginate(**_in_catalog(catalog_id))
        )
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


# The storage descriptor's input format or SerDe, as a word (lower case).
_FORMATS = (
    ("parquet", "parquet"),
    ("orc", "orc"),
    ("avro", "avro"),
    ("json", "json"),
    ("opencsv", "csv"),
    ("lazysimpleserde", "text"),
    ("textinputformat", "text"),
)


def storage_format(storage: dict[str, Any]) -> str:
    """How a table's files are written, read from its storage descriptor."""
    said = " ".join(
        [
            str(storage.get("InputFormat", "")),
            str(storage.get("SerdeInfo", {}).get("SerializationLibrary", "")),
        ]
    ).lower()
    return next((word for mark, word in _FORMATS if mark in said), "")


def _table(database: str, raw: dict[str, Any]) -> Table:
    storage = raw.get("StorageDescriptor", {})
    return Table(
        database=database,
        name=raw["Name"],
        description=raw.get("Description") or raw.get("Parameters", {}).get("comment", ""),
        table_type=raw.get("TableType", ""),
        location=storage.get("Location", ""),
        storage_format=storage_format(storage),
        columns=_columns(storage.get("Columns", [])),
        partition_keys=_columns(raw.get("PartitionKeys", [])),
    )


def capture_catalog(
    session: boto3.Session, databases: list[str], catalog_id: str | None = None
) -> Catalog:
    """Every table and column of the selected databases, as the Glue catalog declares them."""
    glue = session.client("glue")
    tables: list[Table] = []
    try:
        for database in databases:
            pages = glue.get_paginator("get_tables").paginate(
                DatabaseName=database, **_in_catalog(catalog_id)
            )
            for page in pages:
                tables += [_table(database, raw) for raw in page["TableList"]]
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(f"테이블 목록을 읽지 못했습니다. {_describe(error)}") from error
    tables.sort(key=lambda t: (t.database, t.name))
    return Catalog(captured_at=datetime.now(UTC), databases=sorted(databases), tables=tables)


def list_catalog_databases(session: boto3.Session, catalog: str) -> list[str]:
    """The databases (schemas) of a catalog made in Athena, as Athena lists them."""
    try:
        pages = (
            session.client("athena").get_paginator("list_databases").paginate(CatalogName=catalog)
        )
        return sorted(db["Name"] for page in pages for db in page["DatabaseList"])
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(
            f"Athena 카탈로그 {catalog}의 데이터베이스 목록을 읽지 못했습니다. {_describe(error)}"
        ) from error


def _metadata_table(database: str, raw: dict[str, Any]) -> Table:
    parameters = raw.get("Parameters", {})
    return Table(
        database=database,
        name=raw["Name"],
        description=parameters.get("comment", ""),
        table_type=raw.get("TableType", ""),
        location=parameters.get("location", ""),
        columns=_columns(raw.get("Columns", [])),
        partition_keys=_columns(raw.get("PartitionKeys", [])),
    )


def capture_catalog_metadata(session: boto3.Session, catalog: str, databases: list[str]) -> Catalog:
    """Every table and column of the selected databases of a catalog made in Athena."""
    athena = session.client("athena")
    tables: list[Table] = []
    try:
        for database in databases:
            pages = athena.get_paginator("list_table_metadata").paginate(
                CatalogName=catalog, DatabaseName=database
            )
            for page in pages:
                tables += [_metadata_table(database, raw) for raw in page["TableMetadataList"]]
    except (ClientError, BotoCoreError) as error:
        raise SourceUnreachable(f"테이블 목록을 읽지 못했습니다. {_describe(error)}") from error
    tables.sort(key=lambda t: (t.database, t.name))
    return Catalog(captured_at=datetime.now(UTC), databases=sorted(databases), tables=tables)
