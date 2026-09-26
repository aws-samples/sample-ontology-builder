"""Run one Athena query in the customer's workgroup and account."""

import time
from dataclasses import dataclass

import boto3
from botocore.exceptions import BotoCoreError, ClientError


class QueryFailed(Exception):
    pass


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list[str | None]]
    scanned_bytes: int


@dataclass(frozen=True)
class AthenaTarget:
    workgroup: str
    output_location: str
    catalog: str = "AwsDataCatalog"


def run_query(
    session: boto3.Session,
    target: AthenaTarget,
    sql: str,
    *,
    max_rows: int = 5000,
    timeout_s: float = 240,
    poll_s: float = 1.0,
    max_scanned_bytes: int | None = None,
) -> QueryResult:
    """`max_scanned_bytes`: a query that scans more is stopped while it runs (the
    customer's workgroup may set no cutoff of its own)."""
    athena = session.client("athena")
    try:
        execution_id = athena.start_query_execution(
            QueryString=sql,
            QueryExecutionContext={"Catalog": target.catalog},
            WorkGroup=target.workgroup,
            ResultConfiguration={"OutputLocation": target.output_location},
        )["QueryExecutionId"]
    except (ClientError, BotoCoreError) as error:
        raise QueryFailed(f"query did not start: {error}") from error

    deadline = time.monotonic() + timeout_s
    while True:
        execution = athena.get_query_execution(QueryExecutionId=execution_id)["QueryExecution"]
        state = execution["Status"]["State"]
        if state in {"SUCCEEDED", "FAILED", "CANCELLED"}:
            break
        if time.monotonic() > deadline:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(f"query timed out after {timeout_s:.0f}s")
        so_far = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
        if max_scanned_bytes is not None and so_far > max_scanned_bytes:
            athena.stop_query_execution(QueryExecutionId=execution_id)
            raise QueryFailed(
                f"쿼리가 스캔 상한({max_scanned_bytes / 1024**3:.0f}GB)을 넘어 멈췄습니다. "
                "기간이나 조건을 좁혀 주세요."
            )
        time.sleep(poll_s)

    scanned = int(execution.get("Statistics", {}).get("DataScannedInBytes", 0))
    if state != "SUCCEEDED":
        reason = execution["Status"].get("StateChangeReason", state)
        raise QueryFailed(reason)

    columns: list[str] = []
    rows: list[list[str | None]] = []
    pages = athena.get_paginator("get_query_results").paginate(QueryExecutionId=execution_id)
    for number, page in enumerate(pages):
        if number == 0:
            columns = [c["Name"] for c in page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]]
        # For SELECT results the first row of the first page repeats the column names.
        for row in page["ResultSet"]["Rows"][1 if number == 0 else 0 :]:
            rows.append([cell.get("VarCharValue") for cell in row["Data"]])
            if len(rows) >= max_rows:
                return QueryResult(columns, rows, scanned)
    return QueryResult(columns, rows, scanned)
