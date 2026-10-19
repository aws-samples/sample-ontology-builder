"""Read reference files and prepare drafts without running SQL or publishing knowledge."""

import hashlib
import threading
import time
from typing import Any

from botocore.config import Config
from pydantic import BaseModel, ConfigDict, Field
from strands import Agent, tool
from strands.hooks import BeforeModelCallEvent, HookProvider, HookRegistry
from strands.models import BedrockModel, CacheConfig

from adapters.models.bedrock import drop_foreign_key
from application.knowledge.evaluation_import_models import (
    MAX_DRAFTS,
    DraftReference,
    ImportDraft,
    ImportSession,
    ImportSource,
)
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_models import EvaluationCheck
from core.untrusted import RULE

SYSTEM = (
    """You help a person register evaluation reference questions for Knoria.
Read uploaded sheets/documents or the user's conversation. Preserve categories, difficulty,
original question numbers, source locations and existing O/X/N/A observations. A summary's
reported count may exceed the rows actually supplied: say what you actually read; never invent rows.
An executed SQL and an observed answer are historical observations, not independent gold.
In particular, X/incorrect SQL, commented-out or abbreviated SQL, and SQL whose results have not
been checked must not become a required sql_result check. Put them in observed_sql and ask for
an independently checked reference. O does not by itself approve a query as gold.
Prepare clear expectations: status, contains, not_contains, number/range, row_count, sql_result,
latency in milliseconds, scan_bytes, rubric or semantic meaning. At least one required positive
expectation about content or results accompanies status/performance/negative checks.
When the expected answer is a refusal (the data cannot be viewed, the person has no permission,
the data does not exist), set expects_refusal and keep a required status check not_answerable
beside the check of its reason; without it a correct refusal fails on its status alone.
Status=answered alone does not establish correctness. If only status or performance is known,
keep the draft incomplete and ask which content or result would make the answer correct.
Do not invent expected numerical values or a reference date. Ask about ambiguous dates,
DB/table scope, and correctness criteria. Preserve N/A as not_applicable, not a failed answer.
Do not change the user's question to fit an answer. Keep source_file and source_location exactly
as read. Read source chunks until all relevant rows are covered or state the omitted range.
Save drafts in small batches: at most 8 per propose_cases call, fewer when expected answers are
long. Each call is saved; continue with the next rows in the next call. When continuing, skip
the rows in drafted_locations and read from the first row not yet drafted.
For conversational requests, create drafts without a file source. For later edits read the draft
and use its existing id. A new or edited draft remains model_proposal provenance.
Tools only save private drafts. The person inspects them and explicitly registers selected ones
in the UI; you cannot publish references, run SQL, evaluate answers, or change production knowledge.
Use concise Korean unless the user uses another language. Ask focused questions rather than
printing every draft in chat; the UI displays them. End by stating created/updated counts and what
still needs confirmation. Keep observed facts and proposed expectations distinct.
"""
    + RULE
)


class ProposedDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default="", max_length=100)
    source_file: str = Field(default="", max_length=100)
    source_location: str = Field(default="", max_length=200)
    reference: DraftReference
    questions: list[str] = Field(default=[], max_length=8)
    # A reference whose expected answer refuses: a refusal is not_answerable, which the
    # draft's checks must say (evaluation_checks.overall).
    expects_refusal: bool = Field(
        default=False,
        description=(
            "The expected answer is a refusal: the data cannot be viewed, no permission, "
            "or the data does not exist."
        ),
    )


def with_refusal_status(reference: DraftReference) -> DraftReference:
    """`reference`, expecting a refusal, with the required status check that says so. An
    answer that is not answered fails unless a required status check passes
    (evaluation_checks.overall): without one a correct refusal fails on its status."""
    statuses = [c for c in reference.checks if c.kind == "status"]
    if any(c.value != "not_answerable" for c in statuses):
        raise ValueError(
            "기대 답변이 거절인데 다른 답변 상태 기준이 있습니다. not_answerable로 고쳐 주세요."
        )
    if any(c.required for c in statuses):
        return reference
    checks = [c for c in reference.checks if c.kind != "status"]
    status = EvaluationCheck(kind="status", value="not_answerable")
    if len(checks) >= 12:
        raise ValueError("기준은 12개까지입니다. 거절 상태 기준을 넣을 자리를 비워 주세요.")
    return reference.model_copy(update={"checks": [status, *checks]})


# Drafts one propose_cases call may carry. Each draft repeats its expected answer in its
# checks: 25 long ones passed the 10,000 output tokens (2026-10-18, a 51-row sheet whose
# answers ran to 1,200 characters), the call was cut off and nothing was saved.
PROPOSE_AT_ONCE = 8


class CallBudget(HookProvider):
    def __init__(self) -> None:
        self.calls, self.started = 0, time.monotonic()

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self.before)

    def before(self, event: BeforeModelCallEvent) -> None:
        self.calls += 1
        if self.calls > 12 or time.monotonic() - self.started > 180:
            event.cancel = "This turn reached its budget. Saved drafts are retained."


class Desk:
    def __init__(
        self,
        services: Registration,
        session: ImportSession,
        task: str,
        sources: dict[str, ImportSource],
        files_only: bool = False,
    ) -> None:
        self.services, self.session, self.task, self.sources = services, session, task, sources
        self.files_only = files_only
        self.changed: set[str] = set()
        self._lock = threading.RLock()

    def check(self) -> None:
        self.services.held(self.session, self.task)

    def source(self, id: str, offset: int = 0) -> dict[str, Any]:
        self.check()
        if id not in self.sources or offset < 0:
            raise ValueError("이 대화에서 읽을 수 있는 파일이 아닙니다.")
        source = self.sources[id]
        rows: list[dict[str, Any]] = []
        size = 0
        for row in source.rows[offset : offset + 30]:
            if rows and size + len(row.text) > 40_000:
                break
            rows.append(row.model_dump())
            size += len(row.text)
        return {
            "file_id": id,
            "name": source.name,
            "rows": rows,
            "next": offset + len(rows) if offset + len(rows) < len(source.rows) else None,
            "partial_source": source.clipped,
            "vision": source.vision,
        }

    def propose(self, inputs: list[ProposedDraft]) -> dict[str, Any]:
        with self._lock:
            return self._propose(inputs)

    def _propose(self, inputs: list[ProposedDraft]) -> dict[str, Any]:
        self.check()
        if not 1 <= len(inputs) <= PROPOSE_AT_ONCE:
            raise ValueError(f"한 번에 {PROPOSE_AT_ONCE}개 이하의 초안을 작성하세요.")
        drafts = {d.id: d for d in self.session.drafts}
        changed = set()
        for supplied in inputs:
            reference = supplied.reference
            if supplied.expects_refusal:
                reference = with_refusal_status(reference)
            reference.reference_source = "model_proposal"
            reference.archived, reference.origin_question = False, ""
            reference.origin_document, reference.source_location = "", ""
            quote = ""
            questions = list(supplied.questions)
            if self.files_only and not supplied.source_file:
                raise ValueError(
                    "파일에서 가져온 질문에는 원문의 파일과 행·페이지 위치가 필요합니다."
                )
            if supplied.source_file:
                source = self.sources.get(supplied.source_file)
                if source is None:
                    raise ValueError("이 대화에서 읽은 파일을 지정하세요.")
                row = (
                    next((r for r in source.rows if r.location == supplied.source_location), None)
                    if source
                    else None
                )
                if row is None:
                    raise ValueError("실제로 읽은 시트·행·페이지 위치를 지정하세요.")
                if (
                    self.files_only
                    and not source.vision
                    and (
                        " ".join(reference.question.casefold().split())
                        not in " ".join(row.text.casefold().split())
                    )
                ):
                    raise ValueError(
                        "원문 질문을 그대로 옮겨 주세요. 질문의 뜻을 바꾸어 만들지 않습니다."
                    )
                quote = row.text[:2000]
                if row.observed_outcome != "unknown":
                    reference.observed_outcome = row.observed_outcome
                if row.observed_sql:
                    reference.observed_sql = row.observed_sql
                reference.origin_document = f"evaluation-import:{self.session.id}/{source.file_id}"
                reference.source_location = f"{source.name} · {row.location}"
                if row.clipped:
                    questions.append("원문 일부가 잘려 전체 내용을 확인해야 합니다.")
                if source.vision:
                    questions.append("이미지에서 읽은 질문과 기준을 원문 페이지에서 확인해 주세요.")
            elif supplied.source_location:
                raise ValueError("파일 없는 출처 위치를 만들 수 없습니다.")
            if supplied.id and supplied.id not in drafts:
                raise ValueError("수정할 초안 ID가 이 대화에 없습니다.")
            id = (
                supplied.id
                or "draft-"
                + hashlib.sha256(
                    f"{supplied.source_file}:{supplied.source_location}:{reference.question}".encode()
                ).hexdigest()[:20]
            )
            old = drafts.get(id)
            if old and old.registered_case_id:
                raise ValueError("이미 등록한 기준은 기준 질문 목록에서 수정하세요.")
            drafts[id] = ImportDraft(
                id=id,
                revision=old.revision + 1 if old else 1,
                reference=reference,
                source_file=supplied.source_file,
                source_location=supplied.source_location,
                source_quote=quote,
                questions=questions[:8],
                reviewed=False,
                sql_confirmed=False,
            )
            changed.add(id)
        if len(drafts) > MAX_DRAFTS:
            raise ValueError("한 등록 대화에는 초안을 200개까지 준비할 수 있습니다.")
        self.session.drafts = list(drafts.values())
        self.services.write(self.session)
        self.changed.update(changed)
        return {
            "saved": len(inputs),
            "drafts": [
                {"id": d.id, "question": d.reference.question, "needs_confirmation": d.problems()}
                for id, d in drafts.items()
                if id in self.changed
            ],
        }


def build_agent(desk: Desk, model_id: str, region: str, model: Any = None) -> Agent:
    @tool
    def read_source(file_id: str, offset: int = 0) -> dict[str, Any]:
        """Read this conversation's file as located rows. Continue using next until done."""
        return desk.source(file_id, offset)

    @tool
    def list_drafts(offset: int = 0) -> dict[str, Any]:
        """List draft ids, questions and missing information; get_draft reads one in full."""
        desk.check()
        if offset < 0:
            raise ValueError("offset must be non-negative")
        return {
            "drafts": [
                {
                    "id": d.id,
                    "question": d.reference.question,
                    "issues": d.problems(),
                    "registered": bool(d.registered_case_id),
                }
                for d in desk.session.drafts[offset : offset + 25]
            ],
            "total": len(desk.session.drafts),
        }

    @tool
    def get_draft(id: str) -> dict[str, Any]:
        """Read a private draft before changing its expected result."""
        desk.check()
        found = next((d for d in desk.session.drafts if d.id == id), None)
        if found is None:
            raise ValueError("draft not found")
        return found.model_dump(mode="json")

    @tool
    def propose_cases(cases: list[ProposedDraft]) -> dict[str, Any]:
        """Create or update at most 8 private reference drafts (fewer when expected answers
        are long); each call saves, so continue with the next rows. Never publishes them.
        Keep executed SQL in observed_sql. For updates use the current draft id.
        Set expects_refusal when the expected answer refuses (cannot view, no permission,
        data absent): the draft then requires status not_answerable.
        List unresolved questions rather than inventing dates or expected answers.
        """
        return desk.propose([ProposedDraft.model_validate(c) for c in cases])

    if model is None:
        drop_foreign_key()
    return Agent(
        model=model
        or BedrockModel(
            model_id=model_id,
            region_name=region,
            max_tokens=10000,
            cache_config=CacheConfig(strategy="auto"),
            boto_client_config=Config(
                connect_timeout=5,
                read_timeout=60,
                retries={"mode": "standard", "total_max_attempts": 1},
            ),
        ),
        system_prompt=SYSTEM,
        tools=[read_source, list_drafts, get_draft, propose_cases],
        hooks=[CallBudget()],
        callback_handler=None,
    )
