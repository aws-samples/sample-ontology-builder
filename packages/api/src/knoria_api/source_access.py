"""Where a source's queries run.

Customer databases run in the customer account through their role and workgroup.
Uploaded CSV tables live in our own account, queried with our role and workgroup.
Everything downstream (capture, profiling, SQL) gets a session and a target and
does not care which.
"""

import boto3

from knoria_api.csv_warehouse import project_output
from knoria_api.settings import Settings, get_settings
from knoria_api.source_store import CsvConfig, Source
from knoria_core.analysis.athena import AthenaTarget
from knoria_core.sources import athena_glue

# Who runs each AWS call made here (packages/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "_as_csv_reader": ("worker",),
}


def session_for(source: Source, policy: str | None = None) -> boto3.Session:
    """The session a source is read with; `policy`: held to a person's scope. A scoped
    member's CSV questions are read as the CSV reader role (ours), held to the policy."""
    if isinstance(source.config, CsvConfig):
        if policy is None:
            return boto3.Session()
        return _as_csv_reader(source.project_id, policy)
    return athena_glue.assume(source.config, source.project_id, policy)


def _as_csv_reader(project_id: str, policy: str) -> boto3.Session:
    role = get_settings().csv_scoped_reader_role_arn
    assumed = boto3.client("sts").assume_role(
        RoleArn=role,
        RoleSessionName=(athena_glue.SESSION_PREFIX + project_id)[:64],
        DurationSeconds=900,
        Policy=policy,
    )
    credentials = assumed["Credentials"]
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
    return AthenaTarget(
        workgroup=source.config.workgroup,
        output_location=source.config.output_location,
        catalog=source.config.athena_catalog,
    )


def databases_of(source: Source) -> list[str]:
    if isinstance(source.config, CsvConfig):
        return [source.config.glue_database]
    return source.config.databases
