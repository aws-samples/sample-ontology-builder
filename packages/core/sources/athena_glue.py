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
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,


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


def external_id(project_id: str) -> str:
    """The External ID every session of a project carries. Knoria makes it, never the
    person connecting: a customer role whose trust requires it admits that project alone."""
    return f"knoria-{project_id}"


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
