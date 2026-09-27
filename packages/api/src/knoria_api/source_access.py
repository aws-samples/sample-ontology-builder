"""Where a source's queries run.

Customer databases run in the customer account through their role and workgroup.
Uploaded CSV tables live in our own account, queried with our role and workgroup.
Everything downstream (capture, profiling, SQL) gets a session and a target and
does not care which.
"""

import boto3

from knoria_api.csv_warehouse import project_output
from knoria_api.settings import Settings
from knoria_api.source_store import CsvConfig, Source
from knoria_core.analysis.athena import AthenaTarget
from knoria_core.sources import athena_glue


def session_for(source: Source) -> boto3.Session:
    if isinstance(source.config, CsvConfig):
        return boto3.Session()
    return athena_glue.assume(source.config, source.project_id)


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
