"""The project's active knowledge and its versions: what each version changed and where
it came from, going back to an earlier one, applying or discarding a candidate, and what
is new lately."""

import gzip
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from mcp_contract.api import ApiError
from mcp_contract.data import encoded, page
from pydantic import BaseModel, ConfigDict, StringConstraints

from application.analysis.analysis_store import SourceBusy
from application.analysis.republish import (
    PublicationJob,
    PublicationStartRefused,
    Republish,
    RepublishRefused,
)
from application.artifacts import ArtifactStore
from application.documents.field_dictionaries import backfill_after_promotion
from application.knowledge.change_store import ChangeRepository
from application.knowledge.impact_reading import (
    asked_questions,
    held_back,
    held_message,
    impact_token,
    referenced_questions,
)
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    StaleCandidate,
    VersionConflict,
    discard_version,
    find_version,
    load_snapshot,
    next_version,
    promote_version,
    publish_version,
    unchanged,
)
from application.knowledge.translation import TranslationRecord, last_record
from application.knowledge.views import view_of
from application.projects.access import Role, require, require_whole_data
from core.knowledge.forms import counts
from core.knowledge.impact import Reached, reached
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.value_semantics import annotated
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import rows_stored
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.evaluation_review import ApplyReading, checked_evaluation
from knoria_api.knowledge_read_cache import KnowledgeReadCache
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
    seen = annotated(view_of(artifacts, load_snapshot(artifacts, version), scope))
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


# A page of the knowledge (GET /pages), as the screen and MCP read it: 3 MB of its JSON,
# 4 MB as base64, well under the 6 MB a Lambda answers (lambda_handler.LIMIT); one of 2 MB
# or less is the whole knowledge, inline. The knowledge grows with the warehouse (its
# tables' columns, each in every language): 202 tables in three languages were 6.8 MB.
PAGE_BYTES = 3_000_000


class KnowledgePage(BaseModel):
    """A page of the active knowledge or a version of it, as its reader may see it
    (ActiveKnowledge), as the MCP data resources page a large value (mcp_contract.data.page):
    `data` the whole of it, or `chunk` its JSON's bytes (mcp_contract.data.encoded) from
    `offset`, base64, to be joined in order up to `total_bytes`. Each page is of
    `revision` (the digest of those bytes), named again by every later page: one of a
    revision the knowledge, or what its reader may see, no longer has is refused (409),
    and the reader starts again."""

    kind: Literal["knowledge"]
    revision: str
    total_bytes: int
    offset: int
    next_offset: int | None
    encoding: Literal["json", "base64-json", "base64-gzip-json"]
    data: ActiveKnowledge | None = None
    chunk: str | None = None
    decoded_bytes: int | None = None


_PAGE_REFUSED = {
    409: "지식이 그 사이 바뀌었거나 볼 수 있는 범위가 바뀌었습니다. 처음부터 다시 읽으세요.",
    422: "지식의 그 위치는 읽을 수 없습니다.",
}


@router.get("/pages", response_model=KnowledgePage)
def knowledge_pages(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    version: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    revision: Annotated[str, Query(max_length=64)] = "",
    accept: Annotated[str, Header()] = "",
) -> JSONResponse:
    """The active knowledge, or the `version` numbered (an earlier one, to look back at;
    it cannot be edited), as its reader may see it, a page at a time: the only read of it
    whole, by the screen and by MCP (mcp_contract.data.api_pages), so a large project's
    reaches either whole through CloudFront."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    selected = (
        find_version(knowledge, project_id, version)
        if version is not None
        else knowledge.active(project_id)
    )
    if selected is None:
        raise HTTPException(404, "아직 적용된 지식이 없습니다.")
    scope = projects.scope_of(project_id, principal.sub)
    cache: KnowledgeReadCache = request.app.state.knowledge_read_cache
    identity = fingerprint(
        [
            project_id,
            principal.sub,
            selected.model_dump(mode="json"),
            None if scope.tables is None else sorted(scope.tables),
            sorted(scope.denied_columns),
            sorted(scope.no_star),
            *([rows_stored(scope.rows)] if scope.rows else []),
            *scope.documents_read(),
        ]
    )

    def build() -> bytes:
        shown, snapshot = _seen(artifacts, selected, scope)
        return encoded(ActiveKnowledge(version=shown, snapshot=snapshot).model_dump(mode="json"))

    compressed = accept == "application/vnd.knoria.knowledge.gzip+json"
    if compressed:

        def build_compressed() -> bytes:
            raw = cache.get(identity, build)
            # Keep the decoded length with the compressed bytes. A raw snapshot may
            # exceed the cache budget even when its compressed representation fits.
            return len(raw).to_bytes(8, "big") + gzip.compress(raw, compresslevel=1, mtime=0)

        cached = cache.get(identity + ":gzip-with-size", build_compressed)
        decoded_bytes, content = int.from_bytes(cached[:8], "big"), cached[8:]
    else:
        content = cache.get(identity, build)
        decoded_bytes = len(content)
    require(projects, project_id, principal.sub, Role.VIEWER)
    if projects.scope_of(project_id, principal.sub) != scope:
        raise HTTPException(409, _PAGE_REFUSED[409])
    try:
        found = page(
            "knowledge",
            content,
            offset,
            revision,
            chunk_bytes=PAGE_BYTES,
            inline=not compressed,
        )
        if compressed:
            found["encoding"] = "base64-gzip-json"
            found["decoded_bytes"] = decoded_bytes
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
    active = knowledge.active(project_id)
    # A candidate waiting is read against the knowledge it would replace: what applying it
    # changes. Any other, against the version it was made from; before that was kept, the
    # one numbered before it.
    earlier = [v for v in knowledge.list(project_id) if v.version < number]
    previous = (
        active
        if version.status == "candidate" and active is not None
        else find_version(knowledge, project_id, version.base_version)
        if version.base_version is not None
        else None
    ) or (max(earlier, key=lambda v: v.version) if earlier else None)
    after = view_of(artifacts, load_snapshot(artifacts, version), scope)
    before = (
        view_of(artifacts, load_snapshot(artifacts, previous), scope)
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
    from knoria_api.knowledge_evidence import service as evidence_service

    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    active = knowledge.active(project_id)
    if active is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다.")
    if number == active.version:
        raise HTTPException(409, "이미 지금 버전입니다.")
    earlier = _version(knowledge, project_id, number)
    if earlier.status != "published":
        # A candidate is applied or discarded (promote, discard below), not gone back to.
        raise HTTPException(409, "적용된 적 없는 후보 버전은 되돌릴 대상이 아닙니다.")
    before = load_snapshot(artifacts, earlier)
    restored = before.model_copy(
        update={"version": next_version(knowledge, project_id), "created_at": datetime.now(UTC)}
    )
    # A version naming a source since deleted would bring its tables back with nothing
    # behind them (its data, its connection gone).
    kept = {source.id for source in request.app.state.sources.list(project_id)}
    if any(table.source_id not in kept for table in restored.tables):
        raise HTTPException(
            409,
            "그 버전에는 삭제한 소스의 테이블이 있어 되돌릴 수 없습니다. "
            "소스를 다시 연결해 분석하거나 더 최근 버전을 고르세요.",
        )
    # Its words come back with whose they were then, not with what the version gone back
    # from says of them. One the same as it brings nothing back, and makes no version.
    changed = not unchanged(load_snapshot(artifacts, active), restored)
    version = publish_version(
        artifacts,
        knowledge,
        restored,
        origin=f"restore:{number}",
        applied="approved",
        replaces=active.version,
        evidence=evidence_service(request).kept(earlier, before) if changed else None,
    )
    if version.version != active.version:
        request.app.state.published(project_id, version.version)
    return version


class Decision(BaseModel):
    """Why a candidate is applied or discarded: kept with the version (its decisions)."""

    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def candidate_version(
    knowledge: KnowledgeRepository, project_id: str, number: int
) -> KnowledgeVersion:
    version = _version(knowledge, project_id, number)
    if version.status != "candidate":
        raise HTTPException(409, "검토를 기다리는 후보 버전이 아닙니다.")
    return version


class Promotion(Decision, ApplyReading):
    """A candidate applied on the impact its editor read (knowledge_impact, `candidate`):
    the reading's token, the evaluation of it if one ran, and whether a held answer that
    changes is meant (`acknowledge_unverified`)."""


@router.get("/versions/{number}/republish")
def publication_status(
    project_id: str,
    number: int,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> PublicationJob | None:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    service: Republish = request.app.state.republish
    return service.latest(project_id, number)


@router.post("/versions/{number}/republish", status_code=202)
def republish_candidate(
    project_id: str,
    number: int,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
) -> PublicationJob:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    service: Republish = request.app.state.republish
    try:
        return service.start(
            project_id, number, principal.sub, request.app.state.publication_starter
        )
    except SourceBusy as error:
        raise HTTPException(409, "이 소스의 분석이나 후보 준비가 이미 진행 중입니다.") from error
    except RepublishRefused as error:
        raise HTTPException(409, str(error)) from error
    except PublicationStartRefused as error:
        raise HTTPException(503, str(error)) from error


@router.post("/versions/{number}/promote")
def promote_candidate(
    project_id: str,
    number: int,
    body: Promotion,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
) -> KnowledgeVersion:
    """Apply a candidate: the active version becomes it, recorded with who and why, as an
    operator's promotion is (knoria_ops.py promote); the version it replaces stays, to go
    back to. Only a candidate made from the active version: one made from an earlier
    version lacks what was published since (people's edits among them), and is refused,
    never forced from here; its analysis run again makes one over the active version.

    As a change applied from the screen is, only on the impact its editor read (its
    token), past the evaluation of it, and never breaking or changing a held answer
    (impact_reading.held_back) unless the editor said it is meant."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    candidate = candidate_version(knowledge, project_id, number)
    active = knowledge.active(project_id)
    source_revision = knowledge.source_revision(project_id)
    token = impact_token(
        project_id,
        active.version if active else 0,
        [],
        source_revision=source_revision,
        candidate=number,
    )
    if active is None or body.base_version != active.version or body.impact_token != token:
        raise coded(409, "knowledge.impact_stale", "검토한 후보나 지식 버전이 바뀌었습니다.")
    checked_evaluation(request, project_id, token, body)
    if not body.acknowledge_unverified:
        runner = request.app.state.question_runner
        store = getattr(request.app.state, "evaluations", None)
        asked = asked_questions(
            request.app.state.questions,
            project_id,
            referenced_questions(store.cases(project_id) if store else []),
        )
        found = held_back(
            load_snapshot(artifacts, active),
            load_snapshot(artifacts, candidate),
            asked,
            lambda snapshot: runner.sql_runner(project_id, snapshot),
        )
        if found:
            raise coded(409, "knowledge.held_answers", held_message(found))
    try:
        promoted = promote_version(
            artifacts, knowledge, project_id, number, by=principal.sub, reason=body.reason
        )
    except StaleCandidate as error:
        made = f"v{error.base}에서" if error.base is not None else "기준을 알 수 없이"
        raise HTTPException(
            409,
            f"후보 v{number}은(는) {made} 만들어졌고, 그 뒤 지금 지식 v{error.active}이 "
            "적용되었습니다. 그 사이의 변경이 후보에 없어 적용하지 않습니다. 분석을 다시 "
            "실행해 지금 지식 위에 새 후보를 만들거나 이 후보를 버리세요.",
        ) from error
    except DecisionRefused as error:
        raise HTTPException(409, str(error)) from error
    except VersionConflict as error:
        raise HTTPException(
            409, "그 사이 지식이 바뀌었습니다. 버전 목록을 다시 확인하세요."
        ) from error
    request.app.state.published(project_id, promoted.version)
    backfill_after_promotion(artifacts, promoted, request.app.state.backfill_document_fields)
    return promoted


@router.post("/versions/{number}/discard")
def discard_candidate(
    project_id: str,
    number: int,
    body: Decision,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
) -> KnowledgeVersion:
    """Discard a candidate, recorded with who and why: the active version stays; the
    candidate's files stay, to be looked at, and it is never made active."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    candidate_version(knowledge, project_id, number)
    try:
        return discard_version(knowledge, project_id, number, by=principal.sub, reason=body.reason)
    except DecisionRefused as error:
        raise HTTPException(409, str(error)) from error


class Recent(BaseModel):
    """What the knowledge gained lately: since the version active `days` ago."""

    since: int | None
    reached: list[Reached]


@router.get("/recent")
def recent_knowledge(
    project_id: str,
    request: Request,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    artifacts: Artifacts,
    days: Annotated[int, Query(ge=1, le=366)] = 7,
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
    identity = "recent:" + fingerprint(
        [
            project_id,
            principal.sub,
            base.model_dump(mode="json"),
            active.model_dump(mode="json"),
            None if scope.tables is None else sorted(scope.tables),
            sorted(scope.denied_columns),
            sorted(scope.no_star),
            *([rows_stored(scope.rows)] if scope.rows else []),
            *scope.documents_read(),
        ]
    )
    cache: KnowledgeReadCache = request.app.state.knowledge_read_cache

    def build() -> bytes:
        found = reached(
            view_of(artifacts, load_snapshot(artifacts, base), scope),
            view_of(artifacts, load_snapshot(artifacts, active), scope),
        )
        shown = {"concept", "relation", "relation_type", "metric", "term"}
        return (
            Recent(
                since=base.version,
                reached=[r for r in found if r.kind in shown and r.how in ("added", "changed")],
            )
            .model_dump_json()
            .encode()
        )

    result = cache.get(identity, build)
    require(projects, project_id, principal.sub, Role.VIEWER)
    if projects.scope_of(project_id, principal.sub) != scope:
        raise HTTPException(409, _PAGE_REFUSED[409])
    return Recent.model_validate_json(result)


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
