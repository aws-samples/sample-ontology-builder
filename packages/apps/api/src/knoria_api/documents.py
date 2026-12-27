"""Documents: upload, analyze into the ontology, and see everything the analysis found."""

import logging
import uuid
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, Protocol, cast

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints

from application.analysis.deadlines import START_FAILED
from application.documents.content_snapshot import legacy_content_version
from application.documents.document_queue import queued
from application.documents.document_store import (
    DocumentBusy,
    DocumentFiles,
    DocumentRepository,
    document_prefix,
    load_analysis,
    load_segment,
    original_key,
    outline_key,
    page_key,
)
from application.documents.document_translation import DocumentTranslationRecord
from application.documents.document_translation import counts as translation_counts
from application.documents.document_translation import last_record as last_translation
from application.documents.knowledge_input import capture_basis
from application.knowledge.knowledge_store import KnowledgeRepository
from application.projects.access import Role, require, require_whole_data
from application.projects.document_access import DocumentAccess
from application.projects.repository import ProjectRepository, knowledge_languages
from application.projects.source_context import ContextService
from core.documents.model import Document, DocumentAnalysis, Outline, Segment
from core.query.firewall import EVERYTHING
from knoria_api.auth import CurrentPrincipal
from knoria_api.errors import coded
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.sources import Artifacts

MAX_FILES = 20
URL_TTL_S = 3600
MAX_SEGMENTS_PER_PAGE = 50


def document_access(request: Request) -> DocumentAccess:
    return cast(DocumentAccess, request.app.state.document_access)


Access = Annotated[DocumentAccess, Depends(document_access)]


def permitted_document(
    projects: ProjectRepository,
    project: str,
    user: str,
    documents: DocumentRepository,
    document_id: str,
    access: DocumentAccess,
) -> Document:
    require(projects, project, user, Role.VIEWER)
    document = document_or_404(documents, project, document_id)
    if not access.allows(project, user, document):
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    return document


def source_metadata(document: Document, whole: bool) -> Document:
    # Internal graph-search receipts are not part of a document's public metadata.
    document = document.model_copy(update={"evidence_index": None})
    if whole:
        return document
    return document.model_copy(
        update={
            "summary": "",
            "concepts": {},
            "error": "",
            "failed_batches": {},
            "quality": None,
            "previous_publication": document.previous_publication.model_copy(
                update={"summary": "", "quality": None}
            )
            if document.previous_publication
            else None,
            "source": document.source.model_copy(update={"previous_document_ids": []})
            if document.source
            else None,
        }
    )


# What can be analyzed, by extension; the browser's media type is not trusted.
MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}

FileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]

log = logging.getLogger(__name__)


def media_type_of(name: str) -> str:
    media_type = MEDIA_TYPES.get(PurePosixPath(name).suffix.lower())
    if media_type is None:
        supported = ", ".join(sorted(MEDIA_TYPES))
        raise HTTPException(422, f"분석할 수 없는 형식입니다: {name}. 지원 형식: {supported}")
    return media_type


class DocumentAnalysisStarter(Protocol):
    """The analysis queue (application.documents.document_queue): a document takes a
    ticket, is written waiting with it, and is then queued."""

    def ticket(self) -> int: ...
    def start(self, document: Document) -> None: ...
    def serving(self) -> int: ...


class UploadRequest(BaseModel):
    files: list[FileName] = Field(min_length=1, max_length=MAX_FILES)


class DocumentUpload(BaseModel):
    document: Document
    url: str


class DocumentUploads(BaseModel):
    uploads: list[DocumentUpload]


class DocumentConnection(BaseModel):
    source_id: str
    source_name: str


class ListedDocument(Document):
    # Read-only display metadata; never written back into a document record.
    connection_material: bool = False
    connections: list[DocumentConnection] = Field(default_factory=list)
    # Waiting its turn in the analysis queue: how many documents are before it and it
    # (1: it is next), from its ticket and the one being served; None otherwise.
    queue_position: int | None = None


class DocumentList(BaseModel):
    documents: list[ListedDocument]


class SegmentPage(BaseModel):
    segments: list[Segment]
    total: int


class FileLink(BaseModel):
    url: str
    media_type: str


def _documents(request: Request) -> DocumentRepository:
    kept: DocumentRepository = request.app.state.documents
    return kept


def _files(request: Request) -> DocumentFiles:
    kept: DocumentFiles = request.app.state.document_files
    return kept


def _starter(request: Request) -> DocumentAnalysisStarter:
    kept: DocumentAnalysisStarter = request.app.state.document_starter
    return kept


Documents = Annotated[DocumentRepository, Depends(_documents)]
Files = Annotated[DocumentFiles, Depends(_files)]
Starter = Annotated[DocumentAnalysisStarter, Depends(_starter)]

router = APIRouter(prefix="/projects/{project_id}/documents", tags=["documents"])


def document_or_404(documents: DocumentRepository, project_id: str, document_id: str) -> Document:
    document = documents.get(project_id, document_id)
    if document is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    return document


@router.post("", status_code=201)
def create_uploads(
    project_id: str,
    body: UploadRequest,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
) -> DocumentUploads:
    """One document per file, each with a link to put the file to; `complete` analyzes it."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    uploads = []
    for name in body.files:
        media_type = media_type_of(name)
        now = datetime.now(UTC)
        document = Document(
            id=f"document-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
            project_id=project_id,
            name=PurePosixPath(name).name,
            media_type=media_type,
            uploaded_by=principal.sub,
            uploaded_at=now,
        )
        documents.put(document)
        url = files.upload_url(original_key(document), media_type, URL_TTL_S)
        uploads.append(DocumentUpload(document=document, url=url))
    return DocumentUploads(uploads=uploads)


@router.post("/{document_id}/complete")
def complete_upload(
    request: Request,
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    starter: Starter,
) -> Document:
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    document = document_or_404(documents, project_id, document_id)
    if document.status != "uploaded":
        raise HTTPException(409, "이미 분석을 시작한 문서입니다.")
    stored = files.stat(original_key(document))
    if stored is None:
        raise HTTPException(422, "업로드한 파일이 없습니다. 파일을 먼저 올려 주세요.")
    limit = request.app.state.document_max_bytes
    if stored.size > limit:
        # Not kept: a file too large to analyze would sit in the bucket unread.
        files.delete_prefix(document_prefix(project_id, document_id))
        documents.delete(project_id, document_id)
        raise HTTPException(
            413, f"파일이 너무 큽니다. 최대 {limit // 1024**2}MB까지 올릴 수 있습니다."
        )
    pinned = {"size": stored.size, "file_version": stored.version}
    return _start(
        documents, starter, document.model_copy(update=pinned), request.app.state.knowledge
    )


class Reanalysis(BaseModel):
    # What to look for this time ("표의 각주까지", "계약 조건 위주로"): the reading's
    # rules and the form of what it records stay as they are.
    instructions: str = Field(default="", max_length=2000)


@router.post("/{document_id}/reanalyze")
def reanalyze(
    request: Request,
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    starter: Starter,
    body: Reanalysis | None = None,
) -> Document:
    """Analyze again with the knowledge as it is now, and with what the editor adds to look
    for; the earlier analysis stays viewable."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    document = document_or_404(documents, project_id, document_id)
    if document.source and document.analysis_version is not None:
        raise HTTPException(409, "묶음 문서는 자료 묶음에서 새 버전을 가져와 주세요.")
    if document.status == "processing":
        raise HTTPException(409, "분석 중인 문서입니다.")
    instructions = (body.instructions if body else "").strip()
    document = document.model_copy(update={"instructions": instructions})
    return _start(documents, starter, document, request.app.state.knowledge)


def _start(
    documents: DocumentRepository,
    starter: DocumentAnalysisStarter,
    document: Document,
    knowledge: KnowledgeRepository,
) -> Document:
    # It waits its turn in the analysis queue: documents are analyzed one at a time.
    try:
        basis = capture_basis(knowledge, document.project_id)
        started = queued(document, starter.ticket(), knowledge_basis=basis)
    except Exception:
        log.exception("document analysis could not be queued")
        raise HTTPException(503, "분석을 시작하지 못했습니다. 다시 시도해 주세요.") from None
    try:
        documents.start(started, seen=document.status, expected=document)
    except DocumentBusy as busy:
        raise coded(
            409, DocumentBusy.code, "다른 요청이 이 문서를 방금 분석하기 시작했습니다."
        ) from busy
    try:
        starter.start(started)
    except Exception:
        # Not left processing: it could be neither analyzed again nor deleted.
        log.exception("document analysis failed to start")
        documents.put_if_current(
            started.model_copy(update={"status": "failed", "error": START_FAILED})
        )
        raise
    return source_metadata(documents.get(document.project_id, document.id) or started, True)


@router.get("")
def list_documents(
    request: Request,
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    standalone: bool = False,
    purpose: Literal["inspect", "answer"] = "inspect",
    include_connections: bool = True,
) -> DocumentList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    whole = scope == EVERYTHING
    shown = (
        documents.list(project_id, standalone=True)
        if standalone and purpose == "inspect"
        else getattr(request.app.state, "document_reads", documents).list(
            project_id, standalone=standalone
        )
    )
    access = request.app.state.document_access
    grants = access.grants(project_id) if not whole else {}
    policy = access.policy(project_id, principal.sub, scope=scope, member=True, grants=grants)
    shown = [source_metadata(document, whole) for document in shown if policy.allows(document)]
    if purpose == "answer":
        from application.documents.collection_store import answer_metadata

        # The block records listed once, not read twice a document (that cost 5-14 s).
        blocked = request.app.state.source_knowledge.blocking(project_id)
        shown = [answer_metadata(document, blocked) for document in shown]
    # Clients using only source evidence can skip connection display metadata. An
    # empty authorized list also needs no context scan. Access and publication checks
    # above are always performed, and existing callers keep the complete badges.
    uses: dict[str, dict[str, DocumentConnection]] = {}
    context: ContextService | None = (
        getattr(request.app.state, "source_context", None)
        if shown and whole and include_connections
        else None
    )
    if context is not None:
        names = {source.id: source.name for source in context.sources.list(project_id)}
        shown_ids = {document.id for document in shown}
        for draft in context.records.list(project_id):
            if not draft.confirmed_revision and draft.phase in {"failed", "stale", "cancelled"}:
                continue
            for material in draft.materials:
                if material.document_id in shown_ids and draft.source_id in names:
                    uses.setdefault(material.document_id, {})[draft.source_id] = DocumentConnection(
                        source_id=draft.source_id, source_name=names[draft.source_id]
                    )
    places = queue_positions(request, shown)
    return DocumentList(
        documents=[
            ListedDocument(
                **document.model_dump(),
                connection_material=document.id in uses,
                connections=list(uses.get(document.id, {}).values()),
                queue_position=places.get(document.id),
            )
            for document in shown
        ]
    )


def queue_positions(request: Request, documents: list[Document]) -> dict[str, int]:
    """Each waiting document's place in the analysis queue (1: next), from the ticket
    being served, read once and only when one of `documents` is waiting."""
    waiting = [d for d in documents if d.status == "processing" and d.queue_ticket is not None]
    starter = getattr(request.app.state, "document_starter", None)
    if not waiting or starter is None:
        return {}
    try:
        serving = starter.serving()
    except Exception:
        log.warning("document queue position could not be read")
        return {}
    return {d.id: max(1, (d.queue_ticket or 0) - serving) for d in waiting}


@router.get("/search/meaning")
def search_document_meanings(
    request: Request,
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    query: Annotated[str, Query(min_length=1, max_length=2000)],
    document_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    cursor: Annotated[str, Query(max_length=2000)] = "",
    collection_id: str = "",
) -> dict[str, Any]:
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    try:
        result: dict[str, Any] = request.app.state.document_search.search(
            project_id, query, document_id, limit, cursor, collection_id
        )
    except LookupError as error:
        raise HTTPException(404, "문서를 찾을 수 없습니다.") from error
    except ValueError as error:
        raise HTTPException(
            409, "문서 검색 기준이 바뀌었거나 검색 조건이 유효하지 않습니다."
        ) from error
    # A model call may outlast a scope change.
    require_whole_data(projects, project_id, principal.sub, Role.VIEWER)
    return result


class DocumentLanguageCount(BaseModel):
    """Of the analyzed documents a person sees: how many are ready in the language, and how
    many still miss some of their words in it."""

    done: int
    missing: int


class DocumentTranslations(BaseModel):
    """The project's languages, its base first, what each but the base holds of the
    documents as the reader sees them, and what the last round did."""

    languages: list[str]
    base_language: str
    counts: dict[str, DocumentLanguageCount]
    last: DocumentTranslationRecord | None


@router.get("/translations")
def document_translations(
    request: Request,
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    artifacts: Artifacts,
) -> DocumentTranslations:
    project, _ = require(projects, project_id, principal.sub, Role.VIEWER)
    scope = projects.scope_of(project_id, principal.sub)
    whole = scope == EVERYTHING
    shown = getattr(request.app.state, "document_reads", documents).list(project_id)
    access = request.app.state.document_access
    grants = access.grants(project_id) if not whole else {}
    policy = access.policy(project_id, principal.sub, scope=scope, member=True, grants=grants)
    languages = knowledge_languages(projects, project_id)
    found = translation_counts([d for d in shown if policy.allows(d)], languages)
    return DocumentTranslations(
        languages=list(languages),
        base_language=project.base_language,
        counts={lang: DocumentLanguageCount(**c) for lang, c in found.items()},
        # The last round is the project's whole: a member kept to part of it reads the
        # counts of what they see alone.
        last=last_translation(artifacts, project_id) if whole else None,
    )


@router.post("/translations", status_code=202)
def start_document_translations(
    project_id: str, request: Request, principal: CurrentPrincipal, projects: ProjectRepo
) -> None:
    """Write what the documents miss in the project's other languages again (an editor's
    retry): no document is read again, only its words are written."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    if len(knowledge_languages(projects, project_id)) < 2:
        raise HTTPException(409, "기본 언어 말고는 만들 언어가 없어 번역할 것이 없습니다.")
    # Every analyzed document looked at: words a release added since are missing on
    # documents their records say ready.
    request.app.state.document_translations(project_id, every=True)


@router.get("/{document_id}")
def get_document(
    request: Request,
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    purpose: Literal["inspect", "answer"] = "inspect",
) -> Document:
    reader = request.app.state.document_reads if purpose == "answer" else documents
    document = permitted_document(
        projects,
        project_id,
        principal.sub,
        reader,
        document_id,
        request.app.state.document_access,
    )
    document = source_metadata(document, projects.scope_of(project_id, principal.sub) == EVERYTHING)
    if purpose == "answer":
        from application.documents.collection_store import answer_metadata

        return source_metadata(
            answer_metadata(document, request.app.state.source_knowledge),
            projects.scope_of(project_id, principal.sub) == EVERYTHING,
        )
    return document


@router.get("/{document_id}/file")
def get_file(
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    access: Access,
) -> FileLink:
    document = permitted_document(
        projects, project_id, principal.sub, documents, document_id, access
    )
    return FileLink(
        url=files.view_url(original_key(document), URL_TTL_S, document.file_version),
        media_type=document.media_type,
    )


@router.get("/{document_id}/segments")
def list_segments(
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    access: Access,
    start: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_SEGMENTS_PER_PAGE)] = 20,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> SegmentPage:
    document = permitted_document(
        projects, project_id, principal.sub, documents, document_id, access
    )
    content_version = _content_version(document, files, version)
    total = document.segments
    if version is not None and content_version is not None:
        total = len(
            Outline.model_validate_json(
                files.get_json(outline_key(project_id, document_id, content_version))
            ).items
        )
    end = min(start + limit, total)
    found: list[Segment] = []
    size = 0
    whole = projects.scope_of(project_id, principal.sub) == EVERYTHING
    for index in range(start, end):
        segment = load_segment(files, project_id, document_id, index, content_version)
        if not whole:
            segment = segment.model_copy(update={"analysis": None})
        encoded = len(segment.model_dump_json().encode())
        if encoded > 4_000_000:
            raise HTTPException(413, "이 원문 조각은 조회 크기 상한을 넘었습니다.")
        if found and size + encoded > 2_000_000:
            break
        found.append(segment)
        size += encoded
    return SegmentPage(
        segments=found,
        total=total,
    )


def _content_version(document: Document, files: Files, version: int | None) -> int | None:
    if version is None:
        return document.content_version
    if document.analysis_version is None or version > document.analysis_version:
        raise HTTPException(404, "아직 공개된 분석 버전이 아닙니다.")
    try:
        analysis = load_analysis(files, document.project_id, document.id, version)
    except (KeyError, ClientError) as error:
        raise HTTPException(404, "분석 버전을 찾을 수 없습니다.") from error
    if analysis.content_version is None and (
        version != document.analysis_version or document.content_version is not None
    ):
        try:
            preserved = legacy_content_version(files, document.project_id, document.id, version)
        except ValueError as error:
            raise HTTPException(409, "보관된 원문이 이 분석 버전과 맞지 않습니다.") from error
        if preserved is not None:
            return preserved
        raise HTTPException(409, "이전 분석의 원문 위치가 별도로 보관되지 않았습니다.")
    return analysis.content_version


@router.get("/{document_id}/outline")
def get_outline(
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    access: Access,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> Outline:
    """Every segment in a line: to page through a long document and find its evidence."""
    document = permitted_document(
        projects, project_id, principal.sub, documents, document_id, access
    )
    try:
        return Outline.model_validate_json(
            files.get_json(
                outline_key(project_id, document_id, _content_version(document, files, version))
            )
        )
    except (KeyError, ClientError) as error:
        raise HTTPException(404, "아직 분석 결과가 없습니다.") from error


@router.get("/{document_id}/pages/{index}")
def get_page_image(
    project_id: str,
    document_id: str,
    index: int,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    access: Access,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> FileLink:
    document = permitted_document(
        projects, project_id, principal.sub, documents, document_id, access
    )
    key = page_key(project_id, document_id, index, _content_version(document, files, version))
    if files.stat(key) is None:
        raise HTTPException(404, "이 조각에는 페이지 이미지가 없습니다.")
    return FileLink(url=files.view_url(key, URL_TTL_S), media_type="image/png")


@router.get("/{document_id}/analysis")
def get_analysis(
    request: Request,
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
    version: int | None = None,
    purpose: Literal["inspect", "answer"] = "inspect",
) -> DocumentAnalysis:
    document = permitted_document(
        projects,
        project_id,
        principal.sub,
        documents,
        document_id,
        request.app.state.document_access,
    )
    if purpose == "answer":
        document_or_404(request.app.state.document_reads, project_id, document_id)
        if request.app.state.source_knowledge.blocked(document):
            raise HTTPException(
                409, "과거 추출의 거절 범위를 확인해야 합니다. 원문은 계속 조회할 수 있습니다."
            )
    wanted = version or document.analysis_version
    if version is not None and (
        document.analysis_version is None or version > document.analysis_version
    ):
        raise HTTPException(404, "아직 공개된 분석 버전이 아닙니다.")
    if wanted is None:
        raise HTTPException(404, "아직 분석 결과가 없습니다.")
    try:
        analysis = load_analysis(files, project_id, document_id, wanted)
        if (
            projects.scope_of(project_id, principal.sub) != EVERYTHING
            and analysis.knowledge_version is not None
        ):
            # Legacy analysis prose may incorporate inaccessible DB context. Raw
            # segments and independently grounded graph facts remain available.
            analysis = analysis.model_copy(
                update={
                    "summary": "",
                    # Its words in other languages say what the summary says.
                    "summary_i18n": {},
                    # And the other languages' words of what is withheld here: only a
                    # page's reading (read from the page alone) stays.
                    "document_texts": {
                        id: forms
                        for id, forms in analysis.document_texts.items()
                        if id.startswith("page/")
                    },
                    "entities": [],
                    "relations": [],
                    "statements": [],
                    "class_proposals": [],
                    "relation_proposals": [],
                    "overview": None,
                    "rejected": [],
                }
            )
        # As stored: an agent's citation pins the analysis by its digest (agent_run). One
        # made before its words were prepared says no readiness (texts-backfill writes it).
        return analysis
    except (KeyError, ClientError) as error:
        raise HTTPException(404, f"분석 버전 {wanted}이(가) 없습니다.") from error


@router.delete("/{document_id}", status_code=204)
def delete_document(
    request: Request,
    project_id: str,
    document_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    documents: Documents,
    files: Files,
) -> None:
    """The original, its segments, analyses, pages, search vectors and its graph go, and what
    another document's definitions are computed by of its words (documents_gone)."""
    require_whole_data(projects, project_id, principal.sub, Role.EDITOR)
    document = documents.get(project_id, document_id) or documents.withdrawn(
        project_id, document_id
    )
    if document is None:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    if document.source:
        raise HTTPException(409, "묶음 문서는 자료 묶음의 가져오기 검토에서 제외해 주세요.")
    if document.status == "processing":
        raise HTTPException(409, "분석 중인 문서는 지울 수 없습니다.")
    if request.app.state.source_context.uses_document(project_id, document_id):
        raise HTTPException(409, "연결 설명 자료에서 사용 중인 문서입니다.")
    try:
        document = documents.withdraw(document)
    except DocumentBusy as busy:
        raise coded(
            409,
            DocumentBusy.code,
            "문서가 다른 요청에서 변경되었습니다. 다시 확인한 뒤 삭제하세요.",
        ) from busy
    # Before its files: each version's ledger of its vectors is among them.
    request.app.state.document_search.forget(document)
    request.app.state.source_knowledge.remove(document)
    files.delete_prefix(document_prefix(project_id, document_id))
    if request.app.state.document_graph_loader:
        request.app.state.document_graph_loader(
            project_id, document_id, None, document.analysis_version
        )
    request.app.state.documents_gone(project_id)
    if getattr(request.app.state, "expansion_registry", None) is not None:
        from application.knowledge.expansion_evidence import ExpansionEvidence
        from knoria_api.knowledge_evidence import service as evidence_service

        try:
            ExpansionEvidence(
                request.app.state.expansion_registry, evidence_service(request)
            ).refresh_document(project_id, document_id)
        except Exception:
            # Withdrawal is already committed. The evidence reader independently
            # exposes missing support; a review-index retry must not undo deletion.
            log.exception("document review index refresh failed")
