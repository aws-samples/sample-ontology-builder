"""Current-account catalogs granted by operators or ownership of imported warehouses.

The shared worker's AWS permissions are not a user's permissions. Warehouse copies
owned by the destination project's owners are automatic grants. Other catalogs use
explicit project settings. Existing Glue sources never make grants transitive.
"""

import boto3

from application.projects.access import Role
from application.projects.csv_warehouse import project_output
from application.projects.repository import DynamoProjectRepository, ProjectRepository
from application.projects.source_store import (
    DynamoSourceRepository,
    SourceRepository,
    WarehouseCopyConfig,
)
from application.settings import Settings, get_settings
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable


def databases(project_id: str, projects: ProjectRepository, sources: SourceRepository) -> list[str]:
    if projects.get(project_id) is None:
        return []
    owners = [m.sub for m in projects.members(project_id) if m.role == Role.OWNER]
    owned = {
        project.id
        for owner in owners
        for project, role in projects.list_for(owner)
        if role == Role.OWNER
    }
    return sorted(
        {
            source.config.glue_database
            for owned_id in owned
            for source in sources.list(owned_id)
            if isinstance(source.config, WarehouseCopyConfig) and source.status == "ready"
        }
    )


def deployed_databases(project_id: str) -> list[str]:
    settings = get_settings()
    if not settings.table_name:
        return []
    return databases(
        project_id,
        DynamoProjectRepository(settings.table_name),
        DynamoSourceRepository(settings.table_name),
    )


def output(settings: Settings, project_id: str) -> str:
    if not settings.copies_bucket:
        raise SourceUnreachable("현재 계정의 데이터 저장소가 설정되지 않았습니다.")
    return project_output(f"s3://{settings.copies_bucket}/athena-results/", project_id)


def grant(
    access: AthenaGlueAccess, project_id: str, owned: list[str], settings: Settings
) -> AthenaGlueConfig:
    """Resolve a server-owned grant, never accept a client-supplied database as a grant."""
    region = boto3.Session().region_name or "ap-northeast-2"
    grants = list(settings.current_account_connections.get(project_id, []))
    if owned and settings.copies_bucket:
        grants.append(
            AthenaGlueConfig(
                account_mode="current",
                region=region,
                databases=owned,
                workgroup=settings.copy_workgroup,
                output_location=output(settings, project_id),
            )
        )
    matches = [
        candidate
        for candidate in grants
        if candidate.account_mode == "current"
        and candidate.region == access.region
        and candidate.catalog == access.catalog
        and candidate.table_bucket == access.table_bucket
    ]
    if not matches:
        raise SourceUnreachable(
            "이 프로젝트에 허용된 현재 계정 연결이 없습니다. "
            "소유한 복사본을 사용하거나 관리자에게 카탈로그 접근 설정을 요청하세요."
        )
    targets = {(g.workgroup, g.output_location) for g in matches}
    if len(targets) != 1:
        raise SourceUnreachable("현재 계정 연결의 워크그룹과 결과 위치 설정이 서로 다릅니다.")
    allowed = sorted({database for g in matches for database in g.databases})
    resolved = matches[0].model_copy(update={"databases": allowed})
    if isinstance(access, AthenaGlueConfig):
        if not set(access.databases) <= set(allowed):
            raise SourceUnreachable("이 프로젝트에 연결할 수 없는 현재 계정 데이터베이스입니다.")
        if (
            access.workgroup != resolved.workgroup
            or access.output_location != resolved.output_location
        ):
            raise SourceUnreachable(
                "현재 계정의 워크그룹과 결과 위치는 자동 설정된 값을 사용하세요."
            )
    return resolved


def reader_role(config: AthenaGlueConfig, project_id: str, settings: Settings) -> str:
    if (
        not config.catalog
        and not config.table_bucket
        and all(d.startswith("kcopy_") for d in config.databases)
        and config.workgroup == settings.copy_workgroup
        and settings.copies_bucket
        and config.output_location == output(settings, project_id)
    ):
        return settings.copy_scoped_reader_role_arn
    return settings.current_account_scoped_reader_role_arn
