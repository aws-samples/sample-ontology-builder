"""Upload, inspect and explicitly register private evaluation drafts prepared by the agent."""

from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from application.knowledge.evaluation_import_models import (
    MAX_FILE_BYTES,
    DraftReference,
    ImportDraft,
    ImportFile,
    ImportMessage,
    ImportSession,
)
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_store import EvaluationConflict
from application.projects.access import Role, require_whole_data
from knoria_api.auth import CurrentPrincipal

router = APIRouter(prefix="/projects/{project_id}/evaluations/imports", tags=["evaluations"])
PAGE = 25
MEDIA = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "csv": "text/csv",
    "tsv": "text/tab-separated-values",
    "md": "text/markdown",
    "txt": "text/plain",
}


def service(request: Request) -> Registration:
    return cast(Registration, request.app.state.evaluation_registration)


Service = Annotated[Registration, Depends(service)]


class DraftView(ImportDraft):
    issues: list[str]
    ready: bool


class FileView(BaseModel):
    id: str
    name: str
    format: str
    size: int
    ready: bool


class ImportView(BaseModel):
    id: str
    revision: int
    status: str
    created_at: datetime
    files: list[FileView]
    drafts: list[DraftView]
    messages: list[ImportMessage]
    total: int
    ready: int
    registered: int
    error: str
    next: int | None
    selectable: dict[str, int]
    task_id: str
    warnings: list[str] = []


def view(session: ImportSession, offset: int = 0) -> ImportView:
    chosen = session.drafts[offset : offset + PAGE]
    issues = {d.id: d.problems() for d in session.drafts}
    selectable = {
        d.id: d.revision for d in session.drafts if not issues[d.id] and not d.registered_case_id
    }
    return ImportView(
        id=session.id,
        revision=session.revision,
        status=session.status,
        created_at=session.created_at,
        files=[FileView(**f.model_dump()) for f in session.files],
        drafts=[
            DraftView(**d.model_dump(), issues=issues[d.id], ready=d.id in selectable)
            for d in chosen
        ],
        messages=[m.model_copy(update={"text": m.text[:8000]}) for m in session.messages[-10:]],
        total=len(session.drafts),
        ready=len(selectable),
        selectable=selectable,
        task_id=session.task_id,
        warnings=session.warnings,
        registered=sum(bool(d.registered_case_id) for d in session.drafts),
        error=session.error,
        next=offset + PAGE if len(session.drafts) > offset + PAGE else None,
    )


def mine(services: Registration, project: str, id: str, user: str) -> ImportSession:
    try:
        return services.owned(project, id, user)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error


def write_error(error: Exception) -> HTTPException:
    return HTTPException(409 if isinstance(error, EvaluationConflict) else 422, str(error)[:500])


@router.post("", status_code=201)
def create(project_id: str, principal: CurrentPrincipal, services: Service) -> ImportView:
    return view(services.create(project_id, principal.sub))


@router.get("")
def sessions(
    project_id: str, principal: CurrentPrincipal, services: Service
) -> dict[str, list[dict[str, Any]]]:
    require_whole_data(services.projects, project_id, principal.sub, Role.EDITOR)
    return {
        "sessions": [
            {
                "id": s.id,
                "created_at": s.created_at.isoformat(),
                "status": s.status,
                "total": len(s.drafts),
                "files": [f.name for f in s.files],
            }
            for s in services.sessions.list(project_id, principal.sub)
        ]
    }


@router.get("/{id}")
def get(
    project_id: str,
    id: str,
    principal: CurrentPrincipal,
    services: Service,
    offset: Annotated[int, Query(ge=0, le=200)] = 0,
) -> ImportView:
    return view(mine(services, project_id, id, principal.sub), offset)


class Versioned(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


class FileInput(Versioned):
    name: str = Field(min_length=1, max_length=200)
    size: int = Field(ge=1, le=MAX_FILE_BYTES)


class ImportUpload(BaseModel):
    file: FileView
    url: str
    media_type: str
    revision: int


@router.post("/{id}/files", status_code=201)
def upload(
    project_id: str,
    id: str,
    body: FileInput,
    request: Request,
    principal: CurrentPrincipal,
    services: Service,
) -> ImportUpload:
    session = mine(services, project_id, id, principal.sub)
    try:
        services.idle(session, body.revision)
        extension = body.name.rsplit(".", 1)[-1].lower()
        file = services.add_file(
            session, body.name, MEDIA.get(extension, "application/octet-stream"), body.size
        )
    except (ValueError, EvaluationConflict) as error:
        raise write_error(error) from error
    url = services.files.upload_url(file.key, file.media_type, 600)
    if not request.app.state.connection_settings.document_bucket:
        url = f"/api/projects/{project_id}/evaluations/imports/{id}/files/{file.id}/content"
    return ImportUpload(
        file=FileView(**file.model_dump()),
        url=url,
        media_type=file.media_type,
        revision=session.revision,
    )


def file_of(session: ImportSession, id: str) -> ImportFile:
    found = next((f for f in session.files if f.id == id), None)
    if found is None:
        raise HTTPException(404, "파일을 찾을 수 없습니다.")
    return found


@router.put("/{id}/files/{file_id}/content")
async def local_upload(
    project_id: str,
    id: str,
    file_id: str,
    request: Request,
    principal: CurrentPrincipal,
    services: Service,
) -> Response:
    if request.app.state.connection_settings.document_bucket:
        raise HTTPException(404)
    session = mine(services, project_id, id, principal.sub)
    file = file_of(session, file_id)
    if file.ready:
        raise HTTPException(409, "완료한 파일은 새 파일로 추가하세요.")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > file.size:
            raise HTTPException(413, "파일 크기가 다릅니다.")
    if len(body) != file.size:
        raise HTTPException(422, "파일 업로드가 끝나지 않았습니다.")
    services.files.write(file.key, bytes(body), file.media_type)
    return Response(status_code=204)


@router.post("/{id}/files/{file_id}/complete")
def complete(
    project_id: str,
    id: str,
    file_id: str,
    body: Versioned,
    principal: CurrentPrincipal,
    services: Service,
) -> ImportView:
    session = mine(services, project_id, id, principal.sub)
    try:
        services.idle(session, body.revision)
        services.finish_file(session, file_id)
    except (ValueError, EvaluationConflict) as error:
        raise write_error(error) from error
    return view(session)


@router.get("/{id}/files/{file_id}/view")
def file_view(
    project_id: str,
    id: str,
    file_id: str,
    request: Request,
    principal: CurrentPrincipal,
    services: Service,
) -> dict[str, str]:
    session = mine(services, project_id, id, principal.sub)
    file = file_of(session, file_id)
    if not file.ready:
        raise HTTPException(409, "파일 업로드가 끝나지 않았습니다.")
    url = services.files.view_url(file.key, 600, file.version)
    if not request.app.state.connection_settings.document_bucket:
        url = f"/api/projects/{project_id}/evaluations/imports/{id}/files/{file.id}/content"
    return {"url": url}


@router.get("/{id}/files/{file_id}/content")
def local_read(
    project_id: str,
    id: str,
    file_id: str,
    request: Request,
    principal: CurrentPrincipal,
    services: Service,
) -> Response:
    if request.app.state.connection_settings.document_bucket:
        raise HTTPException(404)
    session = mine(services, project_id, id, principal.sub)
    file = file_of(session, file_id)
    if not file.ready:
        raise HTTPException(409)
    return Response(services.files.read(file.key, file.version), media_type=file.media_type)


class DraftEdit(Versioned):
    draft_revision: int = Field(ge=1)
    reference: DraftReference
    sql_confirmed: bool = False


class DraftEditView(BaseModel):
    revision: int
    draft: DraftView


@router.put("/{id}/drafts/{draft_id}")
def edit(
    project_id: str,
    id: str,
    draft_id: str,
    body: DraftEdit,
    principal: CurrentPrincipal,
    services: Service,
) -> DraftEditView:
    session = mine(services, project_id, id, principal.sub)
    try:
        services.idle(session, body.revision)
        draft = services.edit(
            session, draft_id, body.draft_revision, body.reference, body.sql_confirmed
        )
    except (ValueError, EvaluationConflict) as error:
        raise write_error(error) from error
    issues = draft.problems()
    return DraftEditView(
        revision=session.revision,
        draft=DraftView(
            **draft.model_dump(), issues=issues, ready=not issues and not draft.registered_case_id
        ),
    )


class Register(Versioned):
    drafts: dict[str, int] = Field(min_length=1, max_length=100)
    reviewed: Literal[True]


@router.post("/{id}/register")
def register(
    project_id: str, id: str, body: Register, principal: CurrentPrincipal, services: Service
) -> ImportView:
    session = mine(services, project_id, id, principal.sub)
    try:
        services.idle(session, body.revision)
        services.register(session, body.drafts)
    except (ValueError, EvaluationConflict) as error:
        raise write_error(error) from error
    return view(session)


class CancelImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=100)


@router.post("/{id}/cancel")
def cancel(
    project_id: str, id: str, body: CancelImport, principal: CurrentPrincipal, services: Service
) -> ImportView:
    session = mine(services, project_id, id, principal.sub)
    if session.task_id != body.task_id or session.status != "thinking":
        raise HTTPException(409, "초안이 바뀌었거나 등록 중입니다. 다시 확인하세요.")
    session.status, session.task_id, session.error = (
        "idle",
        "",
        "작성을 중지했습니다. 저장된 초안은 유지합니다.",
    )
    services.write(session)
    return view(session)
