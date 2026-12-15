"""A source's session: its account's role assumed (STS), held to a session policy
(application.projects.source_access)."""

import boto3

from adapters.warehouse import athena_glue as glue_access
from application.projects import current_account
from application.projects.source_store import CsvConfig, Source, WarehouseCopyConfig
from application.settings import get_settings
from core.sources import athena_glue

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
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
    return glue_access.assume(source.config, source.project_id, policy)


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
    # (docs/operations/iam/narrow-roles.json), and one reader's call is not the other's.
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


def own_region() -> str:
    """The deployment's own region, as its session says (Seoul when it says none)."""
    return boto3.Session().region_name or "ap-northeast-2"
