"""The project's active knowledge and its versions: what each version changed and where
it came from, going back to an earlier one, and what is new lately."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from mcp_contract.api import ApiError
from mcp_contract.data import page
from pydantic import BaseModel

from application.artifacts import ArtifactStore
from application.knowledge.change_store import ChangeRepository
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    KnowledgeVersion,
    find_version,
    load_snapshot,
    next_version,
    publish_version,
)
from application.knowledge.translation import TranslationRecord, last_record
from application.projects.access import Role, require, require_whole_data
from core.knowledge.forms import counts
from core.knowledge.impact import Reached, reached
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import EVERYTHING, DataScope, visible
from knoria_api.auth import CurrentPrincipal
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts


class ActiveKnowledge(BaseModel):
    version: KnowledgeVersion
    snapshot: KnowledgeSnapshot


class VersionList(BaseModel):
    versions: list[KnowledgeVersion]


def _knowledge(request: Request) -> KnowledgeRepository:
    kept: KnowledgeRepository = request.app.state.knowledge
    return kept


Knowledge = Annotated[KnowledgeRepository, Depends(_knowledge)]
router = APIRouter(prefix="/projects/{project_id}/knowledge", tags=["knowledge"])


def _as_seen(version: KnowledgeVersion, seen: KnowledgeSnapshot) -> KnowledgeVersion:
    """A version's counts as its reader sees the knowledge, not of what they may not."""
    return version.model_copy(
        update={
            "tables": len(seen.tables),
            "joins": len(seen.joins),
            "metrics": len(seen.metrics),
            "valid_metrics": sum(m.status == "valid" for m in seen.metrics),
        }
    )


def _seen(
    artifacts: ArtifactStore, version: KnowledgeVersion, scope: DataScope
) -> tuple[KnowledgeVersion, KnowledgeSnapshot]:
    seen = visible(load_snapshot(artifacts, version), scope)
    return (version if scope == EVERYTHING else _as_seen(version, seen)), seen


def _active(
    project_id: str,
    sub: str,
    projects: ProjectRepo,
    knowledge: KnowledgeRepository,
    artifacts: ArtifactStore,
) -> ActiveKnowledge:
    require(projects, project_id, sub, Role.VIEWER)
    version = knowledge.active(project_id)
    if version is None:
        raise HTTPException(404, "아직 적용된 지식이 없습니다.")
    version, seen = _seen(artifacts, version, projects.scope_of(project_id, sub))
    return ActiveKnowledge(version=version, snapshot=seen)


def _numbered(
    project_id: str,
    number: int,
    sub: str,
    projects: ProjectRepo,
    knowledge: KnowledgeRepository,
    artifacts: ArtifactStore,
) -> ActiveKnowledge:
    require(projects, project_id, sub, Role.VIEWER)
    version = find_version(knowledge, project_id, number)
    if version is None:
        raise HTTPException(404, "그 버전의 지식이 없습니다.")
    version, seen = _seen(artifacts, version, projects.scope_of(project_id, sub))
    return ActiveKnowledge(version=version, snapshot=seen)


@router.get("")
def active_knowledge(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> ActiveKnowledge:
    """The active knowledge whole, for a reader in this process (the MCP bridge): through
    CloudFront a large project's is more than a Lambda answers, and is read by /pages."""
    return _active(project_id, principal.sub, projects, knowledge, artifacts)


# A page the screen reads of the knowledge (GET /pages): 3 MB of its JSON, 4 MB as base64,
# well under the 6 MB a Lambda answers (lambda_handler.LIMIT); one of 2 MB or less is the
# whole knowledge, inline. The knowledge grows with the warehouse (its tables' columns,
# each in every language): 202 tables in three languages were 6.8 MB on 2026-10-11.
PAGE_BYTES = 3_000_000


class KnowledgePage(BaseModel):
    """A page of the knowledge as GET "" or /versions/{number} answers it (ActiveKnowledge),
    as the MCP data resources page a large value (mcp_contract.data.page): `data` the whole
    of it, or `chunk` its JSON's bytes from `offset`, base64, to be joined in order up to
    `total_bytes`. Each page is of `revision` (the digest of those bytes), named again by
    every later page: one of a revision the knowledge, or what its reader may see, no
    longer has is refused (409), and the reader starts again."""

    kind: Literal["knowledge"]
    revision: str
    total_bytes: int
    offset: int
    next_offset: int | None
    encoding: Literal["json", "base64-json"]
    data: ActiveKnowledge | None = None
    chunk: str | None = None


_PAGE_REFUSED = {
    409: "지식이 그 사이 바뀌었거나 볼 수 있는 범위가 바뀌었습니다. 처음부터 다시 읽으세요.",
    422: "지식의 그 위치는 읽을 수 없습니다.",
}


@router.get("/pages", response_model=KnowledgePage)
def knowledge_pages(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    version: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    revision: Annotated[str, Query(max_length=64)] = "",
) -> JSONResponse:
    """The active knowledge, or the `version` numbered, as its reader may see it, a page
    at a time: what the screen reads, so a large project's reaches it whole."""
    whole = (
        _numbered(project_id, version, principal.sub, projects, knowledge, artifacts)
        if version is not None
        else _active(project_id, principal.sub, projects, knowledge, artifacts)
    )
    try:
        found = page(
            "knowledge",
            whole.model_dump_json().encode(),
            offset,
            revision,
            chunk_bytes=PAGE_BYTES,
        )
    except ApiError as error:
        raise HTTPException(error.status, _PAGE_REFUSED[error.status]) from error
    return JSONResponse(found)


@router.get("/versions")
def list_versions(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> VersionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    versions = sorted(knowledge.list(project_id), key=lambda v: v.version, reverse=True)
    if scope != EVERYTHING:
        versions = [_seen(artifacts, v, scope)[0] for v in versions]
    return VersionList(versions=versions)


@router.get("/versions/{number}")
def knowledge_version(
    project_id: str,
    number: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> ActiveKnowledge:
    """An earlier version as it was published, to look back at; it cannot be edited. The
    screen reads it by /pages?version=, as it reads the active one."""
    return _numbered(project_id, number, principal.sub, projects, knowledge, artifacts)


def _version(knowledge: KnowledgeRepository, project_id: str, number: int) -> KnowledgeVersion:
    version = find_version(knowledge, project_id, number)
    if version is None:
        raise HTTPException(404, "그 버전의 지식이 없습니다.")
    return version


class ChangeSource(BaseModel):
    """A change set a version applied: what it was and where it came from."""

    id: str
    title: str
    origin: str
    author: str


class VersionChanges(BaseModel):
    version: KnowledgeVersion
    # The version it follows; none for the first.
    previous: int | None
    sources: list[ChangeSource]
    reached: list[Reached]


def _changes(request: Request) -> ChangeRepository:
    kept: ChangeRepository = request.app.state.knowledge_changes
    return kept


Changes = Annotated[ChangeRepository, Depends(_changes)]


@router.get("/versions/{number}/changes")
def version_changes(
    project_id: str,
    number: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    changes: Changes,
) -> VersionChanges:
    """What the version changed from the one before it, as its reader may see it."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    version = _version(knowledge, project_id, number)
    # The version it was made from; before that was kept, the one numbered before it.
    earlier = [v for v in knowledge.list(project_id) if v.version < number]
    previous = (
        find_version(knowledge, project_id, version.base_version)
        if version.base_version is not None
        else None
    ) or (max(earlier, key=lambda v: v.version) if earlier else None)
    after = visible(load_snapshot(artifacts, version), scope)
    before = (
        visible(load_snapshot(artifacts, previous), scope)
        if previous
        else after.model_copy(
            update={
                "tables": [],
                "joins": [],
                "code_domains": [],
                "concepts": [],
                "concept_relations": [],
                "relation_types": [],
                "metrics": [],
                "terms": [],
            }
        )
    )
    sources = []
    # A change's title is words of its own: a member kept to part of the data is told
    # what changed in what they see, not what the change was called.
    whole = scope == EVERYTHING
    for part in version.origin.split(",") if whole else []:
        if part.startswith("change:") and (change := changes.get(project_id, part[7:])):
            sources.append(
                ChangeSource(
                    id=change.id, title=change.title, origin=change.origin, author=change.author
                )
            )
    return VersionChanges(
        version=version if whole else _as_seen(version, after),
        previous=previous.version if previous else None,
        sources=sources,
        reached=reached(before, after),
    )


@router.post("/versions/{number}/restore")
def restore_version(
    project_id: str,
    number: int,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> KnowledgeVersion:
    """Go back to an earlier version: published again as the newest, so going back is a
    version too, and going forward again is one more."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    active = knowledge.active(project_id)
    if active is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다.")
    if number == active.version:
        raise HTTPException(409, "이미 지금 버전입니다.")
    earlier = _version(knowledge, project_id, number)
    if earlier.status != "published":
        # A candidate is promoted or discarded by an operator, after its evaluation.
        raise HTTPException(409, "적용된 적 없는 후보 버전은 되돌릴 대상이 아닙니다.")
    restored = load_snapshot(artifacts, earlier).model_copy(
        update={"version": next_version(knowledge, project_id), "created_at": datetime.now(UTC)}
    )
    version = publish_version(
        artifacts,
        knowledge,
        restored,
        origin=f"restore:{number}",
        applied="approved",
        replaces=active.version,
    )
    if version.version != active.version:
        request.app.state.published(project_id, version.version)
    return version


class Recent(BaseModel):
    """What the knowledge gained lately: since the version active `days` ago."""

    since: int | None
    reached: list[Reached]


@router.get("/recent")
def recent_knowledge(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    days: int = 7,
) -> Recent:
    require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    active = knowledge.active(project_id)
    # The versions people had: a candidate never was.
    versions = sorted(
        (v for v in knowledge.list(project_id) if v.status == "published"),
        key=lambda v: v.version,
    )
    if active is None or not versions:
        return Recent(since=None, reached=[])
    cutoff = datetime.now(UTC) - timedelta(days=days)
    # The version people had then; the first analysis is not "new" to anyone.
    before = [v for v in versions if v.created_at <= cutoff] or versions[:1]
    base = before[-1]
    if base.version == active.version:
        return Recent(since=base.version, reached=[])
    found = reached(
        visible(load_snapshot(artifacts, base), scope),
        visible(load_snapshot(artifacts, active), scope),
    )
    shown = {"concept", "relation", "relation_type", "metric", "term"}
    return Recent(
        since=base.version,
        reached=[r for r in found if r.kind in shown and r.how in ("added", "changed")],
    )


class LanguageCount(BaseModel):
    """Of the items with words: how many have a form in the language that fits them, have
    none, and hold a person's form to read again (its base words changed since)."""

    done: int
    missing: int
    review: int


class Translations(BaseModel):
    """The knowledge's languages, its base first, what each but the base holds of the active
    version as the reader sees it, and what the last translation round did."""

    languages: list[str]
    base_language: str
    counts: dict[str, LanguageCount]
    last: TranslationRecord | None


@router.get("/translations")
def translations(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> Translations:
    project, _ = require(projects, project_id, principal.sub, Role.VIEWER)
    version = knowledge.active(project_id)
    if version is None:
        raise HTTPException(404, "아직 적용된 지식이 없습니다.")
    scope = projects.scope_of(project_id, principal.sub)
    _, seen = _seen(artifacts, version, scope)
    found = counts(seen, project.knowledge_languages)
    return Translations(
        languages=list(project.knowledge_languages),
        base_language=seen.base_language,
        counts={lang: LanguageCount(**c) for lang, c in found.items()},
        # The last round is the project's whole: its counts and its error (a model's
        # answer refused may name a column) are of items a member kept to part of the
        # data may not see. Theirs are the counts above, of what they see.
        last=last_record(artifacts, project_id) if scope == EVERYTHING else None,
    )


@router.post("/translations", status_code=202)
def start_translations(
    project_id: str, request: Request, principal: CurrentPrincipal, projects: ProjectRepo
) -> None:
    """Write what the project's other languages miss again (a round that failed, or a model
    that did not answer): an editor's retry; nothing of the sources is read."""
    project, _ = require(projects, project_id, principal.sub, Role.EDITOR)
    # Translations are made in each language it is offered in but the base: "English
    # alone" over a Korean base has one, though it is offered in one language.
    if not set(project.knowledge_languages) - {project.base_language}:
        raise HTTPException(409, "기본 언어 말고는 만들 언어가 없어 번역할 것이 없습니다.")
    if request.app.state.knowledge.active(project_id) is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다.")
    request.app.state.translations(project_id)
