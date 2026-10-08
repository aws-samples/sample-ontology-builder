"""Where a source's queries run.

Customer databases run in the customer account through their role and workgroup.
Uploaded CSV tables and copied warehouses live in our own account, queried with our role
and their workgroup (a scoped member's, as a reader of that kind alone).
Everything downstream (capture, profiling, SQL) gets a session and a target and
does not care which.
"""

from application.projects.csv_warehouse import project_output
from application.projects.source_store import CsvConfig, Source, WarehouseCopyConfig
from application.settings import Settings
from core.analysis.athena import AthenaTarget

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,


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
