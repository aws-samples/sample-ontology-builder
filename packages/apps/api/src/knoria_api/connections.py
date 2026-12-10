"""Managed JDBC connections (way B): the DBs of the account Knoria is installed in, the
checklist of connecting one, starting it, following it, removing one never saved.

A new DB user's password comes only in the start form's field CloudFront encrypts at the
edge: this API passes it on as it came, and only the provisioner decrypts it.

Who: finding the DBs, planning and starting take the project's owner over all its data
(it lists the account's DBs, makes infrastructure, and may change a DB's group with their
consent); following one, any editor. A connection is a source once saved (sources.py,
`managed_connection`); removing the source removes it (source_deletion.py).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import BaseModel, Field, Json

from application.projects.access import Role, require, require_whole_data
from application.projects.connection_service import ConnectionRefused, ConnectionService, Picked
from application.projects.managed_connections import ConnectionNotFound, ManagedConnection
from core.sources.managed_connection import Change, Check, Database
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}/connections", tags=["connections"])


def _service(request: Request) -> ConnectionService:
    found: ConnectionService | None = getattr(request.app.state, "connections", None)
    if found is None:
        raise HTTPException(404, "이 설치에서는 Knoria가 연결을 만들지 않습니다.")
    return found


Service = Annotated[ConnectionService, Depends(_service)]


class DatabaseList(BaseModel):
    databases: list[Database]


class PlanOut(BaseModel):
    database: Database
    subnet: str
    availability_zone: str
    checks: list[Check]
    changes: list[Change]


class StartForm(BaseModel):
    """How the screen starts a connection: a form, so that CloudFront encrypts its
    `password` field at the edge (field-level encryption on this path, the stack's
    PasswordFieldEncryption) and only the provisioner reads it. `picked` is the choice as
    JSON (a new user by its name alone); `password` a new user's password as CloudFront
    encrypted it, passed on unread."""

    picked: Json[Picked]
    password: str = Field(default="", max_length=16_384, repr=False)


class Refused(BaseModel):
    code: str
    changes: list[Change] = []


def _refused(error: ConnectionRefused) -> HTTPException:
    status = 404 if error.code == "db_not_found" else 409
    return HTTPException(
        status, Refused(code=error.code, changes=error.changes).model_dump(mode="json")
    )


@router.get("/discover")
def discover(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, service: Service
) -> DatabaseList:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    return DatabaseList(databases=service.databases())


@router.post("/plan")
def plan_connection(
    project_id: str,
    body: Picked,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    service: Service,
) -> PlanOut:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    try:
        db, found = service.plan(body)
    except ConnectionRefused as error:
        raise _refused(error) from error
    return PlanOut(
        database=db,
        subnet=found.subnet,
        availability_zone=found.availability_zone,
        checks=found.checks,
        changes=found.changes,
    )


@router.post("/start", status_code=202)
def start_connection(
    project_id: str,
    form: Annotated[StartForm, Form()],
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    service: Service,
) -> ManagedConnection:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    try:
        return service.start(project_id, principal.sub, form.picked, form.password)
    except ConnectionRefused as error:
        raise _refused(error) from error


@router.get("")
def list_connections(
    project_id: str, principal: CurrentPrincipal, projects: ProjectRepo, service: Service
) -> list[ManagedConnection]:
    require(projects, project_id, principal.sub, Role.EDITOR)
    return service.list(project_id)


@router.get("/{connection_id}")
def get_connection(
    project_id: str,
    connection_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    service: Service,
) -> ManagedConnection:
    require(projects, project_id, principal.sub, Role.EDITOR)
    try:
        return service.get(project_id, connection_id)
    except ConnectionNotFound as error:
        raise HTTPException(404, "연결을 찾을 수 없습니다.") from error


@router.delete("/{connection_id}", status_code=202)
def remove_connection(
    project_id: str,
    connection_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    service: Service,
) -> None:
    require_whole_data(projects, project_id, principal.sub, Role.OWNER)
    try:
        service.remove(project_id, connection_id)
    except ConnectionNotFound as error:
        raise HTTPException(404, "연결을 찾을 수 없습니다.") from error
    except ConnectionRefused as error:
        raise _refused(error) from error
