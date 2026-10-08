"""Sources of a project. Only Athena/Glue for now; CSV uploads will produce the same catalog."""

import contextlib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from adapters.execution import lambdas
from adapters.persistence.current_account import deployed_databases
from adapters.warehouse.source_access import own_region
from application.analysis.analysis import start_run
from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import load_snapshot
from application.projects import current_account
from application.projects.access import Role, require, require_whole_data
from application.projects.source_access import databases_of
from application.projects.source_store import (
    CaptureSummary,
    Source,
    SourceRepository,
    catalog_key,
    load_catalog,
    save_catalog,
)
from application.settings import Settings, get_settings
from core.query.firewall import EVERYTHING, DataScope, visible
from core.sources import athena_glue
from core.sources.athena_glue import AthenaGlueAccess, AthenaGlueConfig, SourceUnreachable
from core.sources.catalog import Catalog
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

RUNS_AS = {"_current_catalog": ("worker",)}


def _current_catalog(access: AthenaGlueAccess, databases: list[str]) -> Catalog:
    session = boto3.Session(region_name=access.region)
    if access.catalog:
        return athena_glue.capture_catalog_metadata(session, access.catalog, databases)
    catalog_id = None
    if access.table_bucket:
        try:
            account = session.client("sts").get_caller_identity()["Account"]
        except (ClientError, BotoCoreError) as error:
            raise SourceUnreachable("현재 AWS 계정을 확인하지 못했습니다.") from error
        catalog_id = f"{account}:s3tablescatalog/{access.table_bucket}"
    return athena_glue.capture_catalog(session, databases, catalog_id)


class AthenaGlueConnector(Protocol):
    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]: ...
    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog: ...


@dataclass
class BotoAthenaGlueConnector:
    """Reaches the customer's catalog through their role, which must admit the project
    alone (athena_glue.require_bound) unless the deployment trusts it as it is."""

    trusted_roles: Mapping[str, str] = field(default_factory=dict)
    current_databases: Callable[[str], list[str]] = deployed_databases
    settings: Settings = field(default_factory=get_settings)

    def current_grant(self, access: AthenaGlueAccess, project_id: str) -> AthenaGlueConfig:
        return current_account.grant(
            access,
            project_id,
            self.current_databases(project_id),
            self.settings,
            region=own_region(),
        )

    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]:
        if access.account_mode == "current":
            granted = self.current_grant(access, project_id)
            # Probe granted databases only; never enumerate the shared account.
            _current_catalog(access, granted.databases)
            return granted.databases
        session = athena_glue.assume(access, project_id)
        athena_glue.require_bound(access, project_id, self.trusted_roles)
        if access.catalog:
            return athena_glue.list_catalog_databases(session, access.catalog)
        return athena_glue.list_databases(session, access.glue_catalog_id)

    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog:
        if config.account_mode == "current":
            self.current_grant(config, project_id)
            return _current_catalog(config, config.databases)
        session = athena_glue.assume(config, project_id)
        athena_glue.require_bound(config, project_id, self.trusted_roles)
        if config.catalog:
            return athena_glue.capture_catalog_metadata(session, config.catalog, config.databases)
        return athena_glue.capture_catalog(session, config.databases, config.glue_catalog_id)


class WorkerAthenaGlueConnector:
    """The same, run in the worker: the API's own role cannot reach customer accounts."""

    def __init__(self, function_name: str) -> None:
        self._name = function_name

    def _call(self, op: str, project_id: str, config: AthenaGlueAccess) -> Any:
        body = lambdas.call(
            self._name,
            {
                "action": "athena_glue",
                "op": op,
                "project_id": project_id,
                "config": config.model_dump(mode="json"),
            },
        )
        if "unreachable" in body:
            raise SourceUnreachable(body["unreachable"])
        return body["result"]

    def list_databases(self, access: AthenaGlueAccess, project_id: str) -> list[str]:
        return self._call("list_databases", project_id, access)

    def capture(self, config: AthenaGlueConfig, project_id: str) -> Catalog:
        return Catalog.model_validate(self._call("capture", project_id, config))


def connect(connector: AthenaGlueConnector, event: dict[str, Any]) -> dict[str, Any]:
    """The worker's side of WorkerAthenaGlueConnector."""
    try:
        if event["op"] == "list_databases":
            access = AthenaGlueAccess.model_validate(event["config"])
            return {"result": connector.list_databases(access, event["project_id"])}
        config = AthenaGlueConfig.model_validate(event["config"])
        return {"result": connector.capture(config, event["project_id"]).model_dump(mode="json")}
    except SourceUnreachable as error:
        return {"unreachable": str(error)}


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
    return request.app.state.sources


def _artifacts(request: Request) -> ArtifactStore:
    return request.app.state.artifacts


def _connector(request: Request) -> AthenaGlueConnector:
    return request.app.state.athena_glue


def _default_budget(request: Request) -> int:
    return request.app.state.analysis_budget_bytes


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


@router.get("/athena-glue/trust")
def trust(project_id: str, principal: CurrentPrincipal, projects: ProjectRepo) -> Trust:
    """What the customer's role trust names so that only this project reaches it."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    return Trust(external_id=athena_glue.external_id(project_id))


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
                request.app.state.connection_settings,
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
    held = {d.lower() for s in sources.list(project_id) for d in databases_of(s)}
    shared = sorted(d for d in body.config.databases if d.lower() in held)
    if shared:
        raise HTTPException(
            409, f"이 프로젝트의 다른 소스가 이미 읽는 데이터베이스입니다: {', '.join(shared)}"
        )
    source_id = f"source-{uuid.uuid4().hex[:12]}"
    try:
        if body.config.account_mode == "current":
            require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
            current_account.grant(
                body.config,
                project_id,
                current_account.databases(project_id, projects, sources),
                request.app.state.connection_settings,
                region=own_region(),
            )
        capture = _capture(connector, artifacts, project_id, source_id, body.config)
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
        created_by=principal.username,
        analysis_budget_bytes=body.analysis_budget_bytes,
        settings_changed_by=principal.username if body.analysis_budget_bytes is not None else "",
        settings_changed_at=now if body.analysis_budget_bytes is not None else None,
    )
    sources.put(source)
    # The initial analysis starts on its own; a failure to start is recorded on the run
    # and does not undo a source that was captured successfully.
    with contextlib.suppress(Exception):
        start_run(
            request.app.state.analyses,
            request.app.state.analysis_starter,
            source,
            default_budget,
        )
    return SourceOut.of(source, default_budget)


def _seen_tables(request: Request, project_id: str, scope: DataScope) -> set[str] | None:
    """The tables a member kept to part of the data sees; None: they see all."""
    if scope == EVERYTHING:
        return None
    version = request.app.state.knowledge.active(project_id)
    if version is None:
        return set()
    snapshot = visible(load_snapshot(request.app.state.artifacts, version), scope)
    return {f"{t.source_id}/{t.id}" for t in snapshot.tables}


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
    elif ours is not None:
        config = config.model_copy(
            update={
                "tables": [
                    t for t in config.tables if f"{config.glue_database}.{t.table_name}" in ours
                ]
            }
        )
    update: dict[str, Any] = {"config": config}
    if ours is not None:
        update["last_error"] = ""
        if source.capture:
            update["capture"] = source.capture.model_copy(update={"table_count": len(ours)})
    return source.model_copy(update=update)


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
    seen = _seen_tables(request, project_id, projects.scope_of(project_id, principal.sub))
    listed = sorted(sources.list(project_id), key=lambda s: s.created_at)
    return SourceList(
        sources=[SourceOut.of(_as_seen(s, role, seen), default_budget) for s in listed]
    )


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
    seen = _seen_tables(request, project_id, projects.scope_of(project_id, principal.sub))
    found = _as_seen(source_or_404(sources, project_id, source_id), role, seen)
    return SourceOut.of(found, default_budget)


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


@router.post("/{source_id}/capture")
def recapture(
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
    return SourceOut.of(updated, default_budget)
