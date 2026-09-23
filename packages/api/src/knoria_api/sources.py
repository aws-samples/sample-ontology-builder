"""Sources of a project. Only Athena/Glue for now; CSV uploads will produce the same catalog."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Protocol

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from knoria_api.access import Role, require
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.source_store import (
    CaptureSummary,
    CatalogStore,
    Source,
    SourceRepository,
    catalog_key,
)
from knoria_core.sources import athena_glue
from knoria_core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable
from knoria_core.sources.catalog import Catalog


class AthenaGlueConnector(Protocol):
    def list_databases(self, access: AthenaGlueAccess, session_name: str) -> list[str]: ...
    def capture(self, config: AthenaGlueConfig, session_name: str) -> Catalog: ...


class BotoAthenaGlueConnector:
    def list_databases(self, access: AthenaGlueAccess, session_name: str) -> list[str]:
        return athena_glue.list_databases(athena_glue.assume(access, session_name))

    def capture(self, config: AthenaGlueConfig, session_name: str) -> Catalog:
        return athena_glue.capture_catalog(
            athena_glue.assume(config, session_name), config.databases
        )


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class DatabaseList(BaseModel):
    databases: list[str]


class SourceInput(BaseModel):
    name: Name
    config: AthenaGlueConfig


class SourceList(BaseModel):
    sources: list[Source]


def _sources(request: Request) -> SourceRepository:
    return request.app.state.sources


def _catalogs(request: Request) -> CatalogStore:
    return request.app.state.catalogs


def _connector(request: Request) -> AthenaGlueConnector:
    return request.app.state.athena_glue


Sources = Annotated[SourceRepository, Depends(_sources)]
Catalogs = Annotated[CatalogStore, Depends(_catalogs)]
Connector = Annotated[AthenaGlueConnector, Depends(_connector)]

router = APIRouter(prefix="/projects/{project_id}/sources", tags=["sources"])


def _unreachable(error: SourceUnreachable) -> HTTPException:
    return HTTPException(422, str(error))


def _capture(
    connector: AthenaGlueConnector,
    catalogs: CatalogStore,
    project_id: str,
    source_id: str,
    config: AthenaGlueConfig,
) -> CaptureSummary:
    catalog = connector.capture(config, project_id)
    key = catalog_key(project_id, source_id, catalog.captured_at)
    catalogs.save(key, catalog)
    return CaptureSummary(
        captured_at=catalog.captured_at, table_count=len(catalog.tables), catalog_key=key
    )


@router.post("/athena-glue/databases")
def list_databases(
    project_id: str,
    body: AthenaGlueAccess,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    connector: Connector,
) -> DatabaseList:
    """Connection test: can we reach the customer's catalog, and which databases are there."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    try:
        return DatabaseList(databases=connector.list_databases(body, project_id))
    except SourceUnreachable as error:
        raise _unreachable(error) from error


@router.post("", status_code=201)
def create_source(
    project_id: str,
    body: SourceInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    catalogs: Catalogs,
    connector: Connector,
) -> Source:
    """Connect and capture in one step; a source that cannot be captured is not saved."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    source_id = f"source-{uuid.uuid4().hex[:12]}"
    try:
        capture = _capture(connector, catalogs, project_id, source_id, body.config)
    except SourceUnreachable as error:
        raise _unreachable(error) from error
    now = datetime.now(UTC)
    source = Source(
        id=source_id,
        project_id=project_id,
        kind="athena_glue",
        name=body.name,
        config=body.config,
        created_at=now,
        updated_at=now,
        capture=capture,
    )
    sources.put(source)
    return source


@router.get("")
def list_sources(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, sources: Sources
) -> SourceList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return SourceList(sources=sorted(sources.list(project_id), key=lambda s: s.created_at))


def _source(sources: SourceRepository, project_id: str, source_id: str) -> Source:
    source = sources.get(project_id, source_id)
    if source is None:
        raise HTTPException(404, "소스를 찾을 수 없습니다.")
    return source


@router.get("/{source_id}")
def get_source(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
) -> Source:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return _source(sources, project_id, source_id)


@router.get("/{source_id}/catalog")
def get_catalog(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    catalogs: Catalogs,
) -> Catalog:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return catalogs.load(_source(sources, project_id, source_id).capture.catalog_key)


@router.post("/{source_id}/capture")
def recapture(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    catalogs: Catalogs,
    connector: Connector,
) -> Source:
    """Capture again. On failure the previous catalog stays in use and the error is recorded."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    source = _source(sources, project_id, source_id)
    now = datetime.now(UTC)
    try:
        capture = _capture(connector, catalogs, project_id, source_id, source.config)
    except SourceUnreachable as error:
        sources.put(source.model_copy(update={"last_error": str(error), "updated_at": now}))
        raise _unreachable(error) from error
    updated = source.model_copy(update={"capture": capture, "last_error": "", "updated_at": now})
    sources.put(updated)
    return updated
