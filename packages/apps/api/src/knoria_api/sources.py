"""Sources of a project. Only Athena/Glue for now; CSV uploads will produce the same catalog."""

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from adapters.persistence.connection_settings import connection_settings
from adapters.warehouse.source_access import own_region
from application.analysis.analysis import start_run
from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import load_snapshot
from application.knowledge.views import view_of
from application.projects import current_account
from application.projects.access import Role, require, require_whole_data
from application.projects.repository import ProjectRepository
from application.projects.source_access import databases_of
from application.projects.source_catalog import AthenaGlueConnector
from application.projects.source_store import (
    CaptureSummary,
    CsvConfig,
    Source,
    SourceExists,
    SourceRepository,
    catalog_key,
    load_catalog,
    save_catalog,
)
from application.projects.table_samples import SampleQuery, TableSample, sample_sql
from core.analysis.athena import QueryFailed
from core.query.firewall import EVERYTHING, DataScope
from core.source_context.model import digest
from core.sources import athena_glue
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable
from core.sources.catalog import Catalog
from knoria_api import source_context
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


GIB = 1024**3
TIB = 1024**4
# What one analysis of a source may be set to scan: below this a profile reads too little
# of a warehouse to learn from; above it one run costs more than anyone means to spend.
MIN_ANALYSIS_BUDGET = 10 * GIB
MAX_ANALYSIS_BUDGET = 10 * TIB
AnalysisBudgetBytes = Annotated[int, Field(ge=MIN_ANALYSIS_BUDGET, le=MAX_ANALYSIS_BUDGET)]


class SourceInput(BaseModel):
    name: Name
    config: AthenaGlueConfig
    # Omitted or null: use the deployment default, including for the initial analysis.
    analysis_budget_bytes: AnalysisBudgetBytes | None = None
    context_draft_id: str | None = Field(default=None, max_length=160)
    # A connection Knoria made (connections.py), ready: saved as this source, its reader
    # role, catalog, workgroup and results taken from its record, never from the request.
    managed_connection: str | None = Field(default=None, max_length=64)


class AnalysisBudget(BaseModel):
    """What an analysis of a source started now may scan, and what it may be set to."""

    bytes: int
    is_default: bool
    default_bytes: int
    min_bytes: int = MIN_ANALYSIS_BUDGET
    max_bytes: int = MAX_ANALYSIS_BUDGET


class DatabaseList(BaseModel):
    databases: list[str]
    workgroup: str | None = None
    output_location: str | None = None
    analysis_budget: AnalysisBudget
    can_manage_budget: bool


class SourceOut(Source):
    """A source as it is read: with its analysis budget as it stands (set, or the default)."""

    analysis_budget: AnalysisBudget

    @classmethod
    def of(cls, source: Source, default_bytes: int) -> SourceOut:
        return cls(
            **dict(source),
            analysis_budget=AnalysisBudget(
                bytes=source.analysis_budget_or(default_bytes),
                is_default=source.analysis_budget_bytes is None,
                default_bytes=default_bytes,
            ),
        )


class SourceSettingsInput(BaseModel):
    """A source's settings to change; a field left out stays as it is."""

    model_config = ConfigDict(extra="forbid")

    # null: the deployment's default again.
    analysis_budget_bytes: AnalysisBudgetBytes | None = None


class SourceList(BaseModel):
    sources: list[SourceOut]


def _sources(request: Request) -> SourceRepository:
    kept: SourceRepository = request.app.state.sources
    return kept


def _artifacts(request: Request) -> ArtifactStore:
    kept: ArtifactStore = request.app.state.artifacts
    return kept


def _connector(request: Request) -> AthenaGlueConnector:
    kept: AthenaGlueConnector = request.app.state.athena_glue
    return kept


def _default_budget(request: Request) -> int:
    kept: int = request.app.state.analysis_budget_bytes
    return kept


Sources = Annotated[SourceRepository, Depends(_sources)]
Artifacts = Annotated[ArtifactStore, Depends(_artifacts)]
Connector = Annotated[AthenaGlueConnector, Depends(_connector)]
DefaultBudget = Annotated[int, Depends(_default_budget)]

router = APIRouter(prefix="/projects/{project_id}/sources", tags=["sources"])


def _unreachable(error: SourceUnreachable) -> HTTPException:
    return HTTPException(422, str(error))


def _capture(
    connector: AthenaGlueConnector,
    artifacts: ArtifactStore,
    project_id: str,
    source_id: str,
    config: AthenaGlueConfig,
) -> CaptureSummary:
    catalog = connector.capture(config, project_id)
    key = catalog_key(project_id, source_id, catalog.captured_at)
    save_catalog(artifacts, key, catalog)
    return CaptureSummary(
        captured_at=catalog.captured_at, table_count=len(catalog.tables), catalog_key=key
    )


class Trust(BaseModel):
    external_id: str
    # The role the customer's role must trust, this install's worker (the stack sets it);
    # null where Knoria is not deployed.
    worker_role_arn: str | None


@router.get("/athena-glue/trust")
def trust(
    request: Request, project_id: str, principal: CurrentPrincipal, projects: ProjectRepo
) -> Trust:
    """What the customer's role trust names so that only this project reaches it: the
    principal it admits and the External ID that principal's sessions carry."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    settings = request.app.state.connection_settings
    return Trust(
        external_id=athena_glue.external_id(project_id),
        worker_role_arn=settings.worker_role_arn or None,
    )


@router.post("/athena-glue/databases", response_model_exclude_none=True)
def list_databases(
    request: Request,
    project_id: str,
    body: AthenaGlueAccess,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    connector: Connector,
    sources: Sources,
    default_budget: DefaultBudget,
) -> DatabaseList:
    """Connection test: can we reach the customer's catalog, and which databases are there."""
    _, role = require(projects, project_id, principal.sub, Role.EDITOR)
    try:
        granted = None
        if body.account_mode == "current":
            require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
            granted = current_account.grant(
                body,
                project_id,
                current_account.databases(project_id, projects, sources),
                connection_settings(request.app.state.connection_settings),
                region=own_region(),
            )
        result = DatabaseList(
            databases=connector.list_databases(body, project_id),
            analysis_budget=AnalysisBudget(
                bytes=default_budget, is_default=True, default_bytes=default_budget
            ),
            can_manage_budget=role == Role.OWNER,
        )
        if granted is not None:
            result.databases = [d for d in result.databases if d in granted.databases]
            result.workgroup = granted.workgroup
            result.output_location = granted.output_location
        return result
    except SourceUnreachable as error:
        raise _unreachable(error) from error


@router.post("", status_code=201)
def create_source(
    request: Request,
    project_id: str,
    body: SourceInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    artifacts: Artifacts,
    connector: Connector,
    default_budget: DefaultBudget,
) -> SourceOut:
    """Connect and capture in one step; a source that cannot be captured is not saved.

    A table is known by its database and name: a second source reading a database
    another source of the project reads would name the same tables, so it is refused.
    """
    require(projects, project_id, principal.sub, Role.EDITOR)
    if body.analysis_budget_bytes is not None:
        require(projects, project_id, principal.sub, Role.OWNER)
    source_id = f"source-{uuid.uuid4().hex[:12]}"
    if body.managed_connection:
        body = _managed(request, projects, principal.sub, project_id, body)
    if body.context_draft_id:
        require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
        source_context.enabled(request)
        draft, existing = request.app.state.source_context.reserve_connection(
            project_id,
            body.context_draft_id,
            digest(body.model_dump(mode="json", exclude={"context_draft_id"})),
        )
        if existing:
            request.app.state.source_context.capture_ready(existing)
            return SourceOut.of(existing, default_budget)
        source_id = draft.source_id
    held = {
        d.lower() for s in sources.list(project_id) if s.id != source_id for d in databases_of(s)
    }
    shared = sorted(d for d in body.config.databases if d.lower() in held)
    active = request.app.state.knowledge.active(project_id)
    scoped = (
        active is not None and load_snapshot(artifacts, active).identifier_format == "scoped-v1"
    )
    if shared and not scoped:
        raise HTTPException(
            409, f"이 프로젝트의 다른 소스가 이미 읽는 데이터베이스입니다: {', '.join(shared)}"
        )
    try:
        if body.config.account_mode == "current":
            require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
            current_account.grant(
                body.config,
                project_id,
                current_account.databases(project_id, projects, sources),
                connection_settings(request.app.state.connection_settings),
                region=own_region(),
            )
        capture = _capture(connector, artifacts, project_id, source_id, body.config)
    except SourceUnreachable as error:
        raise _unreachable(error) from error
    # A capture may outlast a deletion or permission change in another request.
    require(projects, project_id, principal.sub, Role.EDITOR)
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
        created_by=principal.username,
        analysis_budget_bytes=body.analysis_budget_bytes,
        settings_changed_by=principal.username if body.analysis_budget_bytes is not None else "",
        settings_changed_at=now if body.analysis_budget_bytes is not None else None,
    )
    try:
        sources.put_new(source)
    except SourceExists:
        source = source_or_404(sources, project_id, source_id)
    if body.managed_connection:
        request.app.state.connections.attach(project_id, body.managed_connection, source.id)
    if request.app.state.source_context.capture_ready(source):
        return SourceOut.of(source, default_budget)
    # The initial analysis starts on its own; a failure to start is recorded on the run
    # and does not undo a source that was captured successfully.
    with contextlib.suppress(Exception):
        start_run(
            request.app.state.analyses,
            request.app.state.analysis_starter,
            source,
            default_budget,
            pin_context=request.app.state.source_context.pin,
        )
    return SourceOut.of(source, default_budget)


def _managed(
    request: Request, projects: ProjectRepository, sub: str, project_id: str, body: SourceInput
) -> SourceInput:
    """The source's config of a ready managed connection: how it is reached is the
    record's (external mode through its reader role, its catalog, the install's workgroup
    and the project's results), the databases the person picked of those it lists."""
    from application.projects.managed_connections import ConnectionNotFound

    require_whole_data(projects, project_id, sub, Role.OWNER)
    service = getattr(request.app.state, "connections", None)
    if service is None:
        raise HTTPException(404, "이 설치에서는 Knoria가 연결을 만들지 않습니다.")
    try:
        found = service.get(project_id, body.managed_connection)
    except ConnectionNotFound as error:
        raise HTTPException(404, "연결을 찾을 수 없습니다.") from error
    if found.status != "ready":
        raise HTTPException(409, "연결이 아직 준비되지 않았습니다.")
    if found.source_id:
        raise HTTPException(409, "이 연결은 이미 다른 소스로 저장되었습니다.")
    unknown = sorted(set(body.config.databases) - set(found.databases))
    if unknown:
        raise HTTPException(400, f"이 연결에 없는 스키마입니다: {', '.join(unknown)}")
    config = AthenaGlueConfig(
        account_mode="external",
        role_arn=found.reader_role_arn,
        region=own_region(),
        catalog=found.catalog,
        connection="jdbc",
        databases=body.config.databases,
        workgroup=found.workgroup,
        output_location=found.output_location,
    )
    return body.model_copy(update={"config": config})


def _seen_tables(request: Request, project_id: str, scope: DataScope) -> set[str] | None:
    """The tables a member kept to part of the data sees; None: they see all."""
    if scope == EVERYTHING:
        return None
    version = request.app.state.knowledge.active(project_id)
    if version is None:
        return set()
    artifacts = request.app.state.artifacts
    snapshot = view_of(artifacts, load_snapshot(artifacts, version), scope)
    return {f"{t.source_id}/{t.database}.{t.name}" for t in snapshot.tables}


def _as_seen(source: Source, role: Role, seen: set[str] | None) -> Source:
    """A source as its reader may see it. How it is reached (the role, the results'
    place, the workgroup) is for those who edit it; a member kept to part of the data
    sees its databases, files and tables only as far as their tables go, and not its
    last error, which may name any table."""
    if role.allows(Role.EDITOR):
        return source
    ours = (
        None
        if seen is None
        else {t.split("/", 1)[1] for t in seen if t.startswith(f"{source.id}/")}
    )
    config = source.config
    if isinstance(config, AthenaGlueConfig):
        fields = config.model_dump()
        fields.update(role_arn="", region="", output_location="", workgroup="")
        if ours is not None:
            fields["databases"] = [
                d for d in config.databases if any(t.startswith(f"{d}.") for t in ours)
            ]
        config = AthenaGlueConfig.model_construct(**fields)
    elif ours is not None and isinstance(config, CsvConfig):
        # A copied warehouse's config names only its own database: nothing to trim.
        config = config.model_copy(
            update={
                "tables": [
                    t for t in config.tables if f"{config.glue_database}.{t.table_name}" in ours
                ]
            }
        )
    if isinstance(config, CsvConfig):
        # Preview manifests describe the whole input, not a scoped viewer's tables.
        config = config.model_copy(
            update={
                "tables": [t.model_copy(update={"json_input": None}) for t in config.tables],
            }
        )
    update: dict[str, Any] = {"config": config}
    if ours is not None:
        update["last_error"] = ""
        if source.capture:
            update["capture"] = source.capture.model_copy(update={"table_count": len(ours)})
    return source.model_copy(update=update)


def _require_same_access(
    projects: ProjectRepository, project_id: str, user: str, role: Role, scope: DataScope
) -> None:
    """A source read may outlast deletion or a change to the reader's permissions."""
    _, current_role = require(projects, project_id, user, Role.VIEWER)
    if current_role != role or projects.scope_of(project_id, user) != scope:
        raise HTTPException(409, "프로젝트 권한이 바뀌었습니다. 다시 시도해 주세요.")


@router.get("")
def list_sources(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    request: Request,
    default_budget: DefaultBudget,
) -> SourceList:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    seen = _seen_tables(request, project_id, scope)
    listed = sorted(sources.list(project_id), key=lambda s: s.created_at)
    result = SourceList(
        sources=[SourceOut.of(_as_seen(s, role, seen), default_budget) for s in listed]
    )
    _require_same_access(projects, project_id, principal.sub, role, scope)
    return result


def source_or_404(sources: SourceRepository, project_id: str, source_id: str) -> Source:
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
    request: Request,
    default_budget: DefaultBudget,
) -> SourceOut:
    _, role = require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    seen = _seen_tables(request, project_id, scope)
    found = _as_seen(source_or_404(sources, project_id, source_id), role, seen)
    result = SourceOut.of(found, default_budget)
    _require_same_access(projects, project_id, principal.sub, role, scope)
    return result


@router.patch("/{source_id}/settings")
def change_settings(
    project_id: str,
    source_id: str,
    body: SourceSettingsInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    default_budget: DefaultBudget,
) -> SourceOut:
    """The owners decide what an analysis of the source may scan (what it costs); a run
    already going keeps the budget it started with."""
    require(projects, project_id, principal.sub, Role.OWNER)
    source = source_or_404(sources, project_id, source_id)
    # An import writes the whole source back when it finishes: a change made meanwhile
    # would be lost under it.
    if source.status == "importing":
        raise HTTPException(409, "파일을 가져오는 중에는 설정을 바꿀 수 없습니다.")
    update: dict[str, Any] = {
        "settings_changed_by": principal.username,
        "settings_changed_at": datetime.now(UTC),
    }
    if "analysis_budget_bytes" in body.model_fields_set:
        update["analysis_budget_bytes"] = body.analysis_budget_bytes
    changed = source.model_copy(update=update)
    sources.put(changed)
    return SourceOut.of(changed, default_budget)


@router.get("/{source_id}/catalog")
def get_catalog(
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    artifacts: Artifacts,
) -> Catalog:
    require_whole_data(projects, project_id, principal.sub)
    source = source_or_404(sources, project_id, source_id)
    if source.capture is None:
        raise HTTPException(409, "아직 테이블 정보를 가져오는 중입니다.")
    return load_catalog(artifacts, source.capture.catalog_key)


class TableSampleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    database: str = Field(min_length=1, max_length=255)
    table: str = Field(min_length=1, max_length=255)
    sql: str = Field(min_length=1, max_length=20_000)


@router.post("/{source_id}/sample")
def table_sample(
    project_id: str,
    source_id: str,
    body: TableSampleInput,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    artifacts: Artifacts,
) -> TableSample:
    """Read a raw table sample; the same whole-data boundary as the catalog view."""
    require_whole_data(projects, project_id, principal.sub)
    source = source_or_404(sources, project_id, source_id)
    if source.capture is None:
        raise HTTPException(409, "테이블 정보를 먼저 가져와 주세요.")
    try:
        sql = sample_sql(
            load_catalog(artifacts, source.capture.catalog_key),
            body.database,
            body.table,
            body.sql,
        )
        run = cast(SampleQuery, request.app.state.table_samples)
        result = run(source, body.database, body.table, sql)
        require_whole_data(projects, project_id, principal.sub)
        return result
    except QueryFailed as error:
        raise HTTPException(422, str(error)) from error


@router.post("/{source_id}/capture")
def recapture(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    sources: Sources,
    artifacts: Artifacts,
    connector: Connector,
    default_budget: DefaultBudget,
) -> SourceOut:
    """Capture again. On failure the previous catalog stays in use and the error is recorded."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    source = source_or_404(sources, project_id, source_id)
    if not isinstance(source.config, AthenaGlueConfig):
        raise HTTPException(409, "CSV 소스는 파일을 추가하거나 삭제하면 테이블 정보가 갱신됩니다.")
    now = datetime.now(UTC)
    try:
        capture = _capture(connector, artifacts, project_id, source_id, source.config)
    except SourceUnreachable as error:
        sources.put(source.model_copy(update={"last_error": str(error), "updated_at": now}))
        raise _unreachable(error) from error
    updated = source.model_copy(update={"capture": capture, "last_error": "", "updated_at": now})
    sources.put(updated)
    request.app.state.source_context.capture_ready(updated)
    return SourceOut.of(updated, default_budget)
