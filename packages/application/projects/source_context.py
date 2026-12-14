"""Prepare, bind and confirm source descriptions without overwriting active knowledge."""

import contextlib
import hashlib
import logging
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError

from application.artifacts import ArtifactStore
from application.documents.document_store import (
    DocumentFiles,
    DocumentRepository,
    load_analysis,
    load_header_roles,
    original_key,
)
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from application.projects.source_context_objects import (
    matches_key,
    material_key,
    missing,
    read_revision,
    revision_key,
)
from application.projects.source_context_store import (
    ContextChanged,
    ContextDraft,
    ContextHead,
    ContextRepository,
    ContextRun,
)
from application.projects.source_store import CsvConfig, Source, SourceRepository, load_catalog
from core.documents.model import Document
from core.source_context.bind import accept, bind_matched, carry_resolved, normalized, resolve
from core.source_context.materials import with_statements
from core.source_context.model import (
    BoundContext,
    CollectionChoice,
    ContextError,
    ContextMatches,
    Dataset,
    DatasetMatch,
    Material,
    MaterialInput,
    MaterialRef,
    Revision,
    TableOrigin,
    TermChoice,
    digest,
    stable_id,
)
from core.source_context.qualified_fields import (
    TEXT_DICTIONARIES,
    material_parser,
    with_qualified_fields,
)
from core.source_context.schema_sheet import read_schema
from core.source_context.terms import OTHER_DEFINITION, resolve_terms, suggest_terms
from core.source_context.workbook import with_code_tables
from core.sources.json_files import JsonManifest
from core.sources.json_lineage import (
    from_catalog,
    from_manifest,
    physical_catalog,
    physical_catalogs,
)

log = logging.getLogger(__name__)
MAX_MATERIALS = 16
PREPARE_FOR = timedelta(minutes=45)
LEASE_FOR = timedelta(minutes=3)
JOB_DEADLINE = timedelta(hours=2, minutes=10)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def carried_acceptance(before: BoundContext | None, context: BoundContext) -> list[str]:
    """What applies without a person: each exact or structural declaration, except one the
    person left out of an earlier binding that binds the same claim to the same targets."""
    old = {b.id: b for b in before.bindings} if before else {}
    return [
        b.id
        for b in context.bindings
        if b.status in {"exact", "structural"}
        and (
            b.id not in old
            or old[b.id].accepted
            or old[b.id].targets != b.targets
            or old[b.id].claim != b.claim
            or old[b.id].status != b.status
        )
    ]


@dataclass
class ContextService:
    records: ContextRepository
    documents: DocumentRepository
    files: DocumentFiles
    artifacts: ArtifactStore
    sources: SourceRepository
    knowledge: KnowledgeRepository
    project_open: Callable[[str], bool]

    def _open(self, project: str) -> None:
        if not self.project_open(project):
            raise ContextError("삭제된 프로젝트의 설명 자료는 변경할 수 없습니다.")

    def pin(self, run) -> Revision | None:
        """Pin at submission, before a queued analysis can see a later active version."""
        self._open(run.project_id)
        pinned = self.records.run(run.project_id, run.id)
        if pinned is None:
            # Explicit context analyses are pinned by plan_analysis before start_run.
            # An ordinary analysis reads what is active, not a configured candidate.
            active = self.knowledge.active(run.project_id)
            ref = (
                load_snapshot(self.artifacts, active).source_context.get(run.source_id, "")
                if active
                else ""
            )
            if not ref and any(
                d.source_id == run.source_id
                and not d.existing_source
                and d.phase not in {"failed", "stale", "cancelled"}
                for d in self.records.list(run.project_id)
            ):
                raise ContextError(
                    "첨부 자료의 검토 화면에서 설명을 확정하고 분석을 시작해 주세요."
                )
            pinned = ContextRun(
                project_id=run.project_id,
                run_id=run.id,
                source_id=run.source_id,
                revision=ref,
                catalog_key=run.catalog_key,
            )
            self.records.put_run(pinned)
        return self.for_run(run)

    def for_run(self, run) -> Revision | None:
        """Legacy runs without a pin stay without context; never attach it after queuing."""
        pinned = self.records.run(run.project_id, run.id)
        if pinned is None:
            if run.context_revision:
                raise ContextError("분석에 고정한 설명 자료 기록을 찾지 못했습니다.")
            return None
        if (pinned.source_id, pinned.catalog_key) != (run.source_id, run.catalog_key):
            raise ContextError("분석에 고정한 자료와 카탈로그가 다릅니다.")
        if not pinned.revision:
            return None
        revision = self.revision(run.project_id, run.source_id, pinned.revision)
        if revision.context.catalog_key != run.catalog_key:
            raise ContextError("설명 자료를 현재 데이터 구조에 다시 연결해 주세요.")
        return revision

    def current(self, run, revision: Revision) -> bool:
        source = self.sources.get(run.project_id, run.source_id)
        head = self.records.head(run.project_id, run.source_id)
        return bool(
            source
            and source.capture
            and source.capture.catalog_key == run.catalog_key
            and head
            and head.configured_revision == revision.id
            and head.catalog_key == run.catalog_key
        )

    def get(self, project: str, id: str) -> ContextDraft:
        found = self.records.get(project, id)
        if found is None:
            raise LookupError("설명 자료 검토를 찾지 못했습니다.")
        # The draft's own jobs past their deadline. An analysis once it has a run is the
        # run's to end (its own deadline, application/analysis/deadlines.py), its status
        # read with the draft (the API's review_view): a run that succeeded hours ago is
        # not a job that ran out of time (a candidate's draft would be said failed at the
        # first read 2 h 10 m after it was confirmed).
        if (
            found.phase in {"waiting_documents", "preparing"}
            or (found.phase == "analyzing" and not found.analysis_id)
        ) and datetime.now(UTC) - found.updated_at > JOB_DEADLINE:
            with contextlib.suppress(ContextChanged):
                found = self._save(
                    found,
                    phase="confirmed" if found.confirmed_revision else "failed",
                    error="자료 작업 시간이 지났습니다. 다시 시도해 주세요.",
                    lease="",
                    lease_until=None,
                )
        return found

    def create(
        self,
        project: str,
        user: str,
        materials: list[MaterialInput],
        request_id: str,
        source_id: str = "",
    ) -> ContextDraft:
        self._open(project)
        if not materials or len(materials) > MAX_MATERIALS:
            raise ContextError(f"설명 자료는 1~{MAX_MATERIALS}개 선택하세요.")
        if len({m.document_id for m in materials}) != len(materials):
            raise ContextError("같은 문서를 두 번 선택했습니다.")
        if source_id and self.sources.get(project, source_id) is None:
            raise LookupError("연결을 찾지 못했습니다.")
        id = "context-" + stable_id(project, user, request_id)
        before = self.records.get(project, id)
        if before:
            if (
                before.materials != materials
                or before.existing_source != bool(source_id)
                or (source_id and before.source_id != source_id)
            ):
                raise ContextChanged(id)
            return before
        for material in materials:
            doc = self.documents.get(project, material.document_id)
            if doc is None:
                raise ContextError("이 프로젝트에 없는 문서입니다.")
            if material.purpose == "schema" and doc.media_type != XLSX:
                raise ContextError("스키마 자료는 Excel(.xlsx) 파일을 선택하세요.")
            purpose = self.records.purpose(project, doc.id)
            if purpose and purpose != material.purpose:
                raise ContextError("이미 다른 용도로 준비한 문서입니다. 새 파일로 첨부해 주세요.")
            # An already running general document is not switched to another processor.
            if doc.status == "uploaded":
                self.records.reserve_material(project, doc.id, material.purpose)
        now = datetime.now(UTC)
        self._open(project)
        return self.records.put(
            ContextDraft(
                id=id,
                project_id=project,
                created_by=user,
                created_at=now,
                updated_at=now,
                materials=materials,
                source_id=source_id,
                existing_source=bool(source_id),
            ),
            None,
        )

    def _save(self, draft: ContextDraft, **changes: Any) -> ContextDraft:
        if not self.project_open(draft.project_id):
            raise ContextChanged(draft.id)
        return self.records.put(
            draft.model_copy(update={**changes, "updated_at": datetime.now(UTC)}), draft.version
        )

    def reuse(self, project: str, id: str, user: str, request_id: str) -> ContextDraft:
        """Reuse immutable prepared files for another connection attempt without uploading again."""
        before = self.get(project, id)
        if not before.material_refs:
            raise ContextError("자료를 먼저 준비해 주세요.")
        self._check_refs(project, before.material_refs)
        draft = self.create(project, user, before.materials, request_id)
        if draft.phase == "waiting_documents":
            draft = self._save(draft, material_refs=before.material_refs, phase="ready")
        return draft

    def _claim(self, draft: ContextDraft) -> ContextDraft:
        if draft.busy():
            raise ContextChanged(draft.id)
        return self._save(draft, lease=uuid.uuid4().hex, lease_until=datetime.now(UTC) + LEASE_FOR)

    def prepare(self, project: str, id: str, attempt: int | None = None) -> dict[str, Any]:
        draft = self.get(project, id)
        if attempt is not None and attempt != draft.attempt:
            return {"done": True, "phase": "superseded"}
        if draft.phase not in {"waiting_documents", "preparing"}:
            return {"done": True, "phase": draft.phase}
        if datetime.now(UTC) - draft.updated_at > PREPARE_FOR:
            self.fail(project, id, "자료 준비 시간이 지났습니다. 다시 준비해 주세요.")
            return {"done": True, "phase": "failed"}
        docs = [self.documents.get(project, m.document_id) for m in draft.materials]
        if any(d is None or d.status == "failed" for d in docs):
            self.fail(project, id, "처리를 마치지 못한 문서가 있습니다. 문서를 확인해 주세요.")
            return {"done": True, "phase": "failed"}
        if any(d.status != "analyzed" for d in docs if d is not None):
            return {"done": False, "phase": "waiting_documents"}
        try:
            draft = self._claim(draft)
        except ContextChanged:
            return {"done": False, "phase": "preparing"}
        try:
            refs = []
            for selected, doc in zip(draft.materials, docs, strict=True):
                assert doc is not None
                if doc.failed_batches:
                    raise ContextError("일부만 분석한 문서는 설명 자료로 확정할 수 없습니다.")
                original = self.files.read(original_key(doc), doc.file_version)
                ref = MaterialRef(
                    document_id=doc.id,
                    purpose=selected.purpose,
                    parser_version=material_parser(doc.media_type),
                    analysis_version=doc.analysis_version or 0,
                    file_version=doc.file_version,
                    sha256=hashlib.sha256(original).hexdigest(),
                    name=doc.name,
                )
                try:
                    prepared = self.material(project, ref)
                except Exception as error:
                    if not missing(error):
                        raise
                    prepared = self._prepare_material(doc, ref, original)
                refs.append(prepared.ref)
            self._check_refs(project, refs)
            draft = self._save(
                draft, material_refs=refs, phase="ready", lease="", lease_until=None, error=""
            )
            if draft.source_id:
                source = self.sources.get(project, draft.source_id)
                if source and source.capture and source.status == "ready":
                    draft = self.bind_source(draft, source)
            return {"done": True, "phase": draft.phase}
        except ContextChanged:
            return {"done": False, "phase": "preparing"}
        except Exception as error:
            log.warning("source_context.prepare_failed type=%s", type(error).__name__)
            message = (
                str(error)
                if isinstance(error, ContextError)
                else "설명 자료를 준비하지 못했습니다."
            )
            self.fail(project, id, message, lease=draft.lease)
            return {"done": True, "phase": "failed"}

    def material(self, project: str, ref: MaterialRef) -> Material:
        found = Material.model_validate_json(self.files.get_json(material_key(project, ref)))
        if (
            found.ref.document_id != ref.document_id
            or found.ref.file_version != ref.file_version
            or found.ref.analysis_version != ref.analysis_version
            or found.ref.purpose != ref.purpose
            or (ref.sha256 and found.ref.sha256 != ref.sha256)
        ):
            raise ContextError("자료의 고정한 버전과 저장된 해석이 다릅니다.")
        return found

    def _prepare_material(self, doc: Document, ref: MaterialRef, original: bytes) -> Material:
        # The workbook's headers as the analysis of this version read them (header_roles).
        headers = load_header_roles(self.files, doc.project_id, doc.id, ref.analysis_version)
        if ref.purpose == "schema":
            ref = ref.model_copy(update={"sha256": hashlib.sha256(original).hexdigest()})
            result, _ = read_schema(original, ref, headers=headers)
        else:
            analysis = load_analysis(self.files, doc.project_id, doc.id, ref.analysis_version)
            result = with_statements(Material(ref=ref), analysis.statements)
            if doc.media_type in TEXT_DICTIONARIES:
                from core.documents.prepare import prepare

                native = prepare(doc.name, doc.media_type, original)
                result = with_qualified_fields(result, native)
            if doc.media_type == XLSX:
                # A workbook's code tables, whatever it was attached as (code_table).
                result, unread = with_code_tables(result, original, headers)
                result.warnings = list(dict.fromkeys([*result.warnings, *unread]))
        if not self.project_open(doc.project_id):
            raise ContextChanged(doc.id)
        self.files.put_json(material_key(doc.project_id, result.ref), result.model_dump_json())
        return result

    def document_finished(self, project: str, document: str) -> None:
        """Inline development/tests progress too; the deployed workflow also polls."""
        for draft in self.records.list(project):
            if draft.phase in {"waiting_documents", "preparing"} and any(
                m.document_id == document for m in draft.materials
            ):
                self.prepare(project, draft.id)

    def fail(self, project: str, id: str, message: str, *, lease: str = "") -> None:
        found = self.records.get(project, id)
        if not found or (lease and found.lease != lease):
            return
        if found.phase in {"confirming", "confirmed", "analyzing", "applied", "cancelled", "stale"}:
            return
        with contextlib.suppress(ContextChanged):
            self._save(found, phase="failed", error=message[:1000], lease="", lease_until=None)

    def retry(self, project: str, id: str, version: int) -> ContextDraft:
        draft = self.get(project, id)
        if draft.version != version or draft.phase not in {"failed", "stale"}:
            raise ContextChanged(id)
        if draft.confirmed_revision and draft.phase != "confirming":
            raise ContextError("확정된 자료는 새 검토로 준비해 주세요.")
        return self._save(
            draft,
            phase="waiting_documents",
            material_refs=[],
            body_key="",
            attempt=draft.attempt + 1,
            error="",
            lease="",
            lease_until=None,
        )

    def _check_refs(self, project: str, refs: list[MaterialRef]) -> None:
        for ref in refs:
            doc = self.documents.get(project, ref.document_id)
            if (
                doc is None
                or doc.status != "analyzed"
                or doc.analysis_version != ref.analysis_version
                or doc.file_version != ref.file_version
                # Older document records stored the SHA-256 prefix used by the page cache.
                or (doc.sha256 and ref.sha256 and not ref.sha256.startswith(doc.sha256))
                or doc.failed_batches
            ):
                raise ContextError("자료가 준비 이후 바뀌었습니다. 새로 확인해 주세요.")
            if ref.file_version is None and ref.sha256:
                actual = hashlib.sha256(self.files.read(original_key(doc))).hexdigest()
                if actual != ref.sha256:
                    raise ContextError("고정할 수 없는 원본 파일이 변경되었습니다.")

    def reserve_connection(
        self, project: str, id: str, fingerprint: str
    ) -> tuple[ContextDraft, Source | None]:
        draft = self.get(project, id)
        if draft.existing_source:
            raise ContextError("기존 연결의 자료 검토를 새 연결에 사용할 수 없습니다.")
        if draft.source_fingerprint and draft.source_fingerprint != fingerprint:
            raise ContextError("연결 설정이 바뀌었습니다. 자료를 새 검토로 연결해 주세요.")
        if draft.source_id:
            existing = self.sources.get(project, draft.source_id)
            if existing:
                return draft, existing
        if draft.phase not in {"ready", "waiting_catalog"} or not draft.material_refs:
            raise ContextError("설명 자료 준비가 끝난 뒤 연결해 주세요.")
        self._check_refs(project, draft.material_refs)
        if not draft.source_id:
            draft = self._save(
                draft,
                source_id="source-" + stable_id(project, draft.id)[:12],
                source_fingerprint=fingerprint,
                phase="waiting_catalog",
            )
        return draft, None

    def origins(self, source: Source) -> tuple[list[Dataset], list[TableOrigin]]:
        if source.capture is None:
            raise ContextError("데이터 카탈로그를 먼저 가져와야 합니다.")
        catalog = load_catalog(self.artifacts, source.capture.catalog_key)
        physical = {table.qualified_name: table for table in catalog.tables}
        datasets, origins = [], []
        if isinstance(source.config, CsvConfig):
            uploads: dict[str, list[Any]] = defaultdict(list)
            for table in source.config.tables:
                if table.status == "ready":
                    uploads[table.upload_id].append(table)
            for upload, tables in uploads.items():
                names = {f"{source.config.glue_database}.{t.table_name}" for t in tables}
                names &= set(physical)
                if not names:
                    continue
                root = f"{source.config.glue_database}.{tables[0].table_name}"
                selection = tables[0].json_input
                if selection:
                    # Only a manifest that is gone falls back to the catalog's paths; an
                    # error reading one that is there is not hidden as its absence.
                    try:
                        stored = self.artifacts.get_json(selection.manifest_key)
                    except Exception as error:
                        if not missing(error):
                            raise
                        stored = None
                    if stored is None:
                        origins.extend(from_catalog(physical[n], root=n == root) for n in names)
                    else:
                        manifest = JsonManifest.model_validate_json(stored)
                        if any(t.json_input.revision != manifest.revision() for t in tables):
                            raise ContextError("JSON 변환 계획의 버전이 다릅니다.")
                        mapped = {
                            t.json_input.table_key: f"{source.config.glue_database}.{t.table_name}"
                            for t in tables
                            if t.json_input
                        }
                        root = next(
                            (
                                mapped[t.key]
                                for t in manifest.tables
                                if t.parent is None and t.key in mapped
                            ),
                            root,
                        )
                        origins.extend(from_manifest(manifest, mapped, physical))
                else:
                    origins.extend(physical_catalog(physical[n]) for n in names)
                datasets.append(
                    Dataset(
                        id=upload,
                        source_id=source.id,
                        upload_id=upload,
                        file_name=tables[0].file_name,
                        origin=self.records.origin(source.project_id, upload),
                        root_table=root,
                        tables=sorted(names),
                    )
                )
        else:
            # A flattened document export's array child tables belong to their root's
            # dataset, as a JSON upload's do.
            for id, group in physical_catalogs(list(physical.values())).items():
                datasets.append(
                    Dataset(
                        id=stable_id(source.id, id),
                        source_id=source.id,
                        root_table=id,
                        tables=sorted(o.table for o in group),
                        file_name=physical[id].name,
                    )
                )
                origins.extend(group)
        return datasets, origins

    def body(self, draft: ContextDraft) -> BoundContext:
        if draft.confirmed_revision and draft.phase != "confirming":
            return self.revision(
                draft.project_id, draft.source_id, draft.confirmed_revision
            ).context
        if not draft.body_key:
            raise ContextError("데이터와 설명 자료를 아직 대조하지 않았습니다.")
        return BoundContext.model_validate_json(self.artifacts.get_json(draft.body_key))

    def revision(self, project: str, source: str, revision: str) -> Revision:
        return read_revision(self.artifacts, project, source, revision)

    def bind_source(
        self,
        draft: ContextDraft,
        source: Source,
        choices: list[CollectionChoice] | None = None,
        terms: list[TermChoice] | None = None,
    ) -> ContextDraft:
        if draft.confirmed_revision:
            raise ContextError("확정한 자료는 새 검토에서 변경하세요.")
        if draft.busy():
            raise ContextChanged(draft.id)
        if not source.capture or source.status != "ready":
            raise ContextError("데이터를 가져온 뒤 자료를 연결할 수 있습니다.")
        if draft.source_id and draft.source_id != source.id:
            raise ContextError("다른 연결의 자료 검토입니다.")
        self._check_refs(draft.project_id, draft.material_refs)
        materials = [self.material(draft.project_id, ref) for ref in draft.material_refs]
        datasets, origins = self.origins(source)
        before = self.body(draft) if draft.body_key else None
        if choices is None:
            ids = {d.id for d in datasets}
            choices = [c for c in self.person_choices(draft, before) if c.dataset in ids]
        if terms is None:
            terms = (
                before.terms
                if before
                else suggest_terms(materials, self._defined(draft.project_id, source.id))
            )
        terms = resolve_terms(materials, terms)
        context, matched = bind_matched(
            source.id,
            source.capture.catalog_key,
            materials,
            datasets,
            origins,
            choices,
            terms,
        )
        if before:
            context = carry_resolved(before, context)
        context = accept(context, carried_acceptance(before, context))
        return self._write_body(draft, source, context, choices, matched)

    def _defined(self, project: str, source: str) -> dict[str, str]:
        """The published knowledge's words and their meanings, as confirmation compares a
        draft's terms with them: all but those this source's own context published."""
        active = self.knowledge.active(project)
        if active is None:
            return {}
        own = f"source-context:{source}:"
        return {
            word: term.meaning
            for term in load_snapshot(self.artifacts, active).terms
            if not term.source.startswith(own)
            for word in [term.term, *term.synonyms]
        }

    def matches(self, draft: ContextDraft) -> ContextMatches | None:
        """How the draft's datasets were chosen; None for a body bound before this was kept,
        or one written since by a release that does not keep it."""
        if not draft.match_key or not draft.body_key:
            return None
        found = ContextMatches.model_validate_json(self.artifacts.get_json(draft.match_key))
        return found if found.body_digest == draft.body_key.rsplit("/", 1)[-1] else None

    def person_choices(
        self, draft: ContextDraft, before: BoundContext | None
    ) -> list[CollectionChoice]:
        """The collections the person chose, to choose again on every later binding. A body
        from before choices were kept apart: each collection it holds, as a choice."""
        if before is None:
            return []
        kept = self.matches(draft)
        if kept is not None:
            return kept.choices
        return [
            CollectionChoice(
                dataset=d.id,
                collection=d.collection_id,
                service=d.origin.service,
                region=d.origin.region,
            )
            for d in before.datasets
            if d.collection_id
        ]

    def _write_body(
        self,
        draft: ContextDraft,
        source: Source,
        context: BoundContext,
        choices: list[CollectionChoice],
        matched: list[DatasetMatch],
    ) -> ContextDraft:
        # Revalidate nested models too: model_copy() in upstream transformations does
        # not validate them. No artifact or pointer may name an unreadable draft.
        try:
            context = BoundContext.model_validate(context.model_dump())
        except ValidationError as error:
            raise ContextError(
                "검토 내용이 허용 형식이나 한도를 벗어나 저장하지 않았습니다."
            ) from error
        name = f"{context.digest()}.json"
        key = f"projects/{draft.project_id}/source-context/drafts/{draft.id}/{name}"
        self.artifacts.put_json(key, context.model_dump_json())
        matches = ContextMatches(body_digest=name, choices=choices, datasets=matched)
        match_key = matches_key(draft.project_id, draft.id, digest(matches.model_dump(mode="json")))
        self.artifacts.put_json(match_key, matches.model_dump_json())
        active = self.knowledge.active(draft.project_id)
        head = self.records.head(draft.project_id, source.id)
        return self._save(
            draft,
            source_id=source.id,
            catalog_key=context.catalog_key,
            body_key=key,
            match_key=match_key,
            phase="review",
            base_version=active.version if active else None,
            head_version=head.version if head else None,
            error="",
        )

    def review(
        self,
        project: str,
        id: str,
        version: int,
        choices: list[CollectionChoice] | None = None,
        terms: list[TermChoice] | None = None,
        accepted: list[str] | None = None,
        resolved: list[str] | None = None,
    ) -> ContextDraft:
        draft = self.get(project, id)
        if draft.version != version or draft.phase != "review" or draft.busy():
            raise ContextChanged(id)
        active = self.knowledge.active(project)
        if (active.version if active else None) != draft.base_version:
            raise ContextError("지식이 바뀌었습니다. 자료를 다시 대조해 주세요.")
        source = self.sources.get(project, draft.source_id)
        if (
            source is None
            or source.capture is None
            or source.capture.catalog_key != draft.catalog_key
        ):
            raise ContextError("데이터 구조가 바뀌었습니다. 자료를 다시 대조해 주세요.")
        before = self.body(draft)
        kept = self.matches(draft)
        person = choices if choices is not None else self.person_choices(draft, before)
        if choices is not None or terms is not None:
            materials = [self.material(project, r) for r in draft.material_refs]
            datasets, origins = self.origins(source)
            if choices is None:
                # As bind_source keeps them: a dataset no longer read (a table now read
                # as another's array child) has no choice to carry.
                person = [c for c in person if c.dataset in {d.id for d in datasets}]
            context, matched = bind_matched(
                source.id,
                draft.catalog_key,
                materials,
                datasets,
                origins,
                person,
                resolve_terms(materials, before.terms if terms is None else terms),
            )
            context = carry_resolved(before, context)
        else:
            context, matched = before, kept.datasets if kept else []
        if resolved:
            context = resolve(context, resolved)
        if accepted is None:
            accepted = carried_acceptance(before, context)
        # A description the person chose between conflicting ones is the one to apply.
        context = accept(context, [*accepted, *(resolved or [])])
        return self._write_body(draft, source, context, person, matched)

    def confirm(self, project: str, id: str, version: int, user: str | None = None) -> ContextDraft:
        draft = self.get(project, id)
        if draft.confirmed_revision:
            return self._finish_confirmation(draft)
        if draft.version != version or draft.phase != "review" or draft.busy():
            raise ContextChanged(id)
        source = self.sources.get(project, draft.source_id)
        if not source or not source.capture or source.capture.catalog_key != draft.catalog_key:
            raise ContextError("데이터 구조가 바뀌었습니다. 다시 확인해 주세요.")
        active = self.knowledge.active(project)
        if (active.version if active else None) != draft.base_version:
            raise ContextError("검토 중 지식이 바뀌었습니다. 자료를 다시 대조해 주세요.")
        self._check_refs(project, draft.material_refs)
        context = self.body(draft)
        materials = [self.material(project, ref) for ref in draft.material_refs]
        if any(OTHER_DEFINITION in term.meaning for term in context.terms):
            raise ContextError("서로 다른 용어 정의 중 적용할 정의를 먼저 선택해 주세요.")
        if resolve_terms(materials, context.terms) != context.terms:
            raise ContextError(
                "선택한 정의의 범위·근거가 달라졌습니다. 용어 선택을 다시 저장하세요."
            )
        if not any(b.accepted for b in context.bindings) and not context.terms:
            raise ContextError("적용할 설명이나 용어를 선택해 주세요.")
        words: set[str] = set()
        current = load_snapshot(self.artifacts, active) if active else None
        if current:
            existing_terms = {
                t.term: t
                for t in current.terms
                if not t.source.startswith(f"source-context:{draft.source_id}:")
            }
            for term in context.terms:
                if (
                    term.term in existing_terms
                    and existing_terms[term.term].meaning != term.meaning
                ):
                    raise ContextError(
                        f"'{term.term}'에 이미 다른 정의가 있습니다. 지식에서 정의를 검토하거나 "
                        "이 자료의 용어 선택에서 제외해 주세요."
                    )
        evidence = {b.id: b for b in context.bindings if b.accepted and b.status == "exact"}
        for term in context.terms:
            if term.requirement == "resource" and not term.collections:
                raise ContextError("조회 대상 용어에는 원본 컬렉션을 지정해 주세요.")
            if term.proof != "unknown":
                if term.requirement != "lifetime" or not term.evidence_bindings:
                    raise ContextError("전체 이력의 보장에는 확인할 컬럼 근거가 필요합니다.")
                if set(term.evidence_bindings) - set(evidence):
                    raise ContextError(
                        "이력 근거는 적용할 설명으로 선택한 정확한 컬럼 연결이어야 합니다."
                    )
                if any(
                    evidence[id].collection.id not in term.collections
                    for id in term.evidence_bindings
                ):
                    raise ContextError("이력 근거가 용어의 원본 컬렉션 범위와 다릅니다.")
            for word in [term.term, *term.synonyms]:
                key = normalized(word)
                if not key or key in words:
                    raise ContextError("중복되거나 빈 용어·동의어가 있습니다.")
                words.add(key)
        # Freeze approval before its artifact is written. A retry reconstructs identical
        # content, including its timestamp, and cannot overwrite an earlier approval.
        draft = self._save(
            draft,
            confirmed_revision=digest({"draft": draft.id, "context": context.digest()}),
            confirmed_at=datetime.now(UTC),
            confirmed_by=user or draft.created_by,
            phase="confirming",
        )
        return self._finish_confirmation(draft)

    def _finish_confirmation(self, draft: ContextDraft) -> ContextDraft:
        self._open(draft.project_id)
        if draft.phase == "stale":
            raise ContextChanged(draft.id)
        if not draft.confirmed_revision or not draft.confirmed_at:
            raise ContextError("확정 기록이 올바르지 않습니다.")
        try:
            self.revision(draft.project_id, draft.source_id, draft.confirmed_revision)
        except Exception as error:
            if not missing(error):
                raise
            context = BoundContext.model_validate_json(self.artifacts.get_json(draft.body_key))
            revision = Revision(
                id=draft.confirmed_revision,
                project_id=draft.project_id,
                source_id=draft.source_id,
                created_at=draft.confirmed_at,
                created_by=draft.confirmed_by,
                context=context,
            )
            self.artifacts.put_json(
                revision_key(draft.project_id, draft.source_id, revision.id),
                revision.model_dump_json(),
            )
        try:
            self._configure(draft)
        except ContextChanged:
            self._save(draft, phase="stale", error="다른 자료 검토가 먼저 확정되었습니다.")
            raise
        if draft.phase != "confirming":
            return draft
        try:
            return self._save(draft, phase="confirmed")
        except ContextChanged:
            current = self.get(draft.project_id, draft.id)
            if (
                current.confirmed_revision == draft.confirmed_revision
                and current.phase == "confirmed"
            ):
                return current
            raise

    def _configure(self, draft: ContextDraft) -> None:
        self._open(draft.project_id)
        head = self.records.head(draft.project_id, draft.source_id)
        if (
            head
            and head.draft_id == draft.id
            and head.configured_revision == draft.confirmed_revision
        ):
            return
        self.records.put_head(
            ContextHead(
                project_id=draft.project_id,
                source_id=draft.source_id,
                draft_id=draft.id,
                configured_revision=draft.confirmed_revision,
                catalog_key=draft.catalog_key,
            ),
            draft.head_version,
        )

    def capture_ready(self, source: Source) -> str | None:
        """Return a draft when initial automatic analysis should wait for review."""
        if not source.capture:
            return None
        pending = next(
            (
                d
                for d in self.records.list(source.project_id)
                if d.source_id == source.id
                and d.phase in {"ready", "waiting_catalog", "review"}
                and not d.confirmed_revision
            ),
            None,
        )
        if pending:
            if pending.phase != "review" or pending.catalog_key != source.capture.catalog_key:
                return self._bind_captured(pending, source)
            return pending.id
        head = self.records.head(source.project_id, source.id)
        if head and source.capture and head.catalog_key != source.capture.catalog_key:
            previous = self.get(source.project_id, head.draft_id)
            draft = self.create(
                source.project_id,
                previous.created_by,
                previous.materials,
                "capture:" + source.id + ":" + source.capture.catalog_key,
                source.id,
            )
            # The same pinned materials need only a new physical mapping. Re-reading
            # hundreds of MB of originals here would run inside the capture API's timeout.
            if draft.phase == "waiting_documents":
                draft = self._save(
                    draft,
                    material_refs=previous.material_refs,
                    body_key=previous.body_key,
                    match_key=previous.match_key,
                    phase="ready",
                )
            if draft.phase == "ready":
                return self._bind_captured(draft, source)
            return draft.id
        return None

    def _bind_captured(self, draft: ContextDraft, source: Source) -> str | None:
        """A description failure cannot turn a completed data import into a failed import."""
        try:
            self.bind_source(draft, source)
        except ContextChanged:
            pass
        except Exception as error:
            log.warning("source_context.binding_failed type=%s", type(error).__name__)
            message = (
                str(error)
                if isinstance(error, ContextError)
                else "자료 대조를 완료하지 못했습니다. 자료 준비를 다시 시도해 주세요."
            )
            with contextlib.suppress(ContextChanged):
                self._save(draft, phase="failed", error=message, lease="", lease_until=None)
        current = self.records.get(draft.project_id, draft.id)
        return None if current and current.phase == "cancelled" else draft.id

    def plan_analysis(
        self, project: str, id: str, revision: str, begin: Callable[..., Any]
    ) -> dict[str, Any]:
        draft = self.get(project, id)
        if draft.confirmed_revision != revision or not revision:
            raise ContextChanged(id)
        draft = self._finish_confirmation(draft)
        self._configure(draft)
        source = self.sources.get(project, draft.source_id)
        if not source or not source.capture or source.capture.catalog_key != draft.catalog_key:
            raise ContextError("확정 후 데이터 구조가 바뀌었습니다. 다시 검토해 주세요.")
        if not draft.analysis_id:
            draft = self._save(
                draft,
                analysis_id="analysis-context-" + stable_id(draft.id, revision, str(draft.attempt)),
                phase="analyzing",
            )
        self.records.put_run(
            ContextRun(
                project_id=project,
                run_id=draft.analysis_id,
                source_id=source.id,
                revision=revision,
                catalog_key=draft.catalog_key,
            )
        )
        active = self.knowledge.active(project)
        existing = (
            any(t.source_id == source.id for t in load_snapshot(self.artifacts, active).tables)
            if active
            else False
        )
        run = begin(source, draft.analysis_id, existing)
        return {"analysis": {"project_id": project, "run_id": run.id}}

    def retry_analysis(self, draft: ContextDraft) -> ContextDraft:
        return self._save(
            draft, analysis_id="", phase="confirmed", attempt=draft.attempt + 1, error=""
        )

    def mark_applying(self, draft: ContextDraft) -> ContextDraft:
        if draft.phase == "analyzing":
            return draft
        if draft.phase not in {"confirmed", "applied"} or not draft.confirmed_revision:
            raise ContextError("확정한 자료만 분석에 반영할 수 있습니다.")
        return self._save(draft, phase="analyzing", error="")

    def retry_scheduling(self, draft: ContextDraft) -> ContextDraft:
        # Keep the run ID: starting the analysis with the same ID is idempotent even
        # when the scheduler's earlier response was lost after it actually started.
        return self._save(draft, attempt=draft.attempt + 1, error="", phase="confirmed")

    def fail_job(self, project: str, id: str, attempt: int) -> None:
        draft = self.get(project, id)
        if draft.attempt != attempt or draft.phase in {"applied", "stale", "cancelled"}:
            return
        if draft.confirmed_revision:
            with contextlib.suppress(ContextChanged):
                self._save(draft, error="분석 시작 작업을 완료하지 못했습니다. 다시 시도해 주세요.")
        else:
            self.fail(project, id, "설명 자료 작업을 완료하지 못했습니다. 다시 시도해 주세요.")

    def cancel(self, project: str, id: str, version: int) -> ContextDraft:
        draft = self.get(project, id)
        if draft.version != version or draft.confirmed_revision:
            raise ContextChanged(id)
        return self._save(draft, phase="cancelled", lease="", lease_until=None)

    def uses_document(self, project: str, document: str) -> bool:
        return any(
            any(m.document_id == document for m in d.materials)
            and (d.confirmed_revision or d.phase not in {"failed", "stale", "cancelled"})
            for d in self.records.list(project)
        )
