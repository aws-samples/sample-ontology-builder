"""Whole-project collection reads, folder uploads with their preparation, reviewed analysis."""

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from application.documents.collection_store import Collection, CollectionChanged
from application.documents.collections import UPLOAD_LINKS, prefix
from application.projects.access import Role, require_whole_data
from core.documents.bundle import MAX_FILES
from knoria_api.auth import CurrentPrincipal
from knoria_api.documents import queue_positions
from knoria_api.projects import Repository as ProjectRepo

COLLECTION_READ_CONCURRENCY = 6

router = APIRouter(
    prefix="/projects/{project_id}/document-collections", tags=["document-collections"]
)


class PickedFile(BaseModel):
    """A file of the picked folder: its path in the folder and its size in bytes."""

    path: str = Field(min_length=1, max_length=1000)
    size: int = Field(ge=0)


class Create(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    collection_id: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9_-]*$")
    files: list[PickedFile] = Field(min_length=1, max_length=MAX_FILES)


class UploadLinks(BaseModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=UPLOAD_LINKS, ge=1, le=UPLOAD_LINKS)


class Version(BaseModel):
    version: int = Field(ge=1)


class Analyze(Version):
    removals: list[str] = Field(default_factory=list, max_length=5000)


class Propose(Version):
    selections: dict[str, str] = Field(max_length=5000)
    review_token: str | None = Field(default=None, min_length=64, max_length=64)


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
    heads = [
        head for head in svc.records.list(project_id) if head.pending_import or head.active_import
    ]

    def describe(head: Collection) -> dict[str, Any]:
        return {
            **head.model_dump(
                exclude={"document_ids", "pending_document_ids", "retained_document_ids"}
            ),
            "documents": len(head.document_ids),
            "import": svc.imported(
                project_id, head.pending_import or head.active_import
            ).model_dump(exclude={"finished_ids"}),
        }

    if len(heads) <= 1:
        return {"collections": [describe(head) for head in heads]}
    # Independent imports share no mutable selection. Keep the collection order and
    # the service's stale-import handling, with a bounded number of storage reads.
    with ThreadPoolExecutor(max_workers=min(COLLECTION_READ_CONCURRENCY, len(heads))) as pool:
        return {"collections": list(pool.map(describe, heads))}


@router.post("", status_code=201)
def create(
    request: Request,
    project_id: str,
    body: Create,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """A new import of a picked folder: which of its files to upload (each on its own,
    links from /uploads) and which are not, with why (an archive, too large, ...)."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    head, item, listed = call(
        service(request).create,
        project_id,
        body.name.strip(),
        principal.sub,
        body.collection_id,
        [(f.path, f.size) for f in body.files],
    )
    return {
        "collection": head.model_dump(
            exclude={"document_ids", "pending_document_ids", "retained_document_ids"}
        ),
        "import": item.model_dump(exclude={"finished_ids"}),
        **listed,
    }


@router.post("/imports/{import_id}/uploads")
def upload_links(
    request: Request,
    project_id: str,
    import_id: str,
    body: UploadLinks,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> dict[str, Any]:
    """Links to upload the import's files, each signed for its size (at most 500 MB)."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    result: dict[str, Any] = call(
        service(request).upload_links, project_id, import_id, body.offset, body.limit
    )
    return result


@router.get("/imports/{import_id}")
def read(
    request: Request,
    project_id: str,
    import_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    part: Literal["documents", "proposals", "summary", "tables", "metadata"] = "documents",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    query: str = Query("", max_length=200),
    failures: bool = False,
    directory: str = Query("", max_length=1000),
    include_resolved: bool = False,
    review: Literal["definitions", "decisions"] = "definitions",
    purpose: Literal["inspect", "answer"] = "inspect",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    svc = service(request)
    item = call(svc.imported, project_id, import_id)
    head = call(svc.head, project_id, item.collection_id)
    if purpose == "answer":
        from knoria_api.collection_answers import read as answer_read

        return answer_read(request.app.state, item, head, part, offset, limit, query)
    result: dict[str, Any] = {
        "collection": head.model_dump(
            exclude={"document_ids", "pending_document_ids", "retained_document_ids"}
        ),
        "import": item.model_dump(exclude={"finished_ids"}),
        "items": [],
        "total": 0,
    }
    if part == "metadata":
        return result
    if item.phase in {"uploaded", "preparing", "cancelled"} or (
        item.phase == "failed" and not item.total
    ):
        return result
    if part == "proposals" and item.phase == "review":
        if review == "decisions":
            return {**result, "review_registry": True}
        if getattr(svc, "expansion", None) is not None and svc.expansion.mode == "review":
            return {**result, "review_registry": True}
        reviewed = call(svc.review, project_id, import_id)
        items = [
            g
            for g in reviewed["items"]
            if include_resolved
            or any(o["state"] in {"new", "blocked", "choose"} for o in g["alternatives"])
        ]
        result.update(
            items=items[offset : offset + limit],
            total=len(items),
            counts=reviewed["counts"],
            knowledge_version=reviewed["knowledge_version"],
            review_token=reviewed["review_token"],
        )
        return result
    plan = call(svc.manifest, item) if part in {"documents", "tables"} else {}
    root = prefix(project_id, head.id, item.id)
    if part == "documents":
        from collections import Counter

        start = directory.rstrip("/") + "/" if directory else ""
        folders = Counter(
            u["path"][len(start) :].split("/")[0]
            for u in plan["units"]
            if u["path"].startswith(start) and "/" in u["path"][len(start) :]
        )
        units = [
            u
            for u in plan["units"]
            if (not query or query.casefold() in f"{u['path']} {u['title']}".casefold())
            and u["path"].startswith(start)
        ]
        # Metadata is filtered and paged before reading live document records.
        # Only the explicit failure filter needs the statuses of all matching units.
        needed = units if failures else units[offset : offset + limit]
        docs = {
            d.id: d for d in svc.documents.get_many(project_id, [u["document_id"] for u in needed])
        }
        if failures:
            units = [
                u
                for u in units
                if (document := docs.get(u["document_id"])) and document.status == "failed"
            ]
        shown = units[offset : offset + limit]
        places = queue_positions(request, [d for u in shown if (d := docs.get(u["document_id"]))])
        result.update(
            items=[
                {
                    **u,
                    "document": docs.get(u["document_id"]),
                    "queue_position": places.get(u["document_id"]),
                }
                for u in shown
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
            tables=[{k: t[k] for k in ("path", "columns", "rows")} for t in plan["tables"]],
            counts={
                kind: sum(u["change"] == kind for u in plan["units"])
                for kind in ("new", "changed", "unchanged")
            },
        )
    elif part == "tables":
        tables = [
            {k: t.get(k) for k in ("path", "columns", "rows", "grouping")} for t in plan["tables"]
        ]
        result.update(items=tables, tables=tables, total=len(tables))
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
            service(request).propose,
            project_id,
            import_id,
            body.version,
            body.selections,
            body.review_token,
        )
    }


@router.get("/imports/{import_id}/proposal-sources")
def proposal_sources(
    request: Request,
    project_id: str,
    import_id: str,
    group_id: str,
    alternative_id: str,
    review_token: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    offset: int = Query(0, ge=0),
    part: Literal["sources", "citations"] = "sources",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    reviewed = call(service(request).review, project_id, import_id)
    if reviewed["review_token"] != review_token:
        raise HTTPException(409, "검토 전제가 바뀌었습니다. 목록부터 다시 확인하세요.")
    group = next((g for g in reviewed["groups"] if g["id"] == group_id), None)
    option = (
        next((o for o in group["alternatives"] if o["id"] == alternative_id), None)
        if group
        else None
    )
    if option is None:
        raise HTTPException(404, "그 제안의 근거를 찾을 수 없습니다.")
    data = option["sources"] if part == "sources" else option["evidence"]
    families = {
        family: i + 1
        for i, family in enumerate(
            sorted(
                {
                    source["original_family"]
                    for source in option["sources"]
                    if source.get("original_family")
                }
            )
        )
    }
    page = data[offset : offset + 100]
    if part == "sources":
        page = [
            {**source, "family": families.get(source.get("original_family", ""))} for source in page
        ]
    return {
        "items": page,
        "total": len(data),
        "next": offset + 100 if offset + 100 < len(data) else None,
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
    purpose: Literal["inspect", "answer"] = "inspect",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    source = None
    if purpose == "answer":
        from knoria_api.collection_answers import reference

        item = call(service(request).imported, project_id, import_id)
        source = reference(call(service(request).head, project_id, item.collection_id), item)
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
    return {**result, "collection_source": source} if source else result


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
    try:
        url = service(request).file_link(project_id, import_id, path)
    except LookupError as error:
        raise HTTPException(404, "자료 묶음에 없는 파일입니다.") from error
    return {"url": url}
