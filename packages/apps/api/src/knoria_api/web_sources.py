"""Web sites added as document sources: a start URL, its preview (sections, counts and
the estimate, nothing fetched but robots.txt and sitemaps), the sections chosen with the
caps, then its crawl and import in the worker (application.documents.web_sources)."""

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.documents.web_store import Caps, WebSourceChanged
from application.projects.access import Role, require_whole_data
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(prefix="/projects/{project_id}/web-sources", tags=["web-sources"])


class Create(BaseModel):
    start_url: str = Field(min_length=8, max_length=2000)


class Start(BaseModel):
    version: int = Field(ge=1)
    # The sections (the first folders under the start URL's) to import; none: all.
    sections: list[str] = Field(default_factory=list, max_length=500)
    caps: Caps = Field(default_factory=Caps)
    # A person confirmed what the preview said it would fetch and cost.
    confirm: bool


class RaiseCaps(BaseModel):
    version: int = Field(ge=1)
    caps: Caps


def service(request: Request) -> Any:
    return request.app.state.web_sources


def call(action: Any, *args: Any) -> Any:
    try:
        return action(*args)
    except LookupError as error:
        raise HTTPException(404, "웹 자료를 찾지 못했습니다.") from error
    except WebSourceChanged as error:
        raise HTTPException(409, "웹 자료의 상태가 바뀌었습니다. 새로 확인해 주세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def launch(request: Request, source: Any, mode: str) -> None:
    try:
        request.app.state.collection_starter.start_web(source, mode)
    except Exception as error:
        service(request).fail(
            {
                "project_id": source.project_id,
                "web_source_id": source.id,
                "token": source.run_token,
                "error": str(error),
            }
        )
        raise HTTPException(
            503, "웹 자료 처리를 시작하지 못했습니다. 다시 시도해 주세요."
        ) from error


@router.get("")
def list_sources(
    request: Request, project_id: str, principal: CurrentPrincipal, projects: ProjectRepo
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    found = sorted(service(request).records.list(project_id), key=lambda s: s.created_at)
    return {"sources": [s.model_dump(mode="json") for s in found]}


@router.post("", status_code=201)
def create(
    request: Request,
    project_id: str,
    body: Create,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """A web site to add: its URL checked (http(s), a public address), its pages found
    in the worker (robots.txt and sitemaps; no page body fetched)."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    source = call(service(request).create, project_id, body.start_url.strip(), principal.sub)
    launch(request, source, "web_preview")
    return {"source": source.model_dump(mode="json")}


@router.get("/{source_id}")
def read(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    details: bool = True,
) -> dict[str, Any]:
    """The source, its preview once found, its measurement once read."""
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    result: dict[str, Any] = call(
        lambda: service(request).view(project_id, source_id, details=details)
    )
    return result


@router.post("/{source_id}/start", status_code=202)
def start(
    request: Request,
    project_id: str,
    source_id: str,
    body: Start,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """The sections chosen and the caps: refused above the page cap; the pages fetched
    and read in the worker, then held to the token and dollar caps before import."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    if not body.confirm:
        raise HTTPException(422, "미리 보기의 견적을 확인해야 시작합니다.")
    source = call(
        service(request).start,
        project_id,
        source_id,
        body.version,
        body.sections,
        body.caps,
        principal.sub,
    )
    launch(request, source, "web_crawl")
    return {"source": source.model_dump(mode="json")}


class Refresh(BaseModel):
    version: int = Field(ge=1)
    # Larger caps for this fetch (its import stopped at its dollar cap): the source's own.
    caps: Caps | None = None


@router.post("/{source_id}/refresh", status_code=202)
def refresh(
    request: Request,
    project_id: str,
    source_id: str,
    body: Refresh,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """An imported site fetched again: only its pages, each asked whether it changed;
    one unchanged is not read again, new pages in scope are reported, not imported."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    source = call(
        service(request).refresh, project_id, source_id, body.version, principal.sub, body.caps
    )
    launch(request, source, "web_crawl")
    return {"source": source.model_dump(mode="json")}


@router.post("/{source_id}/summary", status_code=202)
def ask_summary(
    request: Request,
    project_id: str,
    source_id: str,
    body: Refresh,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """The site's summary, written in the worker from its pages' readings (no page is
    read again), each finding with links to the pages it rests on."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    source = call(service(request).ask_summary, project_id, source_id, body.version)
    launch(request, source, "web_summary")
    return {"source": source.model_dump(mode="json")}


@router.get("/{source_id}/summary")
def read_summary(
    request: Request,
    project_id: str,
    source_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    paged: bool = False,
    section: str = Query("", max_length=1000),
    offset: int = Query(0, ge=0),
    limit: int = Query(6, ge=1, le=20),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    if paged:
        result: dict[str, Any] = call(
            service(request).summary_page, project_id, source_id, section, offset, limit
        )
        return result
    return {"markdown": call(service(request).summary, project_id, source_id)}


@router.post("/{source_id}/caps", status_code=202)
def raise_caps(
    request: Request,
    project_id: str,
    source_id: str,
    body: RaiseCaps,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """Larger caps for a source read past its own: imported from the pages kept."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    source = call(service(request).raise_caps, project_id, source_id, body.version, body.caps)
    launch(request, source, "web_assemble")
    return {"source": source.model_dump(mode="json")}
