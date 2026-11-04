"""A source's catalog reached through its account's role (STS, Glue, Athena): the
AthenaGlueConnector of application.projects.source_catalog."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from adapters.persistence.connection_settings import connection_settings
from adapters.persistence.current_account import deployed_databases
from adapters.warehouse import athena_glue as glue_access
from adapters.warehouse.source_access import own_region
from application.projects import current_account
from application.settings import Settings, get_settings
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable
from core.sources.catalog import Catalog

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "_current_catalog": ("worker",),
}


def _current_catalog(access: AthenaGlueAccess, databases: list[str]) -> Catalog:
    session = boto3.Session(region_name=access.region)
    if access.catalog:
        return glue_access.capture_catalog_metadata(session, access.catalog, databases)
    catalog_id = None
    if access.table_bucket:
        try:
            account = session.client("sts").get_caller_identity()["Account"]
        except (ClientError, BotoCoreError) as error:
            raise SourceUnreachable("현재 AWS 계정을 확인하지 못했습니다.") from error
        catalog_id = f"{account}:s3tablescatalog/{access.table_bucket}"
    return glue_access.capture_catalog(session, databases, catalog_id)


@dataclass
class BotoAthenaGlueConnector:
    """Reaches the customer's catalog through their role, which must admit the project
    alone (glue_access.require_bound) unless the deployment trusts it as it is."""

    trusted_roles: Mapping[str, str] = field(default_factory=dict)
    current_databases: Callable[[str], list[str]] = deployed_databases
    settings: Settings = field(default_factory=get_settings)

    def current_grant(self, access: AthenaGlueAccess, project_id: str) -> AthenaGlueConfig:
        return current_account.grant(
            access,
            project_id,
            self.current_databases(project_id),
            connection_settings(self.settings),
            region=own_region(),
        )

    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]:
        if access.account_mode == "current":
            granted = self.current_grant(access, project_id)
            # Probe granted databases only; never enumerate the shared account.
            _current_catalog(access, granted.databases)
            return granted.databases
        session = glue_access.assume(access, project_id)
        glue_access.require_bound(access, project_id, self.trusted_roles)
        if access.catalog:
            return glue_access.list_catalog_databases(session, access.catalog)
        return glue_access.list_databases(session, access.glue_catalog_id)

    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog:
        if config.account_mode == "current":
            self.current_grant(config, project_id)
            return _current_catalog(config, config.databases)
        session = glue_access.assume(config, project_id)
        glue_access.require_bound(config, project_id, self.trusted_roles)
        if config.catalog:
            return glue_access.capture_catalog_metadata(session, config.catalog, config.databases)
        return glue_access.capture_catalog(session, config.databases, config.glue_catalog_id)
