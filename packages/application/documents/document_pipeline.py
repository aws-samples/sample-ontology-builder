"""Analyze a document into the ontology: prepare, extract (in parallel), publish.

Run by Step Functions (prepare, a map over batches, publish), or inline for local runs
and tests. Grounded source concepts, relations and definitions are published in the
document's own versioned graph without creating approval work. Adopting a project-wide
definition is a separate explicit change; competing source accounts remain separate.
"""

import contextlib
import hashlib
import json
import logging
import math
import os
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal, Protocol, cast

import core.documents.prepare as preparing
from application.analysis.analysis import QueryFactory
from application.artifacts import ArtifactStore
from application.documents.collection_store import InMemoryCollectionRepository, VisibleDocuments
from application.documents.content_snapshot import snapshot_legacy_content
from application.documents.counted_client import Counted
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
    save_analysis,
    save_header_roles,
    save_segment,
)
from application.documents.knowledge_input import input_snapshot, save_input
from application.documents.transcription import (
    SPOKEN,
    TRANSCRIBABLE,
    Transcriber,
    is_recording,
    job_name,
    media_key,
    transcript_key,
)
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from application.projects.repository import STORED_LANGUAGES
from application.projects.source_context_objects import material_key, missing
from application.projects.source_store import SourceRepository
from application.questions import cost_metrics
from core.analysis.athena import QueryResult
from core.bedrock import tokens_of, usd
from core.documents import texts as analysis_words
from core.documents.about import PROMPT_VERSION as ABOUT_PROMPT_VERSION
from core.documents.about import about
from core.documents.bundle_reading import METADATA_ONLY
from core.documents.evidence_index import graph_membership
from core.documents.extract import (
    PROMPT_VERSION,
    Extraction,
    Piece,
    Validated,
    batch_part,
    bedrock_invoke,
    extract_split,
    ontology_context,
)
from core.documents.header_roles import (
    HeaderRoles,
    bedrock_header_roles,
    read_header_roles,
    workbook_candidates,
)
from core.documents.layout import align
from core.documents.lookup import Lookup
from core.documents.model import (
    Box,
    Document,
    DocumentAnalysis,
    DocumentQuality,
    Outline,
    OutlineItem,
    PageAnalysis,
    Segment,
)
from core.documents.overview import PROMPT_VERSION as OVERVIEW_PROMPT_VERSION
from core.documents.overview import Invoke as OverviewInvoke
from core.documents.overview import OverviewDraft, summarize_document
from core.documents.page_text import ReadFn, read_page_text, read_prompt
from core.documents.pages import analyze_page, with_analysis
from core.documents.prepare import (
    Prepared,
    UnsupportedDocument,
    prepare,
    too_many_pages,
)
from core.documents.rdf import document_graph
from core.documents.reading import PROMPT_VERSION as READING_PROMPT_VERSION
from core.documents.reading import SegmentReading, read_segment, structural_page
from core.documents.rendering import (
    MODERN_TYPES,
    OFFICE_TYPES,
    OfficeRender,
    combine_rendering,
    on_rendered_pages,
    page_placer,
)
from core.documents.resolve import resolve
from core.documents.transcript import transcript_type
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.outside_errors import answered
from core.source_context.materials import with_statements
from core.source_context.model import PARSER_VERSION as SCHEMA_PARSER_VERSION
from core.source_context.model import Material, MaterialRef, Purpose
from core.source_context.qualified_fields import (
    TEXT_DICTIONARIES,
    material_parser,
    with_qualified_fields,
)
from core.source_context.workbook import read_workbook
from core.untrusted import BLOCK
from core.validation_errors import error_text
from core.web.structured import CODE_TIERS, read_structured

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)

# A batch is what one extraction call reads: whole segments, up to this much text. A dense
# Korean batch is answered with 3.6 to 4.5 tokens a character of its text (Sonnet 5.5:
# 3.2k characters, 14k tokens in 105 s; 6.3k, 23k in 161 s; 12.6k, 45k in 311 s), so 6k
# is answered in about 3 minutes, within the output ceiling
# (core.bedrock.LONG_OUTPUT_TOKENS); a batch that says more is extracted in halves
# (extract.extract_split). A 14k batch was cut at its 16k.
BATCH_CHARS = 6_000
BATCH_SEGMENTS = 8
# A document's pages read at once, each its own call (its text from its image, then the
# page as a whole: ReadPages and AnalyzePages, app-stack.ts): documents are analyzed one
# at a time (document_queue), so this is all the model is asked for documents at once.
# 30, as the reference IDP pipeline's per-segment map. Each call reserves its input and
# its maxTokens from the model's tokens-a-minute quota as it starts (core.bedrock), so
# the page reading's ceiling is pages.PAGE_OUTPUT_TOKENS, not LONG_OUTPUT_TOKENS.
PAGE_WORKERS = 30
# A local run asks after a recording's transcript this often (the state machine waits its own).
TRANSCRIPTION_POLL_S = 5.0
TRANSCRIPTION_MOST_S = 2 * 3600.0
# What a publish keeps of its invocation past its document's worked examples (statement_examples):
# its words in the project's other languages, its search records and its graph are still to come.
PUBLISH_RESERVE_S = 420.0
# The OCR image the worker's pages are read with (the stack stamps its sources' digest):
# a page read by another is read again.
OCR_READER = os.environ.get("KNORIA_OCR_READER", "")


OcrFn = Callable[[str], list[tuple[Box, str]]]


class GraphLoader(Protocol):
    def __call__(
        self, project_id: str, document_id: str, key: str | None, version: int | None = None
    ) -> None:
        """Load the document's graph of analysis `version` from `key` into the graph
        store, replacing the versions before; `key` None drops the document's graphs."""


def batches(segments: list[Segment]) -> list[list[int]]:
    """The batches the extraction reads, in the segments' order: a segment with no page
    image alone (it is read and extracted in one call, core.documents.reading), the
    others together up to BATCH_CHARS and BATCH_SEGMENTS (each page read first)."""
    found: list[list[int]] = []
    current: list[int] = []
    size = 0
    for segment in segments:
        if not segment.text.strip():
            continue
        if segment.image_key is None:
            if current:
                found.append(current)
                current, size = [], 0
            found.append([segment.index])
            continue
        if current and (size + len(segment.text) > BATCH_CHARS or len(current) >= BATCH_SEGMENTS):
            found.append(current)
            current, size = [], 0
        current.append(segment.index)
        size += len(segment.text)
    if current:
        found.append(current)
    return found


def reading_notes(segments: list[Segment]) -> list[str]:
    """What the document's quality says once, as information: what was read as it is
    meant to be, and so is no reason for it to be partial. A Markdown file's pictures not
    uploaded with it were read by their alt text, as the page reading was told; a page of
    front matter alone (core.documents.bundle_reading) was read as that metadata."""
    notes = []
    if any(s.document_context.get("source_format") == METADATA_ONLY for s in segments):
        notes.append("본문 없이 머리말(메타데이터)만 있는 페이지라 그 정보만 반영했습니다.")
    missing = {image.src for segment in segments for image in segment.referenced_images}
    if missing:
        notes.append(f"이미지 {len(missing)}개는 함께 올라오지 않아 alt 텍스트만 반영했습니다.")
    return notes


def _work_prefix(document: Document, version: int) -> str:
    return f"{document_prefix(document.project_id, document.id)}/work/v{version:04d}"


def _part_key(document: Document, version: int, number: int) -> str:
    return f"{_work_prefix(document, version)}/{number:04d}.json"


def _material_key(document: Document, version: int) -> str:
    return f"{_work_prefix(document, version)}/source-context.json"


def _schema_segments_key(document: Document, version: int) -> str:
    return f"{_work_prefix(document, version)}/schema-segments.json"


def _read_overview_key(document: Document, version: int) -> str:
    """Beside the parts: the overview a one-segment document's reading wrote."""
    return f"{_work_prefix(document, version)}/overview-read.json"


def _pages_at_once(event: dict[str, Any]) -> int:
    """How many of the document's pages are read at once: what its turn was given (the
    queue's share of the stage's model calls, document_queue.pages_at_once)."""
    asked = event.get("request", {}).get("pages_at_once")
    return asked if type(asked) is int and 1 <= asked <= PAGE_WORKERS else PAGE_WORKERS


def _failed_key(part_key: str) -> str:
    """Beside a batch's part: why its extraction failed (extract_failed)."""
    return part_key.removesuffix(".json") + ".failed.json"


def graph_key(document: Document, version: int) -> str:
    return f"{document_prefix(document.project_id, document.id)}/analysis/v{version:04d}.ttl"


@dataclass
class DocumentPipeline:
    documents: DocumentRepository
    files: DocumentFiles
    # The knowledge's artifacts, to read the admission snapshot and the review baseline.
    artifacts: ArtifactStore
    knowledge: KnowledgeRepository
    model_id: str
    read_fn: ReadFn | None = None
    invoke: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Reads a workbook's header rows (core.documents.header_roles), the pipeline's model
    # on its counted client by default.
    header_invoke: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    graph_loader: GraphLoader | None = None
    # Reads a whole page (its image, when there is one) into a summary and its figures.
    page_fn: Callable[[Segment, bytes | None], PageAnalysis] | None = None
    # Finds the lines on a page image (by its key); without it a scan has no boxes.
    ocr_fn: OcrFn | None = None
    # Where the knowledge's tables live, to look a document's names up in them.
    sources: SourceRepository | None = None
    # Where the knowledge's tables are queried, and the model client its pages and batches
    # are read with, as the app assembles them (adapters.warehouse.analysis source_query,
    # adapters.models.document_pipeline document_client and read_with_bedrock).
    query_factory: QueryFactory = field(kw_only=True)
    model_client: Callable[[], Any] = field(kw_only=True)
    # The project's knowledge languages, its base first: what pages and batches are read
    # into (knowledge_languages), its graph's words tagged so.
    languages: Callable[[str], tuple[str, ...]] = lambda _: STORED_LANGUAGES
    material_purpose: Callable[[str, str], str] = lambda _project, _document: ""
    on_ready: Callable[[str, str], None] | None = None
    expansion: Any = None
    source_knowledge: Any = None
    summary_invoke: OverviewInvoke | None = None
    render_office: Callable[[Document, int], OfficeRender] | None = None
    # Speech to text for a recording (application.documents.transcription), and whether a
    # project has it on (Project.transcribe_media, on unless its owner turns it off).
    transcriber: Transcriber | None = None
    transcribe_media: Callable[[str], bool] = lambda _project: True
    # Puts the version's search vectors; what the record is to say of their index.
    index_document: Callable[[Document, DocumentAnalysis, list[Segment]], str] | None = None
    # Deletes the vectors of the versions before the one published (DocumentSearch.retire).
    retire_index: Callable[[Document, int], int] | None = None
    # Makes a version's search records the current ones (DocumentSearch.promote), just
    # before it is published: on an index searching by `current` it is found from then.
    promote_index: Callable[[Document, int], int] | None = None
    # The stage's model calls at once, shared by the documents running
    # (document_queue.ModelCalls): what width each wave of a document's pages gets.
    calls: Any = None
    # Reads a text segment (no page image) and extracts it in one call, and, `whole`, its
    # document's overview (core.documents.reading.read_segment, the model's by default).
    read_text: Callable[[Segment, dict[str, Any], bool], SegmentReading] | None = None
    # The model a web page's tier is read by, when not the pipeline's (model_id): its
    # tier is the document's source.reading (core.web.tiers, docs/engineering/web-sources.md).
    # Tiers C and D are read by code (core.web.structured), no model.
    tier_models: dict[str, str] = field(default_factory=dict)
    # The model saying what a document read by code is about, in the project's language
    # (core.documents.about): its summary. Empty: its own first lines are.
    about_model: str = ""
    # The knowledge items a document entity's names find (KnowledgeSearch.lookup): its
    # links to the knowledge are judged among them (application.documents.entity_links).
    # None: no links are made.
    knowledge_lookup: Any = None
    # Starts a published document's linking apart from its publish (the worker's
    # `link_document`); None: not started.
    start_linking: Callable[[str, str], None] | None = None
    # What each collection import's documents have cost (application.documents.
    # import_spend): added to as each call returns, read as each document's turn begins.
    spend: Any = None
    # Writes the analysis's words in the project's other languages as it is published
    # (application.knowledge.display_texts, the knowledge's translator); None: none
    # written, those languages `preparing` (core.documents.texts).
    texts: Any = None

    document_calculations: bool = True
    # Reads what each rule of the document bears on (statement_bearings), and its calculations
    # with it, in an invocation of its own where `start_bearings` starts one (the worker's
    # `document_bearings`): a long document's publish has no time left for it. None: at the
    # end of the publish.
    document_bearings: bool = True
    start_bearings: Callable[[str, str], None] | None = None
    # Starts the registration of a published document's definitions in an invocation of its
    # own (the worker's `register_document`), where its publish has no time left to read
    # them in: (project, document, analysis version). None: they stay as they were.
    start_registering: Callable[[str, str, int], None] | None = None

    @property
    def _shown(self) -> VisibleDocuments:
        """The documents as the project's people see them, which is what a definition is read
        with: a page that a later import of its collection replaced or left out is among
        `documents` still, analyzed, and says nothing any more."""
        collections = getattr(self.source_knowledge, "collections", None)
        return VisibleDocuments(self.documents, collections or InMemoryCollectionRepository())

    def _base(self, project_id: str) -> str:
        return self.languages(project_id)[0]

    def _tier(self, document: Document) -> str:
        return document.source.reading if document.source else ""

    def _by_code(self, document: Document) -> bool:
        return self._tier(document) in CODE_TIERS

    def _model_for(self, document: Document) -> str:
        return self.tier_models.get(self._tier(document), self.model_id)

    def _counted(self, document: Document) -> Any:
        """The model client for the document's calls, each call's cost said as the other
        paths say theirs (ModelUsd) and added to its import's spend (its budget's)."""
        return Counted(
            self.model_client(), lambda response, model: self._spent(document, response, model)
        )

    def _spent(self, document: Document, response: dict[str, Any], model: str) -> None:
        tokens = tokens_of(response.get("usage", {}))
        cost_metrics.spent(tokens, model, "documents")
        if self.spend is not None and document.source is not None:
            dollars = usd(tokens, model)
            if dollars:
                # The import reading it now (its budget's), else the one it came by.
                spent_on = document.spend_import or document.source.import_id
                self.spend.add(document.project_id, spent_on, dollars)

    def _document(self, event: dict[str, Any]) -> Document:
        document = self.documents.get(event["project_id"], event["document_id"])
        if document is None:
            raise LookupError(f"document {event['document_id']} not found")
        token = event.get("request", {}).get("started_at")
        if token is not None and document.started_at != datetime.fromisoformat(token):
            raise DocumentBusy(document.id)
        if event.get("version") and document.processing_version not in {0, event["version"]}:
            raise DocumentBusy(document.id)
        return document

    def _save(self, document: Document) -> None:
        if not self.documents.put_if_current(document):
            raise DocumentBusy(document.id)

    def _previous_content(self, document: Document) -> dict[str, Any]:
        previous = document.previous_publication
        if previous is None or previous.analysis_version != document.analysis_version:
            return {}
        return {
            "content_version": previous.content_version,
            "quality": previous.quality.model_copy(deep=True) if previous.quality else None,
            "summary": previous.summary,
            "segments": previous.segments,
        }

    def _snapshot(self, project_id: str) -> KnowledgeSnapshot | None:
        active = self.knowledge.active(project_id)
        return load_snapshot(self.artifacts, active) if active else None

    def transcribe(self, event: dict[str, Any]) -> dict[str, Any]:
        """A recording's speech as text, before it is prepared: begun, or asked after, until
        {"done": True} (the state machine waits between asks). Anything else is done at once."""
        document = self._document(event)
        if not is_recording(document):
            return {"done": True}
        if not self.transcribe_media(document.project_id):
            raise UnsupportedDocument(
                "[document.transcription_off] 이 프로젝트는 음성·영상 받아쓰기를 끄고 "
                "있습니다. 프로젝트 설정에서 켜면 분석합니다."
            )
        if self.transcriber is None:
            raise UnsupportedDocument(
                "[document.no_transcriber] 이 환경에서는 음성·영상을 받아쓸 수 없습니다."
            )
        if document.media_type not in TRANSCRIBABLE:
            raise UnsupportedDocument(
                "[document.not_transcribable] 이 형식의 녹음은 받아쓸 수 없습니다. "
                "MP4, MP3, WAV, M4A, FLAC, WebM으로 올려 주세요."
            )
        output, media, job = transcript_key(document), media_key(document), job_name(document)
        if self.files.stat(output) is not None:
            return {"done": True}  # this file's transcript is in: not asked again
        found = self.transcriber.status(job)
        if found.state == "absent":
            self.transcriber.start(
                job,
                original=original_key(document),
                version=document.file_version,
                media=media,
                media_format=TRANSCRIBABLE[document.media_type][1],
                output=output,
                languages=tuple(
                    dict.fromkeys(
                        SPOKEN[language]
                        for language in self.languages(document.project_id)
                        if language in SPOKEN
                    )
                )
                or (SPOKEN["ko"],),
            )
            return {"done": False}
        if found.state == "running":
            return {"done": False}
        self.transcriber.forget(job, media)
        if found.state == "failed" or self.files.stat(output) is None:
            raise UnsupportedDocument(
                f"[document.transcription_failed] 받아쓰기를 하지 못했습니다: {found.reason[:200]}"
            )
        return {"done": True}

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        document = self._document(event)
        same_attempt = (
            document.status == "processing"
            and document.processing_version > (document.analysis_version or 0)
            and document.processing_started_at == document.started_at
        )
        if not same_attempt or document.knowledge_basis is None:
            raise ValueError("접수 시 고정한 입력 지식이 없습니다. 문서 분석을 새로 시작하세요.")
        version = document.processing_version
        recording = is_recording(document)
        # A recording is read as its transcript (transcribe): never the recording itself.
        original = (
            self.files.read(transcript_key(document))
            if recording
            else self.files.read(original_key(document), document.file_version)
        )
        purpose = self.material_purpose(document.project_id, document.id)
        prior = (
            document.previous_publication
            if same_attempt and document.previous_publication is not None
            else document.publication()
        )
        document = document.model_copy(
            update={
                "processing_version": version,
                "processing_started_at": document.started_at,
                "previous_publication": prior,
            }
        )
        self._save(document)

        def image_sink(index: int, image: bytes) -> str:
            self._document(event)
            key = page_key(document.project_id, document.id, index, version)
            self.files.write(key, image, "image/png")
            return key

        rendered = None
        rendering_issue = ""
        native = original
        media_type = (recording and transcript_type(document.media_type)) or document.media_type
        suffix = OFFICE_TYPES.get(media_type)
        if suffix and self.render_office:
            visual = suffix != ".xlsx"
            if not visual:
                from core.documents.archive import office_archive

                with office_archive(original) as archive:
                    visual = any(
                        name.startswith(("xl/drawings/", "xl/charts/"))
                        for name in archive.namelist()
                    )
            if visual:
                try:
                    rendered = self.render_office(document, version)
                    if suffix in MODERN_TYPES:
                        if (
                            rendered.native is None
                            or rendered.native_media_type != MODERN_TYPES[suffix][0]
                        ):
                            raise UnsupportedDocument("Office 원문 구조를 변환하지 못했습니다.")
                        native, media_type = rendered.native, rendered.native_media_type
                except Exception as error:
                    if suffix in MODERN_TYPES:
                        raise UnsupportedDocument(
                            "이 Office 문서의 변환을 완료하지 못했습니다."
                        ) from error
                    rendering_issue = f"페이지 렌더링을 완료하지 못했습니다: {type(error).__name__}"
        elif suffix in MODERN_TYPES:
            raise UnsupportedDocument("이 Office 형식에는 문서 변환기가 필요합니다.")
        elif suffix in {".docx", ".pptx"}:
            rendering_issue = "페이지 렌더링이 준비되지 않아 원본 구조와 삽입 이미지를 읽었습니다."
        prepared: Prepared
        material = None
        schema_segments: list[int] = []
        # A workbook's header rows, read once for this version and kept beside its analysis:
        # every reader of its tables reads the same headers (header_roles).
        headers = HeaderRoles()
        if media_type.endswith("spreadsheetml.sheet"):
            headers = read_header_roles(
                workbook_candidates(native),
                self.header_invoke or bedrock_header_roles(self._counted(document), self.model_id),
            )
            save_header_roles(self.files, document.project_id, document.id, version, headers)
        if purpose:
            ref = MaterialRef(
                document_id=document.id,
                purpose=cast(Purpose, purpose),
                parser_version=material_parser(media_type),
                analysis_version=version,
                file_version=document.file_version,
                sha256=hashlib.sha256(original).hexdigest(),
                name=document.name,
            )
            if purpose == "schema" or media_type.endswith("spreadsheetml.sheet"):
                material, workbook = read_workbook(
                    native, ref, include_references=purpose != "schema", headers=headers
                )
                prepared = workbook
                schema_segments = workbook.schema_segments
            else:
                material = Material(ref=ref)
                prepared = prepare(document.name, media_type, native, image_sink=image_sink)
                if media_type in TEXT_DICTIONARIES:
                    material = with_qualified_fields(material, prepared)
        else:
            from core.documents.bundle_reading import read_bundle_document

            bundle_reading = (
                read_bundle_document(media_type, native, document.source.path)
                if document.source
                else None
            )
            prepared = (
                bundle_reading
                if bundle_reading is not None
                else prepare(document.name, media_type, native, image_sink=image_sink)
            )
        if document.source:
            # A collection's file is read in its context: where it was in its folder, what
            # kind of file it is read as, and its own metadata (its front matter, a
            # manifest's columns), each as given, none of it with a meaning of its own.
            # Pictures it refers to are its segments' referenced_images, a note as for any
            # Markdown file, not an issue.
            context = document.source
            for part in prepared.segments:
                part.title = f"{context.title} · {part.title}"
                part.document_context = {
                    **part.document_context,
                    "path": context.path,
                    "document_type": context.document_type,
                    **{f"metadata.{k}": v for k, v in context.metadata.items()},
                }
        if rendered is not None:
            native_first = media_type.endswith("spreadsheetml.sheet")
            page_offset = (
                len([segment for segment in prepared.segments if segment.text.strip()])
                if native_first
                else 0
            )
            rendered_pages = prepare(
                document.name,
                "application/pdf",
                rendered.pdf,
                image_sink=lambda index, data: image_sink(page_offset + index, data),
            )
            prepared, mapping = combine_rendering(
                prepared,
                rendered_pages,
                native_first=native_first,
                converted=native is not original,
            )
            schema_segments = [mapping[index] for index in schema_segments if index in mapping]
            if material is not None:
                for claim in material.claims:
                    claim.citation = claim.citation.model_copy(
                        update={"segment": mapping[claim.citation.segment]}
                    )
        if rendering_issue and prepared.segments:
            prepared.segments[0].issues.append(rendering_issue)
        if document.instructions:
            # The editor's words for this analysis, with every segment it reads.
            for part in prepared.segments:
                part.document_context = {
                    **part.document_context,
                    "reader_instructions": document.instructions,
                }
        if material is not None:
            self.files.put_json(_material_key(document, version), material.model_dump_json())
        from core.project_graph.model import CLASSIFICATION
        from core.project_graph.structure import structured_segments

        typed_segments = set(schema_segments) | structured_segments(prepared.segments, headers)
        self.files.put_json(
            _schema_segments_key(document, version), json.dumps(sorted(typed_segments))
        )
        self.files.put_json(
            f"{document_prefix(document.project_id, document.id)}/structure-v{version}.json",
            json.dumps(
                {
                    "classification_version": CLASSIFICATION,
                    "typed_segments": sorted(typed_segments),
                    "model_segments": [
                        s.index for s in prepared.segments if s.index not in typed_segments
                    ],
                }
            ),
        )
        # What a page's text is read of and by: kept while both are the same.
        reader = "|".join(
            [
                hashlib.sha256(original).hexdigest()[:16],
                self._model_for(document) + ("|code" if self._by_code(document) else ""),
                hashlib.sha256((read_prompt() + BLOCK["text"]).encode()).hexdigest()[:12],
                OCR_READER,
                rendered.reader if rendered is not None else "native-office-2",
            ]
        )
        segments = list(prepared.segments)
        if len(segments) > preparing.MAX_PAGES:
            raise too_many_pages(len(segments))
        for index, image in prepared.images.items():
            key = page_key(document.project_id, document.id, index, version)
            self.files.write(key, image, "image/png")
            segments[index] = segments[index].model_copy(update={"image_key": key})
        unread = set(prepared.unread)
        for segment in segments:
            if segment.index in unread:
                kept = self._segment(document, segment.index)
                if kept is not None and not kept.unread and kept.text:
                    if kept.read_by == reader:
                        source_text = (
                            kept.source_text if kept.source_text is not None else kept.text
                        )
                        save_segment(
                            self.files,
                            document.project_id,
                            document.id,
                            kept.model_copy(
                                update={
                                    "image_key": segment.image_key,
                                    "text": source_text,
                                    "source_text": source_text,
                                    "analysis": None,
                                    "generated": [],
                                }
                            ),
                            version,
                        )
                        unread.discard(segment.index)
                        continue  # read of this file by this reader: kept
                    same_file = kept.read_by.split("|")[0] == reader.split("|")[0]
                    said = {
                        "document": document.id,
                        "page": segment.index,
                        "reason": "reader_changed" if same_file else "file_changed",
                    }
                    log.info("document.page_reread %s", json.dumps(said))
                segment = segment.model_copy(update={"unread": True})
            if segment.source_text is None:
                segment = segment.model_copy(update={"source_text": segment.text})
            save_segment(self.files, document.project_id, document.id, segment, version)
        self._save(
            document.model_copy(
                update={
                    "content_version": version,
                    "processing_version": version,
                    "processing_started_at": document.started_at,
                    "segments": len(segments),
                    "quality": None,
                }
            )
        )
        return {
            "project_id": document.project_id,
            "document_id": document.id,
            "version": version,
            "unread": sorted(unread),
            "segments": len(segments),
            "reader": reader,
            "pages_at_once": _pages_at_once(event),
        }

    def _segment(self, document: Document, index: int) -> Segment | None:
        try:
            return load_segment(
                self.files, document.project_id, document.id, index, document.content_version
            )
        except Exception as error:
            if isinstance(error, KeyError | FileNotFoundError) or answered(error):
                return None
            raise

    def read_page(self, event: dict[str, Any]) -> dict[str, Any]:
        """One page without a text layer, its words read by the vision model where OCR
        found its lines, the two paired line by line. A page read already is not read
        again: asked twice, or a run cut short and asked again, goes on from there."""
        document = self._document(event)
        segment = load_segment(
            self.files, document.project_id, document.id, event["index"], document.content_version
        )
        if not segment.unread:
            return {"index": segment.index, "read": False}
        # The document's own model and metered client, as its other calls are: what the
        # reading costs is its import's and the stage's to count (read_fn: a test's).
        read = self.read_fn or (
            lambda png, reference: read_page_text(
                png, reference, self._counted(document).converse, self._model_for(document)
            )
        )
        detected = self.ocr_fn(segment.image_key or "") if self.ocr_fn else []
        image = self.files.read(segment.image_key) if segment.image_key else b""
        text = read(image, "\n".join(line for _, line in detected))
        done = segment.model_copy(
            update={
                "text": text,
                "source_text": text,
                "origin": "ocr" if detected else "vision",
                "blocks": align(text, detected),
                "unread": False,
                "read_by": event["reader"],
            }
        )
        save_segment(self.files, document.project_id, document.id, done, document.content_version)
        return {"index": segment.index, "read": True}

    def batches(self, event: dict[str, Any]) -> dict[str, Any]:
        """Its segments, every page read, cut into the batches the extraction reads, and
        the pages to read as a whole before it (each its own call, many at once)."""
        document = self._document(event)
        segments = [
            load_segment(self.files, document.project_id, document.id, i, document.content_version)
            for i in range(event["segments"])
        ]
        self._save(
            document.model_copy(
                update={"stage": "extract", "segments": len(segments), "extracted": 0}
            )
        )
        cut = batches(segments)
        schema = self._schema_segments(document, event["version"])
        imaged = {s.index for s in segments if s.image_key is not None}
        return {
            "project_id": document.project_id,
            "document_id": document.id,
            "version": event["version"],
            "batches": [{"number": n, "segments": b} for n, b in enumerate(cut, start=1)],
            # A page image is read as a page first; a text segment in its one call.
            "pages": [i for b in cut for i in b if i not in schema and i in imaged],
            "pages_at_once": _pages_at_once(event),
        }

    def _schema_segments(self, document: Document, version: int) -> set[int]:
        """The segments of a schema material read from its rows (exact, typed evidence):
        no page or extraction call reads them."""
        # prepare writes it for every analysis (the typed segments, schema rows among them).
        return set(json.loads(self.files.get_json(_schema_segments_key(document, version))))

    def wave(self, event: dict[str, Any]) -> dict[str, Any]:
        """The next wave of a document's pages or batches (`items` from `cursor`): as
        many at once as the stage's shared model calls give it now (ModelCalls.reserve,
        at least its turn's floor, pages_at_once), and twice that many items, so a
        document left alone widens at its next wave and one among others narrows."""
        self._document(event)
        items = event["items"]
        floor = _pages_at_once(event)
        width = self.calls.reserve(event["document_id"], floor) if self.calls else floor
        width = max(1, min(width, PAGE_WORKERS))
        at = event.get("cursor", 0)
        wave = items[at : at + 2 * width]
        return {
            "items": wave,
            "width": width,
            "cursor": at + len(wave),
            "done": at + len(wave) >= len(items),
        }

    def analyze_page(self, event: dict[str, Any]) -> dict[str, Any]:
        """One page read as a whole (its pictures included), before its batch is
        extracted: the state machine's AnalyzePages, many at once. A page read already is
        not read again (asked twice, or a run cut short and asked again)."""
        document = self._document(event)
        segment = load_segment(
            self.files, document.project_id, document.id, event["index"], document.content_version
        )
        if segment.analysis is not None or not segment.text.strip():
            return {"index": segment.index, "read": False}
        self._read_pages(document, [segment])
        return {"index": segment.index, "read": True}

    def extract(self, event: dict[str, Any]) -> dict[str, Any]:
        document = self._document(event)
        schema_segments = self._schema_segments(document, event["version"])
        reference_segments = [i for i in event["segments"] if i not in schema_segments]
        if not reference_segments:
            # Schema rows already carry exact, typed evidence. No page/model extraction.
            empty = Validated()
            self.files.put_json(
                _part_key(document, event["version"], event["number"]), empty.model_dump_json()
            )
            self.documents.add_extracted(
                document.project_id,
                document.id,
                len(event["segments"]),
                event["number"],
                expected=document,
            )
            return {"number": event["number"], "entities": 0}
        snapshot = input_snapshot(self.knowledge, self.artifacts, document)
        segments = [
            load_segment(self.files, document.project_id, document.id, i, document.content_version)
            for i in reference_segments
        ]
        if len(segments) == 1 and segments[0].image_key is None:
            pieces = self._read_text(document, event["version"], segments[0], snapshot)
            segments = [
                load_segment(
                    self.files, document.project_id, document.id, i, document.content_version
                )
                for i in reference_segments
            ]
        else:
            segments = self._read_pages(document, segments)
            invoke = self.invoke or bedrock_invoke(
                self._counted(document), self.model_id, self._base(document.project_id)
            )
            pieces = extract_split(segments, ontology_context(snapshot), invoke)
        part = batch_part(
            pieces,
            segments,
            {c.name for c in snapshot.concepts} if snapshot else set(),
            {r.name for r in snapshot.relation_types} if snapshot else set(),
            event["number"],
        )
        self.files.put_json(
            _part_key(document, event["version"], event["number"]), part.model_dump_json()
        )
        self.documents.add_extracted(
            document.project_id,
            document.id,
            len(event["segments"]),
            event["number"],
            expected=document,
        )
        return {"number": event["number"], "entities": len(part.entities)}

    def extract_failed(self, event: dict[str, Any]) -> dict[str, Any]:
        """A batch whose extraction crashed (the state machine's Map caught it): written
        as extracting nothing, with why beside it, so the document is published from the
        other batches and says which failed."""
        document = self._document(event)
        caught = event.get("error") or {}
        why = f"{caught.get('Error', '')}: {str(caught.get('Cause', ''))[:400]}".strip(": ")
        empty = Validated()
        key = _part_key(document, event["version"], event["number"])
        self.files.put_json(key, empty.model_dump_json())
        self.files.put_json(_failed_key(key), json.dumps({"error": why}, ensure_ascii=False))
        return {"number": event["number"], "entities": 0, "failed": why}

    def _read_text(
        self,
        document: Document,
        version: int,
        segment: Segment,
        snapshot: KnowledgeSnapshot | None,
    ) -> list[Piece]:
        """A segment with no page image, read and extracted in one call (and, the
        document's only segment, its overview with it, kept for its publish). One of
        front matter alone is read by code: no model call."""
        if segment.document_context.get("source_format") == METADATA_ONLY:
            page = structural_page(segment)
            reading = SegmentReading(
                page=page, pieces=[([segment], Extraction(summary=page.summary))]
            )
        elif self._by_code(document):
            page, extraction = read_structured(
                segment, document.source.title if document.source else ""
            )
            reading = SegmentReading(page=page, pieces=[([segment], extraction)])
        else:
            whole = document.segments == 1
            model = self._model_for(document)
            read = self.read_text or (
                lambda s, context, whole: read_segment(
                    s,
                    context,
                    self._counted(document).converse,
                    model,
                    whole,
                    self._base(document.project_id),
                )
            )
            reading = read(segment, ontology_context(snapshot), whole)
        if reading.overview is not None:
            self.files.put_json(
                _read_overview_key(document, version), reading.overview.model_dump_json()
            )
        save_segment(
            self.files,
            document.project_id,
            document.id,
            with_analysis(segment, reading.page),
            document.content_version,
        )
        return reading.pieces

    def _read_pages(self, document: Document, segments: list[Segment]) -> list[Segment]:
        """Each page read as a whole, its pictures included; kept with the segment."""
        read = self.page_fn or (
            lambda segment, image: analyze_page(
                segment,
                image,
                self._counted(document).converse,
                self.model_id,
                self._base(document.project_id),
            )
        )

        def one(segment: Segment) -> Segment:
            if segment.analysis is not None:
                return segment  # a retried batch
            image = self.files.read(segment.image_key) if segment.image_key else None
            analyzed = with_analysis(segment, read(segment, image))
            save_segment(
                self.files, document.project_id, document.id, analyzed, document.content_version
            )
            return analyzed

        with ThreadPoolExecutor(max_workers=BATCH_SEGMENTS) as pool:
            return list(pool.map(one, segments))

    def _read_overview(self, document: Document, version: int) -> list[OverviewDraft] | None:
        """The overview a one-segment document's reading wrote, or None to ask for one;
        [] for one read by code alone (front matter, a web page of a structured tier): its
        overview is its reading."""
        if self._by_code(document):
            return []
        if document.segments == 1:
            try:
                kept = self.files.get_json(_read_overview_key(document, version))
                return [OverviewDraft.model_validate_json(kept)]
            except Exception as error:
                if not missing(error):
                    raise
            first = load_segment(
                self.files, document.project_id, document.id, 0, document.content_version
            )
            if first.document_context.get("source_format") == METADATA_ONLY:
                return []
        return None

    def _overview_reader(self, document: Document) -> OverviewInvoke | None:
        if self.summary_invoke is None:
            return None
        original = self.summary_invoke

        def invoke(body: dict[str, Any]) -> dict[str, Any]:
            identity = hashlib.sha256(
                (
                    self.model_id + OVERVIEW_PROMPT_VERSION + json.dumps(body, sort_keys=True)
                ).encode()
            ).hexdigest()
            key = f"{_work_prefix(document, document.processing_version)}/overview/{identity}.json"
            try:
                return json.loads(self.files.get_json(key))
            except Exception as error:
                if not missing(error):
                    raise
            result = original(body)
            self._spent(document, result, self.model_id)
            if result.get("stopReason") != "max_tokens":
                for block in result.get("output", {}).get("message", {}).get("content", []):
                    if "toolUse" not in block:
                        continue
                    try:
                        parsed = OverviewDraft.model_validate(block["toolUse"]["input"])
                    except ValueError:
                        continue
                    cached = {
                        "output": {
                            "message": {
                                "content": [
                                    {
                                        "toolUse": {
                                            "name": "record_overview",
                                            "toolUseId": "cached",
                                            "input": parsed.model_dump(),
                                        }
                                    }
                                ]
                            }
                        }
                    }
                    self.files.put_json(key, json.dumps(cached, ensure_ascii=False))
                    break
            return result

        return invoke

    def publish(
        self, event: dict[str, Any], remaining_s: Callable[[], float] = lambda: math.inf
    ) -> dict[str, Any]:
        """`remaining_s`: the seconds left of the invocation, which what follows the publish
        ends within (_after_publish)."""
        document = self._document(event)
        version = event["version"]
        if document.status == "analyzed" and document.analysis_version == version:
            analysis = load_analysis(self.files, document.project_id, document.id, version)
            try:
                if self.source_knowledge is not None:
                    self.source_knowledge.reindex(document)
            finally:
                self._after_publish(document, analysis, remaining_s)
            return {"version": version, "already_published": True}
        self._save(document.model_copy(update={"stage": "resolve"}))
        parts = [
            Validated.model_validate_json(
                self.files.get_json(_part_key(document, version, b["number"])), context=STORED
            )
            for b in event["batches"]
        ]
        failed: dict[int, str] = {}
        for b in event["batches"]:
            said = _failed_key(_part_key(document, version, b["number"]))
            if self.files.stat(said) is not None:
                failed[b["number"]] = json.loads(self.files.get_json(said))["error"]
        if failed and document.analysis_version is not None:
            # A re-analysis a batch failed: the graph is one per analysis and batches are
            # cut anew each time, so what that batch said before cannot be carried alone.
            # The analysis before stays in force; asked again, the document completes.
            log.warning(
                "document.reanalysis_partial %s",
                json.dumps({"document": document.id, "failed": sorted(failed)}),
            )
            kept = self._document(event).model_copy(
                update={
                    "status": "analyzed",
                    "stage": "done",
                    "failed_batches": failed,
                    **self._previous_content(document),
                    "error": (
                        f"다시 분석하던 중 {len(failed)}개 묶음이 실패해 이전 분석을 "
                        "유지합니다. 다시 분석해 주세요."
                    ),
                }
            )
            self._save(kept)
            return {"version": document.analysis_version, "kept": True, "failed": sorted(failed)}
        material = None
        if self.material_purpose(document.project_id, document.id):
            try:
                material = Material.model_validate_json(
                    self.files.get_json(_material_key(document, version))
                )
            except Exception as error:
                if not missing(error):
                    raise
        snapshot = input_snapshot(self.knowledge, self.artifacts, document)
        from core.documents.collection_knowledge import scoped_parts

        parts = scoped_parts(parts, document)
        resolved = resolve(
            parts, snapshot, document.project_id, self._lookup(snapshot), document_id=document.id
        )
        segments = [
            load_segment(
                self.files, document.project_id, document.id, index, document.content_version
            )
            for index in range(document.segments)
        ]
        self._save(self._document(event).model_copy(update={"step": "summarize"}))
        # A one-segment document's overview was read with its segment: no call of its own.
        read_whole = self._read_overview(document, version)
        overview = summarize_document(
            segments,
            resolved,
            material,
            None if read_whole else self._overview_reader(document),
            self._base(document.project_id),
            drafts=read_whole,
        )
        overview.overview.model = self.model_id if self.summary_invoke else ""
        overview.overview.prompt_version = (
            OVERVIEW_PROMPT_VERSION if self.summary_invoke else "structural"
        )
        summary = overview.summary
        if self._by_code(document) and self.about_model:
            # Read by code, its summary is its own first lines in its own language: what
            # it is about is said in the project's (core.documents.about), and by whom.
            try:
                summary = about(
                    document.source.title if document.source else document.name,
                    segments,
                    self._counted(document).converse,
                    self.about_model,
                    self._base(document.project_id),
                )
                overview.overview.model = self.about_model
                overview.overview.prompt_version = ABOUT_PROMPT_VERSION
            except Exception as error:
                log.warning("document.about_failed error=%s", type(error).__name__)
                overview.overview.issues.append(
                    f"문서가 무엇에 관한지 쓰지 못했습니다: {type(error).__name__}"
                )
        known_statements = {(s.kind, s.term, s.text) for s in resolved.statements}
        statements = [
            *resolved.statements,
            *(s for s in overview.statements if (s.kind, s.term, s.text) not in known_statements),
        ]
        issues = [
            f"{s.title or s.index}: {issue}"
            for s in segments
            for issue in [
                *s.issues,
                *(s.analysis.uncertainties if s.analysis else []),
            ]
        ]
        issues.extend(overview.overview.issues)
        issues.extend(f"묶음 {number}: {why}" for number, why in failed.items())
        quality = DocumentQuality(
            state="partial" if issues else "complete",
            segments=len(segments),
            described=sum(s.analysis is not None for s in segments),
            images=sum(bool(s.image_key) for s in segments),
            tables=overview.overview.schema_tables,
            cells=sum(len(s.cells) for s in segments),
            issues=list(dict.fromkeys(issues)),
            notes=reading_notes(segments),
        )
        placed = page_placer(segments)
        resolved = on_rendered_pages(
            resolved.model_copy(update={"summary": summary, "statements": statements}),
            segments,
            placed,
        )
        findings = [
            f.model_copy(update={"evidence": [placed(e) for e in f.evidence]})
            for f in overview.overview.findings
        ]
        analysis = DocumentAnalysis(
            project_id=document.project_id,
            document_id=document.id,
            version=version,
            created_at=datetime.now(UTC),
            model=(
                self.model_id
                if self.summary_invoke or any(s.analysis for s in segments)
                else SCHEMA_PARSER_VERSION
            ),
            prompt_version=(
                READING_PROMPT_VERSION
                if any(s.analysis and s.image_key is None for s in segments)
                else PROMPT_VERSION
                if any(s.analysis for s in segments)
                else OVERVIEW_PROMPT_VERSION
                if self.summary_invoke
                else SCHEMA_PARSER_VERSION
            ),
            knowledge_version=snapshot.version if snapshot else None,
            content_version=document.content_version,
            overview=overview.overview.model_copy(update={"findings": findings}),
            quality=quality,
            # Its pages' readings, as the segments hold them: their words are prepared in
            # the project's other languages with the rest (core.documents.texts).
            page_words=analysis_words.page_words((s.index, s.analysis) for s in segments),
            **resolved.model_dump(),
        )
        analysis = self._held_to_examples(document, analysis, segments, remaining_s)
        analysis = self._with_texts(document, analysis)
        search_index = ""
        if self.index_document:
            self._save(self._document(event).model_copy(update={"step": "index"}))
            try:
                search_index = self.index_document(document, analysis, segments)
                analysis = analysis.model_copy(update={"search_indexed": True})
            except Exception as error:
                # Published without its search index, said in its quality; why, in the log.
                log.exception("document search index failed for %s", document.id)
                quality = quality.model_copy(
                    update={
                        "state": "partial",
                        "issues": [
                            *quality.issues,
                            f"문서 의미 검색 준비 실패: {type(error).__name__}",
                        ],
                    }
                )
                analysis = analysis.model_copy(update={"quality": quality})
        # Read again: a late result from an older attempt cannot publish.
        self._save(self._document(event).model_copy(update={"stage": "publish", "step": None}))
        save_input(self.files, document, version)
        save_analysis(self.files, analysis)
        self._save_outline(document, analysis, segments)
        if document.previous_publication and document.previous_publication.content_version is None:
            snapshot_legacy_content(self.files, document)
            # Only the CURRENT attempt's recovery pointer changes. The historical
            # analysis JSON remains byte-for-byte untouched.
            document = document.model_copy(
                update={
                    "previous_publication": document.previous_publication.model_copy(
                        update={
                            "content_version": document.previous_publication.analysis_version,
                        }
                    ),
                }
            )
            self._save(document)
        if material is not None:
            material = with_statements(material, analysis.statements)
            material.warnings = list(dict.fromkeys([*material.warnings, *quality.issues]))
            self.files.put_json(
                material_key(document.project_id, material.ref), material.model_dump_json()
            )
        if self.source_knowledge is not None:
            self.source_knowledge.index_field_dictionaries(document, version, segments)
        self._publish_compatibility_content(document, segments)
        graph = self._write_graph(document, analysis, snapshot)
        evidence_index = (
            graph_membership(graph, document.project_id, document.id, version)
            if self.graph_loader
            else None
        )
        self._texts_carried(analysis, "graph")
        # Grounded source knowledge is available without becoming a project-wide
        # definition; its definitions are candidates, a decision only where one
        # conflicts with the knowledge's (expansion_intake, document_definitions).
        # All pieces and their combined material are published before this run is removed.
        if search_index and self.promote_index:
            # Before the publish: a failure fails it (run again), never a published
            # version no search finds.
            self.promote_index(document, version)
        self.files.delete_prefix(_work_prefix(document, version))
        self._save(
            self._document(event).model_copy(
                update={
                    "status": "analyzed",
                    "stage": "done",
                    "analysis_version": version,
                    "error": "",
                    "summary": analysis.summary[:1000],
                    "texts": _texts(analysis),
                    "concepts": dict(Counter(e.concept for e in analysis.entities)),
                    "evidence_index": evidence_index,
                    "failed_batches": failed,
                    "quality": quality,
                    "previous_publication": None,
                    "knowledge_basis": None,
                    "search_indexed": analysis.search_indexed,
                    "search_index": search_index,
                }
            )
        )
        try:
            if self.source_knowledge is not None:
                self.source_knowledge.publish(self._document(event), analysis, segments)
        finally:
            self._after_publish(self._document(event), analysis, remaining_s)
        return {
            "version": version,
            "entities": len(analysis.entities),
            "relations": len(analysis.relations),
            "statements": len(analysis.statements),
        }

    def _held_to_examples(
        self,
        document: Document,
        analysis: DocumentAnalysis,
        segments: list[Segment],
        remaining_s: Callable[[], float],
    ) -> DocumentAnalysis:
        """The analysis with the words that stand of each figure the document works out in
        numbers (statement_examples), where its calculations are read. Not asked in the time, or
        not answered, it is published as it was read."""
        if not self.document_calculations or self._by_code(document):
            return analysis
        from application.documents.statement_examples import held_to_examples

        try:
            return held_to_examples(
                self.files,
                analysis,
                {s.index: s for s in segments}.get,
                document.name,
                lambda: self._counted(document),
                self._model_for(document),
                lambda: remaining_s() - PUBLISH_RESERVE_S,
            )
        except Exception as error:
            log.warning("document.examples_unasked error=%s", type(error).__name__)
            return analysis

    def _with_texts(self, document: Document, analysis: DocumentAnalysis) -> DocumentAnalysis:
        """The analysis with its words in the project's other languages: those the analysis
        before held for the same words reused, the rest asked once (a batch the model does
        not answer leaves its forms missing, the language `preparing`, never the analysis
        unpublished)."""
        from application.documents.analysis_texts import prepared

        previous = None
        if document.analysis_version is not None:
            try:
                previous = load_analysis(
                    self.files, document.project_id, document.id, document.analysis_version
                )
            except Exception as error:
                if not missing(error):
                    log.warning("document.texts_previous_unread", exc_info=True)
        try:
            written, said = prepared(
                self.texts, analysis, self.languages(document.project_id), previous
            )
        except Exception:
            log.exception("document.texts_unprepared")
            return analysis
        if said.errors:
            log.warning(
                "document.texts_partial %s",
                json.dumps(
                    {"document": document.id, "failed": said.failed, "error": said.errors[0]}
                ),
            )
        return written

    def _page_words(self, document: Document, analysis: DocumentAnalysis) -> dict[str, str]:
        """Its pages' readings' words, from the segments of the content it was read on."""
        found = []
        for index in range(document.segments):
            try:
                segment = load_segment(
                    self.files, document.project_id, document.id, index, analysis.content_version
                )
            except Exception as error:
                if not missing(error):
                    raise
                continue
            found.append((segment.index, segment.analysis))
        return analysis_words.page_words(found)

    def _texts_carried(self, analysis: DocumentAnalysis, step: str) -> None:
        """Said done for the words the analysis was published with; unsaid, it is done
        again by the backfill, never lost."""
        from application.documents.analysis_texts import mark, texts_digest

        if not texts_digest(analysis):
            return
        try:
            mark(self.files, analysis, step)
        except Exception:
            log.warning("document.texts_receipt_unwritten", exc_info=True)

    def prepare_texts(self, project_id: str, document_id: str) -> dict[str, Any]:
        """The words still missing of a published analysis written (a retry, the backfill
        command): only its forms change, checked so; then its graph is written again
        while it is due for the words it holds (analysis_texts.due: a graph a run before
        failed to write is written now, its words already kept). What each language is
        then, how many forms were written, and whether the graph was."""
        from application.documents.analysis_texts import due, mark, prepared, same_meaning

        document = self.documents.get(project_id, document_id)
        if document is None or document.status != "analyzed" or document.analysis_version is None:
            return {"document": document_id, "skipped": "not analyzed"}
        version = document.analysis_version
        before = load_analysis(self.files, project_id, document_id, version)
        if not before.page_words and document.segments:
            # Published before its pages' words were kept on it: read from its segments
            # now, the words its forms are prepared for (no meaning of it changes).
            before = before.model_copy(update={"page_words": self._page_words(document, before)})
        after, said = prepared(self.texts, before, self.languages(project_id))
        if after != before and not same_meaning(before, after):
            raise ValueError("a text preparation changed more than the analysis's forms")
        current = self.documents.get(project_id, document_id)
        if current is None or current.analysis_version != version:
            # Analyzed again meanwhile: that analysis prepared its own words.
            return {"document": document_id, "skipped": "analyzed again"}
        if after != before:
            save_analysis(self.files, after)
        # Its languages said on its record: the project's counts read them there.
        texts = _texts(after)
        if current.texts != texts and self.documents.put_if_current(
            current.model_copy(update={"texts": texts})
        ):
            current = self.documents.get(project_id, document_id) or current
        # Its summary said in another language: a card of its own in the search index
        # (document_search._cards), its records put again.
        reindexed = bool(
            after.summary_i18n != before.summary_i18n
            and self.index_document
            and current.search_indexed
        )
        if reindexed and self.index_document:
            segments = [
                load_segment(self.files, project_id, document_id, i, current.content_version)
                for i in range(current.segments)
            ]
            self.index_document(current, after, segments)
        graph = due(self.files, after, "graph")
        if graph:
            # Its relations approved as when it was published: by the knowledge it was
            # read on, not the knowledge now.
            self._write_graph(
                current, after, self._read_on(current.project_id, after.knowledge_version)
            )
            mark(self.files, after, "graph")
        projected = bool(self.source_knowledge) and due(self.files, after, "project_graph")
        if projected and self.source_knowledge is not None:
            # The source graph and the project's graph say its words in each language: the
            # nodes' forms are of the analysis, read again (a language added after it was
            # published was otherwise shown in the base words until it was analysed again).
            segments = [
                load_segment(self.files, project_id, document_id, i, current.content_version)
                for i in range(current.segments)
            ]
            self.source_knowledge.publish(current, after, segments)
            mark(self.files, after, "project_graph")
        return {
            "document": document_id,
            "written": len(said.forms) if after != before else 0,
            "failed": said.failed,
            "graph": graph,
            "projected": projected,
            "reindexed": reindexed,
            "texts": _texts(after),
        }

    def _write_graph(
        self, document: Document, analysis: DocumentAnalysis, snapshot: KnowledgeSnapshot | None
    ) -> Any:
        """The analysis's graph, its relations approved by the knowledge it was read on
        (`snapshot`), and its links to the knowledge as judged (entity_links), written and
        loaded; the one writer of a document's graph."""
        from application.documents.entity_links import load_links

        approved = {r.name for r in snapshot.relation_types} if snapshot else set()
        links = load_links(self.files, document.project_id, document.id, analysis.version)
        judged_on = self._read_on(document.project_id, links.knowledge_version) if links else None
        graph = document_graph(
            document,
            analysis,
            approved,
            self._base(document.project_id),
            links=links,
            snapshot=judged_on,
        )
        key = graph_key(document, analysis.version)
        self.files.put_json(key, graph.serialize(format="turtle"))
        if self.graph_loader:
            self.graph_loader(document.project_id, document.id, key, analysis.version)
        return graph

    def link_entities(self, project_id: str, document_id: str) -> dict[str, Any]:
        """The published analysis's entities linked to the active knowledge, kept beside it,
        and its graph written again with them: how many links were taken, proposed, and
        how many entities were left unjudged."""
        from application.documents.entity_links import instances_of, link_analysis, links_key
        from application.knowledge.knowledge_search import records

        document = self.documents.get(project_id, document_id)
        if document is None or document.status != "analyzed" or document.analysis_version is None:
            return {"document": document_id, "skipped": "not analyzed"}
        active = self.knowledge.active(project_id)
        if active is None or self.knowledge_lookup is None:
            return {"document": document_id, "skipped": "no knowledge to link to"}
        snapshot = load_snapshot(self.artifacts, active)
        version = document.analysis_version
        analysis = load_analysis(self.files, project_id, document_id, version)
        described = {(r.kind, r.item_id): (r.names, r.text) for r in records(snapshot)}
        found = link_analysis(
            analysis,
            document.name,
            snapshot,
            self.knowledge_lookup,
            described,
            self._counted(document).converse,
            self.model_id,
            self._base(project_id),
        )
        # The rows of the data the entities judged a kind of a concept are (its lookup).
        rows = instances_of(analysis, found, snapshot, self._lookup(snapshot))
        found = found.model_copy(update={"instances": {e: list(r) for e, r in rows.items()}})
        current = self.documents.get(project_id, document_id)
        if current is None or current.analysis_version != version:
            return {"document": document_id, "skipped": "analyzed again"}
        self.files.put_json(links_key(project_id, document_id, version), found.model_dump_json())
        graph = self._write_graph(
            current, analysis, self._read_on(project_id, analysis.knowledge_version)
        )
        if self.graph_loader:
            # What a statement of its graph may be read for now: the knowledge items its
            # entities are linked to too (evidence_index), so an answer reading one asks it.
            membership = graph_membership(graph, project_id, document_id, version)
            # The concepts it names instances of, its judged ones counted too: an answer
            # about an instance reads the documents naming that concept's (evidence).
            kinds = {
                x.entity: x.item
                for x in found.links
                if x.relation == "kind_of" and x.entity in found.instances
            }
            counted = Counter(e.concept for e in analysis.entities) + Counter(kinds.values())
            self.documents.put_if_current(
                current.model_copy(update={"evidence_index": membership, "concepts": dict(counted)})
            )
        return {
            "document": document_id,
            "instances": len(found.instances),
            "accepted": sum(link.status == "accepted" for link in found.links),
            "proposed": sum(link.status == "proposed" for link in found.links),
            "unjudged": len(found.unjudged),
        }

    def rewrite_graph(self, project_id: str, document_id: str) -> dict[str, Any]:
        """The published analysis's graph written and loaded again from what is kept (its
        analysis, its judged links): no model asked. Its evidence membership with it."""
        document = self.documents.get(project_id, document_id)
        if document is None or document.status != "analyzed" or document.analysis_version is None:
            return {"document": document_id, "skipped": "not analyzed"}
        version = document.analysis_version
        analysis = load_analysis(self.files, project_id, document_id, version)
        graph = self._write_graph(
            document, analysis, self._read_on(project_id, analysis.knowledge_version)
        )
        if self.graph_loader:
            membership = graph_membership(graph, project_id, document_id, version)
            self.documents.put_if_current(
                document.model_copy(update={"evidence_index": membership})
            )
        return {"document": document_id, "rewritten": True}

    def _read_on(self, project_id: str, version: int | None) -> KnowledgeSnapshot | None:
        """The knowledge an analysis was read on (DocumentAnalysis.knowledge_version)."""
        if version is None:
            return None
        kept = self.knowledge.get(project_id, version)
        return load_snapshot(self.artifacts, kept) if kept else None

    def _rules_ahead(self, document: Document, analysis: DocumentAnalysis) -> bool:
        """Whether some of what the document's rules bear on is still to be read
        (statement_bearings), or of what they say of rows that repeat (statement_repeats): its
        calculations are read with it, after it. A page read by code has none."""
        if not self.document_bearings or self._by_code(document):
            return False
        from application.documents.statement_bearings import left_of

        try:
            return bool(left_of(self.files, analysis).parts) or self._repeats_ahead(analysis)
        except Exception:
            log.exception("what the rules of %s bear on was not found", document.id)
            return False

    def _repeats_ahead(self, analysis: DocumentAnalysis) -> bool:
        """Whether some of what the document's rules say of rows that repeat is still to be read,
        or measured."""
        from application.documents.statement_repeats import left_of

        return left_of(self.files, analysis, lambda: self._snapshot(analysis.project_id)).any

    def _uncounted_ahead(self, analysis: DocumentAnalysis) -> bool:
        """Whether some of which rows the document's rules leave out of every figure is still to
        be read, or compared with what the calculations read with them hold (statement_
        uncounted). Those calculations are read before it."""
        from application.documents.statement_uncounted import left_of

        expansion, project = self.expansion, analysis.project_id
        if expansion is None or not (self.document_calculations and self.document_bearings):
            return False
        try:
            return left_of(
                self.files,
                analysis,
                lambda: expansion.definitions(project, self._shown),
                lambda: self._snapshot(project),
            ).any
        except Exception:
            log.exception(
                "which rows the rules of %s leave out was not found", analysis.document_id
            )
            return False

    def _units_ahead(self, document: Document, analysis: DocumentAnalysis) -> bool:
        """Whether some of what the document says of the units its data is kept in is still to be
        read (statement_units). Its calculations wait for none of it: they turn what they have to
        by the document's own words. A page read by code is asked nothing."""
        from application.documents.statement_units import left_of

        if not self.document_bearings or self._by_code(document):
            return False
        try:
            return left_of(self.files, analysis, lambda: self._snapshot(analysis.project_id)).any
        except Exception:
            log.exception("what %s says of units was not found", document.id)
            return False

    def _bearings_left(
        self,
        document: Document,
        analysis: DocumentAnalysis,
        remaining_s: Callable[[], float],
        deferred: bool = False,
    ) -> None:
        """What is left to read of what the document's rules bear on, and with it its
        calculations and those of the documents it may change, then which rows its rules leave
        out of every figure, after all its publish or registration owes. `deferred`: it was
        registered with its rules ahead of its calculations, which are owed though another
        round has read the rules since. A read that fails leaves the document as it was
        published."""
        ahead = self._rules_ahead(document, analysis)
        if not (
            ahead
            or deferred
            or self._changed_by(document)
            or self._uncounted_ahead(analysis)
            or self._units_ahead(document, analysis)
        ):
            return
        try:
            if self.start_bearings is not None:
                self.start_bearings(document.project_id, document.id)
                return
            if ahead:
                self._read_bearings(document, analysis, remaining_s)
                self._read_repeats(document, analysis, remaining_s)
        except Exception:
            log.exception("what the rules of %s bear on was not read", document.id)
        if self.start_bearings is None:
            self._read_units(document, analysis, remaining_s)
            self._calculate(document, remaining_s)

    def _changed_by(self, document: Document) -> list[str]:
        """The other documents whose figures this one may change, read again with its rules
        (document_definitions.counted_with)."""
        from application.documents.passages import Passages
        from core.documents.definition_rules import rulings

        if self.expansion is None or not (self.document_calculations and self.document_bearings):
            return []
        passages = Passages(self.files, self.documents, document.project_id)
        try:
            analysis = passages.analysis(document.id)
            rules = rulings(analysis.statements) if analysis is not None else []
            return self.expansion.counted_with(document, passages.place, rules, self._shown)
        except Exception as error:
            log.warning("document.calculations_beside error=%s", type(error).__name__)
            return []

    def _calculate(self, document: Document, remaining_s: Callable[[], float]) -> bool:
        """The document's calculations, read with what its rules bear on once that is read,
        onto its definitions as they are registered; then those of the documents it may
        change, whose rules are read; and its own once more where one is made of a word that
        they define too, now that they were read with its rules. With none left to read, which
        rows the rules they carry out leave out of every figure (_read_uncounted); and once more
        those left open that wait for which rows a rule leaves out, where it was read to that
        now. Whether the time was too short for some. A read that fails leaves the definitions
        their words."""
        if self.expansion is None:
            return False
        each = [document.id, *self._changed_by(document)]
        if self._calculate_each(document, each, remaining_s):
            return True
        more, told = self._read_uncounted(document, each, remaining_s)
        if more or not told:
            return more
        if self._calculate_each(document, [*dict.fromkeys(each)], remaining_s):
            return True
        return self._read_uncounted(document, each, remaining_s)[0]

    def _calculate_each(
        self, document: Document, each: list[str], remaining_s: Callable[[], float]
    ) -> bool:
        """The calculations of these documents, `document` first, read onto their definitions.
        Into `each`, `document` again where it is to be read once more after them. Whether the time
        was too short for some."""
        from application.documents.calculation_readings import READING_S, REGISTER_RESERVE_S

        expansion, left = self.expansion, 0
        if expansion is None:
            return False
        for n, at in enumerate(each):
            if n and remaining_s() < REGISTER_RESERVE_S + READING_S:
                return True
            of = self.documents.get(document.project_id, at)
            if of is None or of.status != "analyzed" or of.analysis_version is None:
                continue
            reader = self._calculations(of, remaining_s)
            if reader is None:
                continue
            try:
                analysis = load_analysis(self.files, of.project_id, at, of.analysis_version)
                if at == document.id or not self._rules_ahead(of, analysis):
                    expansion.calculate(of, reader)
                    left += reader.left
                    if n == 0 and reader.apart and len(each) > 1:
                        each.append(document.id)
            except Exception as error:
                log.warning("document.calculations_skipped error=%s", type(error).__name__)
        return left > 0

    def _read_uncounted(
        self, document: Document, each: Sequence[str], remaining_s: Callable[[], float]
    ) -> tuple[bool, bool]:
        """Which rows are in no figure by the rules of the document, and of every other that the
        calculations of the documents `each` were read with: each rule beside what they hold of
        it now (statement_uncounted). Whether the time ran out with some left, and whether a rule
        is told to the definitions it holds back that was not before. A read that fails leaves its
        rules to be given as their words."""
        from application.documents.statement_bearings import CALL_RESERVE_S
        from application.documents.statement_uncounted import load_uncounted, read_uncounted, told

        if self.expansion is None or not (self.document_calculations and self.document_bearings):
            return False, False
        project, more, now_told = document.project_id, False, False
        try:
            definitions = self.expansion.definitions(project, self._shown)
        except Exception as error:
            log.warning("document.uncounted_skipped error=%s", type(error).__name__)
            return False, False
        read = [d.calculation for d in definitions if d.document_id in each and d.calculation]
        for at in dict.fromkeys([document.id, *(at for one in read for at in one.rules_of)]):
            of = self.documents.get(project, at)
            if (
                of is None
                or of.status != "analyzed"
                or of.analysis_version is None
                or self._by_code(of)
            ):
                continue
            try:
                analysis = load_analysis(self.files, project, at, of.analysis_version)
                before = load_uncounted(self.files, project, at, analysis.version)
                found = read_uncounted(
                    self.files,
                    analysis,
                    lambda: definitions,
                    lambda: self._snapshot(project),
                    partial(self._counted, of),
                    self._model_for(of),
                    self._measure(of),
                    remaining_s,
                    partial(self._is_current, of, analysis.version),
                )
                new = told(found, analysis, definitions) - told(before, analysis, definitions)
                now_told = now_told or bool(new)
                more = more or (remaining_s() < CALL_RESERVE_S and self._uncounted_ahead(analysis))
            except Exception:
                log.exception("which rows the rules of %s leave out was not read", at)
        return more, now_told

    def _read_bearings(
        self, document: Document, analysis: DocumentAnalysis, remaining_s: Callable[[], float]
    ) -> None:
        from application.documents.statement_bearings import read_bearings

        read_bearings(
            self.files,
            analysis,
            lambda: self._counted(document),
            self._model_for(document),
            remaining_s,
            lambda: self._is_current(document, analysis.version),
        )

    def _read_repeats(
        self, document: Document, analysis: DocumentAnalysis, remaining_s: Callable[[], float]
    ) -> bool:
        """What the document's rules say of rows that repeat, read once what they bear on is and
        before its calculations. Whether the time ran out with some left. A read that fails
        leaves its rules to be given as their words."""
        from application.documents.statement_bearings import CALL_RESERVE_S
        from application.documents.statement_repeats import read_repeats

        try:
            read_repeats(
                self.files,
                analysis,
                lambda: self._snapshot(document.project_id),
                lambda: self._counted(document),
                self._model_for(document),
                self._measure(document),
                remaining_s,
                lambda: self._is_current(document, analysis.version),
            )
            return remaining_s() < CALL_RESERVE_S and self._repeats_ahead(analysis)
        except Exception:
            log.exception("what the rules of %s say of repeated rows was not read", document.id)
            return False

    def _read_units(
        self, document: Document, analysis: DocumentAnalysis, remaining_s: Callable[[], float]
    ) -> bool:
        """In which unit the document says its data is kept, and in which figures of it are given.
        Whether the time ran out with some left. A read that fails leaves its statements to be
        given as their words."""
        from application.documents.statement_bearings import CALL_RESERVE_S
        from application.documents.statement_units import read_units

        if not self._units_ahead(document, analysis):
            return False
        try:
            read_units(
                self.files,
                analysis,
                lambda: self._snapshot(document.project_id),
                lambda: self._counted(document),
                self._model_for(document),
                remaining_s,
                lambda: self._is_current(document, analysis.version),
            )
        except Exception:
            log.exception("what %s says of units was not read", document.id)
            return False
        return remaining_s() < CALL_RESERVE_S and self._units_ahead(document, analysis)

    def _is_current(self, document: Document, version: int | None) -> bool:
        """Whether the document's published analysis is still this one: a later one may have
        been published since it was begun with, or the document removed."""
        now = self.documents.get(document.project_id, document.id)
        return now is not None and now.analysis_version == version

    def bearings_round(
        self,
        project_id: str,
        document_id: str,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> dict[str, Any]:
        """What is left to read of what a published document's rules bear on and say of rows
        that repeat, then with it its calculations and those it may change, and last which rows
        its rules leave out of every figure, read in an invocation of its own (start_bearings).
        `more`: the time ran out with some left."""
        from application.documents.statement_bearings import CALL_RESERVE_S, left_of

        document = self.documents.get(project_id, document_id)
        if (
            document is None
            or document.status != "analyzed"
            or document.analysis_version is None
            or not self.document_bearings
        ):
            return {"document": document_id, "skipped": "not analyzed"}
        more = False
        if not self._by_code(document):
            analysis = load_analysis(self.files, project_id, document_id, document.analysis_version)
            self._read_bearings(document, analysis, remaining_s)
            more = remaining_s() < CALL_RESERVE_S and bool(left_of(self.files, analysis).parts)
            more = more or self._read_repeats(document, analysis, remaining_s)
            more = more or self._read_units(document, analysis, remaining_s)
        if not more:
            more = self._calculate(document, remaining_s)
        return {"document": document_id, "more": more}

    def _after_publish(
        self,
        document: Document,
        analysis: DocumentAnalysis,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> None:
        ahead, later = self._rules_ahead(document, analysis), False
        if self.expansion is not None:
            found = self._registered(document, analysis, remaining_s, ahead)
            later = found is None and self._register_later(document, analysis)
        if self.retire_index:
            try:
                self.retire_index(document, analysis.version)
            except Exception:
                # Searches filter by the published version, so the earlier ones' vectors
                # are never read; the next publish or the document's deletion removes them.
                log.exception("document search vectors of earlier versions were not deleted")
        if self.on_ready:
            try:
                self.on_ready(document.project_id, document.id)
            except Exception:
                # The context workflow can retry; a published document stays published.
                log.exception("document context preparation could not be notified")
        if self.start_linking:
            try:
                self.start_linking(document.project_id, document.id)
            except Exception:
                # The links are the document's to the knowledge, made again by a backfill.
                log.exception("document linking could not be started")
        # Registered apart from this, it has them read then (register_document): before it
        # there is no definition to carry a calculation onto.
        if not later:
            self._bearings_left(document, analysis, remaining_s, ahead)

    def _registered(
        self,
        document: Document,
        analysis: DocumentAnalysis,
        remaining_s: Callable[[], float],
        rules_ahead: bool,
    ) -> list[str] | None:
        """The analysis's definitions registered: their candidates, or None where the time
        ran out before all were read and none was (OutOfTime). None of an analysis the
        document no longer holds by then (Superseded): the later one's publish registers its
        own."""
        from application.knowledge.document_definitions import OutOfTime, Superseded
        from application.knowledge.expansion_intake import observe_document

        comparer = self._comparer(document, remaining_s, rules_ahead)
        try:
            return observe_document(self.expansion, document, analysis, comparer) or []
        except OutOfTime:
            return None
        except Superseded:
            self._say_superseded(document, analysis)
            return []

    def _say_superseded(self, document: Document, analysis: DocumentAnalysis) -> None:
        log.warning(
            "document.definitions_superseded %s",
            json.dumps({"document": document.id, "version": analysis.version}),
        )

    def _register_later(self, document: Document, analysis: DocumentAnalysis) -> bool:
        """Its registration begun again in an invocation of its own, all the time of one
        before it: its publish's went on the publish. Whether it was."""
        started = False
        if self.start_registering is not None:
            try:
                self.start_registering(document.project_id, document.id, analysis.version)
                started = True
            except Exception:
                log.exception("the registration of document %s was not started", document.id)
        log.warning(
            "document.definitions_out_of_time %s",
            json.dumps({"document": document.id, "version": analysis.version, "later": started}),
        )
        return started

    def register_document(
        self,
        project_id: str,
        document_id: str,
        version: int,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> dict[str, Any]:
        """A published analysis's definitions registered in an invocation of its own, as its
        publish left them (_register_later): the analysis's own observations, none made yet.
        Out of time here too, what was registered before stays, and it is said. Then what its
        rules bear on is read, and its calculations, as after a publish."""
        document = self.documents.get(project_id, document_id)
        if (
            self.expansion is None
            or document is None
            or document.status != "analyzed"
            or document.analysis_version != version
        ):
            return {"document": document_id, "skipped": "not this analysis"}
        analysis = load_analysis(self.files, project_id, document_id, version)
        ahead = self._rules_ahead(document, analysis)
        found = self._registered(document, analysis, remaining_s, ahead)
        self._bearings_left(document, analysis, remaining_s, ahead)
        if found is None:
            log.warning(
                "document.definitions_unregistered %s",
                json.dumps({"document": document_id, "version": version}),
            )
            return {"document": document_id, "out_of_time": True}
        return {"document": document_id, "registered": len(found)}

    def register_again(
        self,
        project_id: str,
        document_id: str,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> bool:
        """The published analysis's definitions registered again on the active knowledge:
        compared with its metrics and read onto its catalog by the document's model, as at
        its publish (_after_publish). For a document analysed before any table's knowledge
        was published, its definitions kept unread (application/documents/
        documents_before_tables). False when none were: no registry, the document not
        analyzed (or analysed again now), or the registration failed (said; its
        definitions stay as they were kept). `remaining_s`: as at the publish; OutOfTime,
        with nothing registered, where it is too short for them."""
        from application.knowledge.document_definitions import OutOfTime, Superseded

        document = self.documents.get(project_id, document_id)
        if (
            self.expansion is None
            or document is None
            or document.status != "analyzed"
            or document.analysis_version is None
        ):
            return False
        analysis = load_analysis(self.files, project_id, document_id, document.analysis_version)
        ahead = self._rules_ahead(document, analysis)
        comparer = self._comparer(document, remaining_s, ahead)
        try:
            self.expansion.document(document, analysis, comparer=comparer, again=True)
        except OutOfTime:
            raise
        except Superseded:
            self._say_superseded(document, analysis)
            return False
        except Exception as error:
            log.warning(
                "document.registered_again_failed %s",
                json.dumps(
                    {
                        "project": project_id,
                        "document": document_id,
                        "error": f"{type(error).__name__}: {error_text(error)}"[:300],
                    }
                ),
            )
            return False
        finally:
            self._bearings_left(document, analysis, remaining_s, ahead)
        return True

    def _calculations(self, document: Document, remaining_s: Callable[[], float]) -> Any:
        """Who reads the document's calculations (calculation_readings), its cost the
        document's; None where none are read."""
        if not self.document_calculations or self._by_code(document):
            return None
        from application.documents.calculation_readings import CalculationReader

        return CalculationReader(
            self.files,
            self._shown,
            self._model_for(document),
            lambda: self._counted(document),
            remaining_s,
            self._measure(document),
        )

    def _measure(self, document: Document) -> Callable[[str, str, int], QueryResult]:
        """What a document's definitions are measured by: a query on one source of the
        project, stopped by the engine past `cap`, beside a bound checked before it."""

        def measure(source_id: str, sql: str, cap: int) -> QueryResult:
            source = self.sources.get(document.project_id, source_id) if self.sources else None
            if source is None:
                raise LookupError(f"소스 {source_id}가 없습니다.")
            return self.query_factory(source, lambda _: None, cap)(sql)

        return measure

    def _comparer(
        self,
        document: Document,
        remaining_s: Callable[[], float] = lambda: math.inf,
        rules_ahead: bool = False,
    ) -> Any:
        """How the document's definitions are compared with the metrics: read onto the
        catalog by the document's model (its cost the document's), measured on the
        tables' source. `rules_ahead`: its calculations wait for its rules (_rules_ahead)."""
        from application.documents.calculation_readings import READING_S, REGISTER_RESERVE_S
        from application.knowledge.document_definitions import Comparer, OutOfTime
        from core.knowledge.definition_structure import read_definition
        from core.query.context import ModelBusy

        def structure(snapshot: KnowledgeSnapshot, tables: list[str], word: str, meaning: str):
            # Not begun without the time to be read in and the definitions then written.
            if remaining_s() < REGISTER_RESERVE_S + READING_S:
                raise OutOfTime(document.id)
            client = self._counted(document)
            try:
                return read_definition(client, self.model_id, snapshot, tables, word, meaning)
            except ModelBusy as error:
                # Not answered in the time it had, whatever was asked: asked again later, it
                # may be. One it cannot read however often it is asked is kept by its words.
                raise OutOfTime(document.id) from error

        def words(index: int) -> str | None:
            segment = self._segment(document, index)
            return segment.text if segment is not None else None

        calculations = self._calculations(document, remaining_s)
        return Comparer(
            structure=structure,
            measure=self._measure(document),
            calculations=None if rules_ahead else calculations,
            by_now=calculations.by_now if calculations is not None else None,
            text=words,
            current=lambda: self._is_current(document, document.analysis_version),
        )

    def _publish_compatibility_content(self, document: Document, segments: list[Segment]) -> None:
        """Old readers can read the latest result; new readers pin its immutable version."""
        if document.content_version is None:
            return
        for index, segment in enumerate(segments):
            save_segment(self.files, document.project_id, document.id, segment)
            if segment.image_key:
                self.files.write(
                    page_key(document.project_id, document.id, index),
                    self.files.read(segment.image_key),
                    "image/png",
                )
        outline = self.files.get_json(
            outline_key(document.project_id, document.id, document.content_version)
        )
        self.files.put_json(outline_key(document.project_id, document.id), outline)

    def _lookup(self, snapshot: KnowledgeSnapshot | None) -> Callable[[Lookup], QueryResult] | None:
        if snapshot is None or self.sources is None:
            return None
        sources = self.sources

        def run(asked: Lookup) -> QueryResult:
            source = sources.get(snapshot.project_id, asked.table.source_id)
            if source is None:
                raise LookupError(f"소스 {asked.table.source_id}가 없습니다.")
            return self.query_factory(source, lambda _: None)(asked.sql)

        return run

    def _save_outline(
        self, document: Document, analysis: DocumentAnalysis, segments: list[Segment]
    ) -> None:
        # Where each is read, and the rendered page that draws an Office file's own words.
        count = Counter(
            at
            for e in [
                *(m for entity in analysis.entities for m in entity.mentions),
                *(r.evidence for r in analysis.relations),
                *(s.evidence for s in analysis.statements),
            ]
            for at in ([e.segment, e.page.segment] if e.page else [e.segment])
        )
        items = []
        for index, segment in enumerate(segments):
            items.append(
                OutlineItem(
                    index=index,
                    kind=segment.kind,
                    page=segment.page,
                    start_s=segment.start_s,
                    end_s=segment.end_s,
                    title=segment.title,
                    has_image=segment.image_key is not None,
                    summary=(segment.analysis.summary if segment.analysis else "")[:300],
                    evidence=count[index],
                )
            )
        outline = Outline(document_id=document.id, analysis_version=analysis.version, items=items)
        self.files.put_json(
            outline_key(document.project_id, document.id, document.content_version),
            outline.model_dump_json(),
        )

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        try:
            document = self._document(event)
        except DocumentBusy:
            return {"stale": event["document_id"]}
        if document.status == "analyzed" and document.stage == "done":
            return {"stale": document.id}
        cause = event.get("error", {})
        message = cause.get("Cause") or cause.get("Error") or str(cause) or "분석에 실패했습니다."
        if not isinstance(message, str):
            message = json.dumps(message, ensure_ascii=False, default=str)
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            decoded = json.loads(message).get("errorMessage")
            if isinstance(decoded, str):
                message = decoded
        failed = document.model_copy(
            update={
                **self._previous_content(document),
                "status": "failed",
                "error": message[:1000],
            }
        )
        if not self.documents.put_if_current(failed):
            return {"stale": document.id}
        return {"failed": document.id}

    def _page(self, event: dict[str, Any], index: int) -> None:
        try:
            self.analyze_page({**event, "index": index})
        except Exception:
            log.exception("page reading failed; its batch reads it again")

    def _each(self, batch: dict[str, Any]) -> dict[str, Any]:
        """A batch extracted, or failed alone, as the state machine's Map catches it."""
        try:
            return self.extract(batch)
        except Exception as error:
            log.exception("batch extraction failed")
            return self.extract_failed(
                {**batch, "error": {"Error": type(error).__name__, "Cause": str(error)}}
            )

    def run(self, document: Document) -> None:
        """All steps in this process: local runs and tests."""
        ids = {
            "project_id": document.project_id,
            "document_id": document.id,
            "request": {
                "started_at": document.started_at.isoformat() if document.started_at else None
            },
        }
        try:
            # As the state machine's transcription: asked after until it is in, no longer
            # than the state machine's run may last.
            deadline = time.monotonic() + TRANSCRIPTION_MOST_S
            while not self.transcribe(ids)["done"]:
                if time.monotonic() > deadline:
                    raise TimeoutError("The recording's transcription did not finish")
                time.sleep(TRANSCRIPTION_POLL_S)
            prepared = self.prepare(ids)
            # As the state machine's ReadPages, one page an item.
            with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:
                list(
                    pool.map(
                        lambda i: self.read_page({**ids, "index": i, "reader": prepared["reader"]}),
                        prepared["unread"],
                    )
                )
            cut = self.batches({**ids, **prepared})
            # As the state machine's AnalyzePages, one page an item: one it could not
            # read is read again by its batch, or fails that batch alone.
            with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:
                list(
                    pool.map(
                        lambda i: self._page({**ids, "version": cut["version"]}, i), cut["pages"]
                    )
                )
            # As ExtractBatches: a text segment's one call, or a batch of read pages.
            with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:
                list(pool.map(lambda b: self._each({**cut, **b}), cut["batches"]))
            self.publish(cut)
        except Exception as error:
            log.exception("run failed")
            self.fail({**ids, "error": {"Cause": str(error)}})


def _texts(analysis: DocumentAnalysis) -> dict[str, Literal["ready", "preparing"]]:
    return dict(analysis.texts.languages) if analysis.texts else {}


class InlineDocumentStarter:
    """Local runs and tests: a document waits its turn in the in-process queue, analyzed
    one at a time in the order asked (document_queue.InlineDocumentQueue)."""

    def __init__(self, pipeline: DocumentPipeline) -> None:
        from application.documents.document_queue import InlineDocumentQueue

        self._pipeline = pipeline
        self.queue = InlineDocumentQueue(pipeline.documents, lambda d: self._pipeline.run(d))

    def ticket(self) -> int:
        return self.queue.tickets(1)[0]

    def serving(self) -> int:
        return self.queue.serving()

    def start(self, document: Document) -> None:
        from application.documents.document_queue import job_of

        self.queue.send([job_of(document)])
