"""A customer's warehouse reached through their role (STS) and its catalog read from Glue
or Athena (core.sources.athena_glue's access, configuration and table rules)."""

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from core.sources.athena_glue import (
    SESSION_PREFIX,
    AthenaGlueAccess,
    SourceUnreachable,
    external_id,
    log,
    storage_format,
)
from core.sources.catalog import Catalog, Column, Table

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "assume": ("worker",),
    "capture_catalog": ("api", "customer", "worker"),
    "capture_catalog_metadata": ("customer", "worker"),
    "list_catalog_databases": ("customer",),
    "list_databases": ("customer",),
    "require_bound": ("worker",),
}


def _describe(error: ClientError | BotoCoreError) -> str:
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code", "")
        message = error.response.get("Error", {}).get("Message", "")
        return f"{code}: {message}" if code else message
    return str(error)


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
    """A table of a catalog made in Athena (a JDBC data source, a federated connector), as
    its metadata API says it, with no partition keys: no Glue partition of it is there to
    read (the profile, the size and the probe ask Glue for them, and the table is not in
    Glue). An Athena connector reports two virtual keys on every table
    (partition_schema_name, partition_name: how it splits a read, no column of the data);
    they are left out, not kept as columns: no question or reference reads them, and a
    connector's real partition key is no Glue partition either."""
    parameters = raw.get("Parameters", {})
    return Table(
        database=database,
        name=raw["Name"],
        description=parameters.get("comment", ""),
        table_type=raw.get("TableType", ""),
        location=parameters.get("location", ""),
        columns=_columns(raw.get("Columns", [])),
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
