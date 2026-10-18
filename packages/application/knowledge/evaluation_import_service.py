"""Owner-scoped registration drafts; only an explicit editor action publishes references."""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from application.documents.document_store import DocumentFiles
from application.knowledge.evaluation_import_models import (
    FORMATS,
    MAX_FILES,
    DraftReference,
    ImportDraft,
    ImportFile,
    ImportSession,
)
from application.knowledge.evaluation_import_store import ImportRepository
from application.knowledge.evaluation_models import ReferenceCase, ReferenceInput
from application.knowledge.evaluation_store import EvaluationConflict, EvaluationRepository
from application.projects.access import Role, require_whole_data
from application.projects.repository import ProjectRepository

# How long a turn holds its session without renewing it (held).
LEASE = timedelta(minutes=4)


class Registration:
    def __init__(
        self,
        sessions: ImportRepository,
        references: EvaluationRepository | None,
        files: DocumentFiles,
        projects: ProjectRepository,
        remember_source: Callable[[str, str, str], object] | None = None,
    ) -> None:
        self.sessions, self.references, self.files, self.projects = (
            sessions,
            references,
            files,
            projects,
        )
        self.remember_source = remember_source

    def owned(self, project_id: str, id: str, user: str) -> ImportSession:
        require_whole_data(self.projects, project_id, user, Role.EDITOR)
        session = self.sessions.get(project_id, id)
        if session is None or session.user != user:
            raise LookupError("등록 대화를 찾을 수 없습니다.")
        if (
            session.status in {"thinking", "registering"}
            and session.lease_until
            and session.lease_until < datetime.now(UTC)
        ):
            session.status, session.task_id = "failed", ""
            session.error = "등록 작업이 중단되었습니다. 저장된 초안부터 계속할 수 있습니다."
            self.write(session)
        return session

    def create(self, project_id: str, user: str) -> ImportSession:
        require_whole_data(self.projects, project_id, user, Role.EDITOR)
        now = datetime.now(UTC)
        session = ImportSession(
            id=f"import-{now:%Y%m%d%H%M%S}-{uuid4().hex[:12]}",
            project_id=project_id,
            user=user,
            created_at=now,
            updated_at=now,
        )
        self.sessions.save(session, 0)
        return session

    def write(self, session: ImportSession) -> None:
        require_whole_data(self.projects, session.project_id, session.user, Role.EDITOR)
        session.updated_at = datetime.now(UTC)
        self.sessions.save(session, session.revision)

    @staticmethod
    def idle(session: ImportSession, revision: int) -> None:
        if session.revision != revision:
            raise EvaluationConflict("등록 초안이 바뀌었습니다. 최신 내용을 다시 확인하세요.")
        if session.status in {"thinking", "registering"}:
            raise EvaluationConflict("앞의 작업을 마친 뒤 변경할 수 있습니다.")

    def add_file(self, session: ImportSession, name: str, media_type: str, size: int) -> ImportFile:
        self.idle(session, session.revision)
        format_ = name.rsplit(".", 1)[-1].lower()
        if format_ not in FORMATS:
            raise ValueError("xlsx, csv, tsv, pdf, docx, txt, md 파일을 사용하세요.")
        pending = next(
            (f for f in session.files if f.name == name and f.size == size and not f.ready), None
        )
        if pending is not None:
            return pending
        if len(session.files) >= MAX_FILES:
            raise ValueError("한 대화에는 파일을 5개까지 추가할 수 있습니다.")
        if sum(f.size for f in session.files) + size > 8 * 1024**2:
            raise ValueError("한 대화의 파일 합계는 8 MiB까지입니다. 나누어 추가해 주세요.")
        id = f"file-{uuid4().hex[:16]}"
        file = ImportFile(
            id=id,
            name=name,
            format=format_,
            media_type=media_type,
            size=size,
            key=f"projects/{session.project_id}/evaluation-imports/{session.id}/files/{id}.{format_}",
        )
        session.files.append(file)
        self.write(session)
        return file

    def finish_file(self, session: ImportSession, id: str) -> ImportFile:
        self.idle(session, session.revision)
        file = next((f for f in session.files if f.id == id), None)
        if file is None:
            raise LookupError("이 대화의 파일을 찾을 수 없습니다.")
        if file.ready:
            return file
        stored = self.files.stat(file.key)
        if stored is None or stored.size != file.size:
            raise ValueError("파일이 모두 업로드되지 않았거나 크기가 다릅니다.")
        file.ready, file.version = True, stored.version
        file.digest = hashlib.sha256(self.files.read(file.key, file.version)).hexdigest()
        self.write(session)
        return file

    def begin(self, session: ImportSession, status: str) -> str:
        self.idle(session, session.revision)
        session.status = "thinking" if status == "thinking" else "registering"
        session.task_id = uuid4().hex
        session.lease_until = datetime.now(UTC) + LEASE
        session.error = ""
        self.write(session)
        return session.task_id

    def held(self, session: ImportSession, task: str) -> None:
        """The turn still owns the session; its lease is renewed while it runs, so one
        model call outlasting the turn's own limit cannot let the lease lapse under it
        (2026-10-18: a 244 s call past the 4-minute lease lost the drafts it wrote)."""
        current = self.owned(session.project_id, session.id, session.user)
        if not task or current.task_id != task or current.revision != session.revision:
            raise EvaluationConflict("등록 작업이 취소되었거나 다른 요청에서 바뀌었습니다.")
        now = datetime.now(UTC)
        if current.lease_until and current.lease_until - now < LEASE / 2:
            current.lease_until = now + LEASE
            self.write(current)
            session.revision, session.lease_until = current.revision, current.lease_until

    def edit(
        self,
        session: ImportSession,
        id: str,
        revision: int,
        reference: DraftReference,
        sql_confirmed: bool,
    ) -> ImportDraft:
        self.idle(session, session.revision)
        old = next((d for d in session.drafts if d.id == id), None)
        if old is None or old.revision != revision or old.registered_case_id:
            raise EvaluationConflict("기준 초안이 바뀌었거나 이미 등록되었습니다.")
        # The original observation and location survive edits to the expected answer.
        for name in ("observed_sql", "observed_outcome", "origin_document", "source_location"):
            setattr(reference, name, getattr(old.reference, name))
        updated = old.model_copy(
            update={
                "reference": reference,
                "questions": [],
                "reviewed": True,
                "sql_confirmed": sql_confirmed,
                "revision": old.revision + 1,
            }
        )
        session.drafts = [updated if d.id == id else d for d in session.drafts]
        self.write(session)
        return updated

    def register(self, session: ImportSession, selected: dict[str, int]) -> list[str]:
        if self.references is None:
            raise EvaluationConflict("등록 도우미는 기준 질문을 게시할 수 없습니다.")
        chosen = [d for d in session.drafts if d.id in selected]
        if len(chosen) != len(selected) or not chosen:
            raise ValueError("등록할 기준 초안을 선택하세요.")
        for draft in chosen:
            if draft.revision != selected[draft.id] or draft.problems():
                raise EvaluationConflict("선택한 초안이 바뀌었거나 확인할 내용이 남았습니다.")
        task = self.begin(session, "registering")
        written: list[str] = []
        try:
            for draft in chosen:
                self.held(session, task)
                if draft.registered_case_id:
                    written.append(draft.registered_case_id)
                    continue
                id = (
                    "case-import-"
                    + hashlib.sha256(f"{session.id}:{draft.id}".encode()).hexdigest()[:24]
                )
                existing = self.references.case(session.project_id, id)
                reference = draft.reference.reference()
                if existing is None:
                    if self.remember_source and reference.origin_document:
                        file = next((f for f in session.files if f.id == draft.source_file), None)
                        self.remember_source(
                            session.project_id,
                            reference.origin_document,
                            file.digest if file else "",
                        )
                    now = datetime.now(UTC)
                    existing = ReferenceCase(
                        **reference.model_dump(),
                        id=id,
                        project_id=session.project_id,
                        revision=1,
                        created_by=session.user,
                        updated_by=session.user,
                        updated_at=now,
                    )
                    self.references.save_case(existing, 0)
                elif any(
                    getattr(existing, name) != getattr(reference, name)
                    for name in ReferenceInput.model_fields
                ):
                    draft.registered_case_id = existing.id
                    raise EvaluationConflict(
                        "이미 등록된 기준과 달라졌습니다. 기준 질문 목록에서 수정하세요."
                    )
                draft.registered_case_id = existing.id
                draft.reviewed = True
                written.append(existing.id)
            session.status, session.task_id = "idle", ""
            self.write(session)
            return written
        except Exception:
            session.status, session.task_id = "failed", ""
            session.error = (
                "일부 기준을 등록하지 못했습니다. 등록된 항목을 보존했고 "
                "나머지를 다시 선택할 수 있습니다."
            )
            self.write(session)
            raise
