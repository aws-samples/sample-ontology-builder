"""Whole-project collection reads, explicit archive preparation and reviewed analysis."""

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.documents.collection_store import CollectionChanged
from application.documents.collections import prefix
from application.projects.access import Role, require_whole_data
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo

router = APIRouter(
    prefix="/projects/{project_id}/document-collections", tags=["document-collections"]
)


class Create(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    collection_id: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9_-]*$")


class Version(BaseModel):
    version: int = Field(ge=1)


class Analyze(Version):
    removals: list[str] = Field(default_factory=list, max_length=5000)


class Propose(Version):
    selections: dict[str, str] = Field(max_length=5000)


def service(request: Request) -> Any:
    return request.app.state.document_collections


def call(action: Any, *args: Any) -> Any:
    try:
        return action(*args)
    except LookupError as error:
        raise HTTPException(404, "자료 묶음 또는 가져오기 기록을 찾지 못했습니다.") from error
    except CollectionChanged as error:
        raise HTTPException(409, "자료 상태가 바뀌었습니다. 새로 확인해 주세요.") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def launch(request: Request, item: Any, mode: str) -> None:
    try:
        request.app.state.collection_starter.start(item, mode)
    except Exception as error:
        service(request).fail(
            {
                "project_id": item.project_id,
                "import_id": item.id,
                "token": item.run_token,
                "error": str(error),
            }
        )
        raise HTTPException(503, "자료 처리를 시작하지 못했습니다. 다시 시도해 주세요.") from error


@router.get("")
def list_collections(
    request: Request, project_id: str, principal: CurrentPrincipal, projects: ProjectRepo
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    svc = service(request)
    return {
        "collections": [
            {
                **head.model_dump(exclude={"document_ids"}),
                "documents": len(head.document_ids),
                "import": svc.imported(
                    project_id, head.pending_import or head.active_import
                ).model_dump(exclude={"finished_ids"}),
            }
            for head in svc.records.list(project_id)
            if head.pending_import or head.active_import
        ]
    }


@router.post("", status_code=201)
def create(
    request: Request,
    project_id: str,
    body: Create,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    head, item, url = call(
        service(request).create, project_id, body.name.strip(), principal.sub, body.collection_id
    )
    return {
        "collection": head.model_dump(exclude={"document_ids"}),
        "import": item.model_dump(exclude={"finished_ids"}),
        "url": url,
    }


@router.get("/imports/{import_id}")
def read(
    request: Request,
    project_id: str,
    import_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    part: Literal["documents", "proposals", "summary", "tables"] = "documents",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    query: str = Query("", max_length=200),
    product: str = Query("", max_length=200),
    failures: bool = False,
    directory: str = Query("", max_length=1000),
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    svc = service(request)
    item = call(svc.imported, project_id, import_id)
    head = call(svc.head, project_id, item.collection_id)
    result: dict[str, Any] = {
        "collection": head.model_dump(exclude={"document_ids"}),
        "import": item.model_dump(exclude={"finished_ids"}),
        "items": [],
        "total": 0,
    }
    if item.phase in {"uploaded", "preparing", "cancelled"} or (
        item.phase == "failed" and not item.total
    ):
        return result
    plan = call(svc.manifest, item)
    root = prefix(project_id, head.id, item.id)
    if part == "documents":
        from collections import Counter

        start = directory.rstrip("/") + "/" if directory else ""
        folders = Counter(
            u["path"][len(start) :].split("/")[0]
            for u in plan["units"]
            if u["path"].startswith(start) and "/" in u["path"][len(start) :]
        )
        docs = {d.id: d for d in svc.documents.list(project_id)}
        units = [
            u
            for u in plan["units"]
            if (not query or query.casefold() in f"{u['path']} {u['title']}".casefold())
            and u["path"].startswith(start)
            and (not product or u["metadata"].get("product") == product)
            and (
                not failures
                or (docs.get(u["document_id"]) and docs[u["document_id"]].status == "failed")
            )
        ]
        result.update(
            items=[
                {**u, "document": docs.get(u["document_id"])}
                for u in units[offset : offset + limit]
            ],
            total=len(units),
            directories=[
                {"name": name, "path": start + name, "count": count}
                for name, count in sorted(folders.items())
            ],
            missing=plan["missing"],
            skipped_count=len(plan["skipped"]),
            skipped=plan["skipped"][:50],
            warnings=plan["warnings"],
            products=sorted({u["metadata"].get("product", "") for u in plan["units"]} - {""}),
            tables=plan["tables"],
            counts={
                kind: sum(u["change"] == kind for u in plan["units"])
                for kind in ("new", "changed", "unchanged")
            },
        )
    elif part == "tables":
        result.update(items=plan["tables"], total=len(plan["tables"]))
    elif item.phase == "review":
        data = json.loads(svc.files.get_json(root + f"/{part}.json"))
        if part == "proposals":
            result.update(items=data[offset : offset + limit], total=len(data))
        else:
            result.update(
                summary={k: v for k, v in data.items() if k != "findings"},
                items=data["findings"][offset : offset + limit],
                total=len(data["findings"]),
            )
    return result


@router.post("/imports/{import_id}/prepare", status_code=202)
def prepare(
    request: Request,
    project_id: str,
    import_id: str,
    body: Version,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> Any:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    item = call(service(request).uploaded, project_id, import_id, body.version)
    launch(request, item, "prepare")
    return item.model_dump(exclude={"finished_ids"})


@router.post("/imports/{import_id}/analyze", status_code=202)
def analyze(
    request: Request,
    project_id: str,
    import_id: str,
    body: Analyze,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> Any:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    item = call(service(request).confirm, project_id, import_id, body.version, body.removals)
    launch(request, item, "analyze")
    return item.model_dump(exclude={"finished_ids"})


@router.post("/imports/{import_id}/cancel")
def cancel(
    request: Request,
    project_id: str,
    import_id: str,
    body: Version,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> Any:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return call(service(request).cancel, project_id, import_id, body.version)


@router.post("/imports/{import_id}/proposals")
def propose(
    request: Request,
    project_id: str,
    import_id: str,
    body: Propose,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    return {
        "change_ids": call(
            service(request).propose, project_id, import_id, body.version, body.selections
        )
    }


@router.get("/imports/{import_id}/records")
def records(
    request: Request,
    project_id: str,
    import_id: str,
    path: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    group_by: str = "",
    aggregate: Literal["rows", "count", "average", "sum", "min", "max"] = "rows",
    value_column: str = "",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    result: dict[str, Any] = call(
        service(request).table,
        project_id,
        import_id,
        path,
        offset,
        limit,
        group_by,
        aggregate,
        value_column,
    )
    return result


@router.get("/imports/{import_id}/file")
def file(
    request: Request,
    project_id: str,
    import_id: str,
    path: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, str]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    svc = service(request)
    item = call(svc.imported, project_id, import_id)
    plan = call(svc.manifest, item)
    if path not in {f["path"] for f in plan["files"]}:
        raise HTTPException(404, "자료 묶음에 없는 파일입니다.")
    key = prefix(project_id, item.collection_id, import_id) + "/raw/" + path
    return {"url": svc.files.view_url(key, 3600)}
