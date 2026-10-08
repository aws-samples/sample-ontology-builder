"""Where a source's queries run.

Customer databases run in the customer account through their role and workgroup.
Uploaded CSV tables and copied warehouses live in our own account, queried with our role
and their workgroup (a scoped member's, as a reader of that kind alone).
Everything downstream (capture, profiling, SQL) gets a session and a target and
does not care which.
"""

import boto3

from application.projects import current_account
from application.projects.csv_warehouse import project_output
from application.projects.source_store import CsvConfig, Source, WarehouseCopyConfig
from application.settings import Settings, get_settings
from core.analysis.athena import AthenaTarget
from core.sources import athena_glue

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_as_csv_reader": ("worker",),
    "_as_copy_reader": ("worker",),
    "_as_current_reader": ("worker",),
}


def session_for(source: Source, policy: str | None = None) -> boto3.Session:
    """The session a source is read with; `policy`: held to a person's scope. A scoped
    member's CSV questions are read as the CSV reader role (ours), held to the policy."""
    if isinstance(source.config, CsvConfig):
        if policy is None:
            return boto3.Session()
        return _as_csv_reader(source.project_id, policy)
    if isinstance(source.config, WarehouseCopyConfig):
        # Our own account: our role, no customer role; a scoped member as the copy reader.
        if policy is None:
            return boto3.Session()
        return _as_copy_reader(source.project_id, policy)
    if source.config.account_mode == "current":
        if policy is None:
            return boto3.Session(region_name=source.config.region)
        return _as_current_reader(source, policy)
    return athena_glue.assume(source.config, source.project_id, policy)


def _as_csv_reader(project_id: str, policy: str) -> boto3.Session:
    role = get_settings().csv_scoped_reader_role_arn
    assumed = boto3.client("sts").assume_role(
        RoleArn=role,
        RoleSessionName=(athena_glue.SESSION_PREFIX + project_id)[:64],
        DurationSeconds=900,
        Policy=policy,
    )
    return _held(assumed["Credentials"])


def _as_current_reader(source: Source, policy: str) -> boto3.Session:
    from core.sources.athena_glue import AthenaGlueConfig, SourceUnreachable

    assert isinstance(source.config, AthenaGlueConfig)
    role = current_account.reader_role(source.config, source.project_id, get_settings())
    if not role:
        raise SourceUnreachable("현재 계정의 제한된 조회 권한이 설정되지 않았습니다.")
    assumed = boto3.client("sts", region_name=source.config.region).assume_role(
        RoleArn=role,
        RoleSessionName=(athena_glue.SESSION_PREFIX + source.project_id)[:64],
        DurationSeconds=900,
        Policy=policy,
    )
    credentials = assumed["Credentials"]
    return boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        region_name=source.config.region,
    )


def _as_copy_reader(project_id: str, policy: str) -> boto3.Session:
    # Its own function, not the CSV reader's: what each role reaches is decided apart
    # (docs/narrow-roles.json), and one reader's call is not the other's.
    role = get_settings().copy_scoped_reader_role_arn
    assumed = boto3.client("sts").assume_role(
        RoleArn=role,
        RoleSessionName=(athena_glue.SESSION_PREFIX + project_id)[:64],
        DurationSeconds=900,
        Policy=policy,
    )
    return _held(assumed["Credentials"])


def _held(credentials: dict[str, str]) -> boto3.Session:
    return boto3.Session(
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
    )


def target_for(source: Source, settings: Settings) -> AthenaTarget:
    if isinstance(source.config, CsvConfig):
        return AthenaTarget(
            workgroup=settings.csv_workgroup,
            output_location=project_output(settings.csv_query_output, source.project_id),
        )
    if isinstance(source.config, WarehouseCopyConfig):
        return AthenaTarget(
            workgroup=settings.copy_workgroup,
            output_location=project_output(copy_output(settings), source.project_id),
        )
    return AthenaTarget(
        workgroup=source.config.workgroup,
        output_location=source.config.output_location,
        catalog=source.config.athena_catalog,
    )


def copy_output(settings: Settings) -> str:
    """The copy workgroup's query results, in the copies bucket."""
    return f"s3://{settings.copies_bucket}/athena-results/" if settings.copies_bucket else ""


def databases_of(source: Source) -> list[str]:
    if isinstance(source.config, CsvConfig | WarehouseCopyConfig):
        return [source.config.glue_database]
    return source.config.databases
