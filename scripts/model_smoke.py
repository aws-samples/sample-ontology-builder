"""Send the configured model every request the code sends it, exactly, and read its answers
as the code does.

Unit tests answer with a fake model, so a request the real model refuses (a sampling
parameter it no longer takes, a token limit above its own, a tool schema it cannot take)
passes them. Each path that calls Converse runs here on small synthetic inputs with a
client that only records the request; each recorded request is then sent to the model
unchanged but for its model id, and the tool input it answers with is validated by the
model the path validates it with. The steward and evaluator are built as served and run
one turn with their actual tool specs. The evaluator reads a synthetic scanned PDF and
prepares a private draft; it has no production stores. A Converse or BedrockModel call
site in the source that no path here reached fails the full check.

The history probes additionally continue actual model responses through tool switching,
compaction and composition. Their preparation calls enable adaptive/max thinking to
obtain real signatures; subsequent requests use the product's normal settings. They
cannot be replaced by the single recorded-request replay.

    mise exec -- uv run python scripts/model_smoke.py [--model MODEL_ID] [--path NAME ...]
"""

import argparse
import ast
import asyncio
import contextlib
import copy
import os
import pathlib
import struct
import sys
import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from fractions import Fraction
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

import boto3
from botocore.exceptions import ClientError
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from prompt_ab import unnamed
from strands.models import BedrockModel

import knoria_evaluator.agent as evaluator
import knoria_steward.agent as steward
from adapters.models import document_pipeline as model_reading
from adapters.models import evaluation as grading
from adapters.models.answer_coverage import Coverage, review_coverage
from adapters.models.document_embeddings import DocumentEmbeddings
from adapters.models.evaluation_diagnosis import ModelDiagnoses, diagnose_cases
from adapters.models.expansion import SemanticComparison, compare_candidates
from application.artifacts import InMemoryArtifactStore
from application.documents.document_store import InMemoryDocumentFiles
from application.knowledge import answer_fix, evaluation_checks, term_meanings
from application.knowledge.evaluation_control import EvaluationControl
from application.knowledge.evaluation_import_models import ImportSession
from application.knowledge.evaluation_import_service import Registration
from application.knowledge.evaluation_import_store import InMemoryImportRepository
from application.knowledge.evaluation_improvement_models import GeneratorCase, Observation
from application.knowledge.evaluation_models import EvaluationCheck, EvaluationRun
from application.knowledge.evaluation_store import InMemoryEvaluationRepository
from application.knowledge.expansion_models import Candidate
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from application.knowledge.translation import Translation
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions import answer_wording, gap_queue
from core.analysis import held_names, interpret
from core.analysis.keys_held import HeldKeys
from core.analysis.link_relationships import CODES_ALONE
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.documents import (
    about,
    bearings,
    example_checks,
    extract,
    header_roles,
    links,
    open_answers,
    overview,
    page_tools,
    pages,
    reading,
    same_questions,
)
from core.documents.bundle_reading import read_bundle_document
from core.documents.model import DocumentStatement, Evidence, Segment
from core.documents.open_answers import Picked, Pool, Question, Said
from core.documents.prepare import prepare
from core.documents.same_questions import Answered, Asked
from core.knowledge import definition_structure, hierarchy, reference_readings, translate
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    UnconfirmedPair,
)
from core.query import (
    direct,
    document_calculation,
    document_repeats,
    document_uncounted,
    document_units,
    intent,
    linking,
    measurement_source,
    review,
    shapes,
    sparql,
    terms,
)
from core.query.answer import Answer
from core.query.spec import Clarification, Dimension, Measure, QuerySpec
from core.query.tooluse import decoded
from core.sources.catalog import Column, Table
from knoria_evaluator.conversation import turn as registration_turn
from knoria_steward.desk import Desk

if TYPE_CHECKING:
    from core.response_language import ResponseLanguage

ROOT = pathlib.Path(__file__).resolve().parent.parent


def review_candidate(name: str) -> Candidate:
    return Candidate(
        id=name,
        project_id="synthetic",
        case_id="review-" + name,
        kind="term",
        target=name,
        scope={},
        canonical_key=name,
        payload_key="",
        label=name,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        updated_at=datetime(2026, 10, 1, tzinfo=UTC),
    )


SOURCES = [
    ROOT / "packages" / "core",  # the folder is the package; its tests/ are not sources
    ROOT / "packages" / "application",
    ROOT / "packages" / "adapters",
    *(p / "src" for p in (ROOT / "packages" / "apps").iterdir() if (p / "src").is_dir()),
]
MODEL_CALLS = {"converse", "converse_stream", "invoke_model", "invoke_model_with_response_stream"}
# The clients every replayed request is sent through (adapters.models.bedrock.model_client;
# the document pipeline's counting pass-through): their calls are the paths' own, asked
# here for real, not paths of their own.
CLIENT = ROOT / "packages" / "adapters" / "models" / "forced_tool.py"
CLIENTS = {
    CLIENT,
    ROOT / "packages" / "application" / "documents" / "counted_client.py",
    # Pass-throughs every question's client is wrapped in: its observation, its stop, and
    # what was asked ahead of it.
    ROOT / "packages" / "adapters" / "models" / "observed.py",
    ROOT / "packages" / "core" / "stopping.py",
    ROOT / "packages" / "application" / "questions" / "ahead.py",
}
TODAY = date(2026, 7, 31)

# Synthetic knowledge: two tables and their join, one metric, one concept.
SALES = TableKnowledge(
    id="dw.sales",
    source_id="smoke",
    database="dw",
    name="sales",
    label="결제",
    role="event",
    newest_date="2026-07-30",
    columns=[
        ColumnKnowledge(name="paid_at", type="timestamp", label="결제 시각", role="time"),
        ColumnKnowledge(name="country_cd", type="string", label="국가", role="code"),
        ColumnKnowledge(name="user_id", type="string", label="사용자", role="identifier"),
        ColumnKnowledge(name="amount", type="double", label="결제 금액", role="measure"),
    ],
)
COUNTRY = TableKnowledge(
    id="meta.country",
    source_id="smoke",
    database="meta",
    name="country",
    label="국가",
    role="dimension",
    names={"country_cd": "country_nm"},
    columns=[
        ColumnKnowledge(name="country_cd", type="string", role="identifier"),
        ColumnKnowledge(name="country_nm", type="string", label="국가명", role="attribute"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="smoke",
    version=1,
    created_at=datetime(2026, 7, 31, tzinfo=UTC),
    analysis_runs=[],
    tables=[SALES, COUNTRY],
    joins=[
        JoinKnowledge(
            id="j1",
            child_table="dw.sales",
            parent_table="meta.country",
            pairs=[("country_cd", "country_cd")],
            cardinality="N:1",
            inner_safe=True,
        )
    ],
    code_domains=[],
    concepts=[Concept(name="user", label="사용자")],
    metrics=[
        MetricKnowledge(
            id="dw.sales.revenue",
            name="revenue",
            label="매출",
            table="dw.sales",
            aggregation="sum",
            target_column="amount",
            time_column="paid_at",
        )
    ],
)
QUESTION = "7월 국가별 매출"
SQL = (
    "SELECT c.country_nm, SUM(s.amount) AS revenue FROM dw.sales s "
    "JOIN meta.country c ON s.country_cd = c.country_cd GROUP BY 1"
)
PAGE_TEXT = "환불 정책\n결제 후 7일 이내에 환불을 요청할 수 있다. 담당: 운영팀."
# A docs-site Markdown file, its shortcodes rendered away and its pictures not uploaded.
# A synthetic table of a document collection: its rows, grouped by the column that
# repeats as a record identifier (core.documents.bundle_tables.RowGroups).
COLLECTION_TABLE = (
    "요청번호,일시,내용\n"
    "REQ-1001,2026-01-02,새 계정 신청이 접수되었습니다.\n"
    "REQ-1001,2026-01-03,담당자가 신청 내용을 확인했습니다.\n"
    "REQ-1002,2026-01-02,비밀번호 재설정을 요청했습니다.\n"
    "REQ-1002,2026-01-04,재설정 안내를 보냈습니다.\n"
).encode()

MARKDOWN_TEXT = """# 대시보드 개요

**Note:** 대시보드는 1분마다 새로 고친다.

{{< image-block src="dashboard-main.jpg" alt="대시보드 메인 화면" >}}

```text
{{< note >}}코드 안의 숏코드는 그대로 둔다{{< /note >}}
```"""

TABLE = Table(
    database="dw",
    name="sales",
    columns=[
        Column(name="paid_at", type="timestamp"),
        Column(name="amount", type="double"),
        # An exclusion flag (whom it is about is asked) and a measured "no value" marker.
        Column(name="test_account_yn", type="string", description="테스트 계정 여부"),
        Column(name="memo_cd", type="string"),
    ],
)
PROFILE = TableProfile(
    database="dw",
    table="sales",
    status="profiled",
    partition_rows=100,
    sample_rows=100,
    columns=[
        ColumnProfile(
            name="paid_at",
            type="timestamp",
            non_null=100,
            distinct=100,
            values_complete=False,
            values=[ValueCount(value="2026-07-01 10:00:00", count=1)],
        ),
        ColumnProfile(
            name="amount",
            type="double",
            non_null=100,
            distinct=2,
            values_complete=True,
            values=[ValueCount(value="1000.0", count=60), ValueCount(value="5000.0", count=40)],
        ),
        ColumnProfile(
            name="test_account_yn",
            type="string",
            non_null=100,
            distinct=2,
            values_complete=True,
            values=[ValueCount(value="N", count=97), ValueCount(value="Y", count=3)],
        ),
        ColumnProfile(
            name="memo_cd",
            type="string",
            non_null=100,
            distinct=3,
            values_complete=True,
            values=[
                ValueCount(value="A1", count=40),
                ValueCount(value="_", count=30),
                ValueCount(value="B2", count=30),
            ],
        ),
    ],
)


def png(width: int = 200, height: int = 100) -> bytes:
    """A blank white page image."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    rows = b"".join(b"\x00" + b"\xff" * (width * 3) for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def page_image() -> bytes:
    """A page with a line of text in its upper half, for a region read."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (800, 400), "white")
    ImageDraw.Draw(image).text(
        (30, 60),
        "Refunds: within 7 days of payment.",
        font=ImageFont.load_default(size=28),
        fill="black",
    )
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def site(frame: Any) -> str:
    where = pathlib.Path(frame.f_code.co_filename).resolve().relative_to(ROOT)
    return f"{where}:{frame.f_lineno}"


class Recorder:
    """A Converse client that keeps each request and answers with no content."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.history_note = ""
        self.seed_reasoning = False

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((site(sys._getframe(1)), copy.deepcopy(kwargs)))
        return {
            "output": {"message": {"role": "assistant", "content": []}},
            "usage": {},
            "stopReason": "end_turn",
        }

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((site(sys._getframe(1)), copy.deepcopy(kwargs)))

        class EmptyStream:
            def __iter__(self) -> Any:
                yield {"messageStop": {"stopReason": "end_turn"}}

            def close(self) -> None:
                pass

        return {"stream": EmptyStream()}


class LiveRecorder(Recorder):
    """Observe actual chained provider calls without substituting their replies."""

    def __init__(self, client: Any) -> None:
        super().__init__()
        self.client = client
        self.usages: list[dict[str, Any]] = []

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        if self.seed_reasoning:
            # A trivial synthetic read can legitimately produce no reasoning under
            # the production medium effort. Obtain a real signed fixture explicitly;
            # continuation and composition below use the product's own settings.
            fields = kwargs.get("additionalModelRequestFields", {})
            kwargs = {
                **kwargs,
                "additionalModelRequestFields": {
                    **fields,
                    "thinking": {"type": "adaptive"},
                    "output_config": {**fields.get("output_config", {}), "effort": "max"},
                },
                "inferenceConfig": {**kwargs["inferenceConfig"], "maxTokens": 4096},
            }
        self.calls.append((site(sys._getframe(1)), copy.deepcopy(kwargs)))
        index = len(self.usages)
        self.usages.append({})
        response = self.client.converse_stream(**kwargs)
        source = response["stream"]

        def events() -> Any:
            try:
                for event in source:
                    if usage := event.get("metadata", {}).get("usage"):
                        self.usages[index] = dict(usage)
                    yield event
            finally:
                source.close()

        return {**response, "stream": events()}


Check = Callable[[dict[str, Any]], str]


def tool_input(validate: Callable[[Any], Any], *, name: str = "") -> Check:
    """The forced tool input validated as the path validates it: '' when it holds."""

    def check(response: dict[str, Any]) -> str:
        blocks = response["output"]["message"]["content"]
        tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
        if tool is None:
            return f"no toolUse (stopReason {response.get('stopReason')})"
        if name and tool.get("name") != name:
            return f"expected {name}, got {tool.get('name')}"
        try:
            validate(tool["input"])
        except Exception as error:
            return f"stopReason {response.get('stopReason')}: {error}"[:600]
        return ""

    return check


def page_answer(response: dict[str, Any]) -> str:
    """A page's first answer is its record or a region it reads again first (toolChoice
    auto while it may): each validated as the path validates it."""
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is not None and tool.get("name") == "read_region":
        return tool_input(page_tools.RegionRequest.model_validate, name="read_region")(response)
    return tool_input(pages._Page.model_validate, name="record_page")(response)


def interpretation(model: str) -> Check:
    """interpret reads its answer in _attempt: run that on the model's response."""

    def check(response: dict[str, Any]) -> str:
        prompt = interpret.evidence(TABLE, PROFILE, [], {})
        result = interpret._attempt(TABLE, PROFILE, prompt, lambda _: response, model)
        if result.status != "interpreted" or result.interpretation is None:
            return result.error
        return named(result.interpretation)

    return check


def named(meaning: interpret.TableInterpretation) -> str:
    """What the knowledge names the table and columns by, as the model answered: a short
    name each, not left empty nor its description again ('' when so). A prompt edit that
    drops a field's example can leave it empty with every request still accepted."""
    empty, described = unnamed(meaning)
    if empty or described:
        return f"unnamed {empty}, named by the description {described}"
    return ""


def text(response: dict[str, Any]) -> str:
    blocks = response["output"]["message"]["content"]
    return "" if any(b.get("text", "").strip() for b in blocks) else "no text"


@dataclass
class Path:
    name: str
    run: Callable[[Recorder, str], Any]
    check: Check
    tool: bool = True
    retry: bool = True
    streaming: bool = False
    # A provider signature can only be exercised by continuing the real response.
    # These paths execute against LiveRecorder, not the single-request replay.
    live: bool = False


def _registered_grader(client: Recorder, model: str) -> evaluation_checks.Judge:
    """The grader as a registered run calls it: through its model deadline/cancellation
    wrapper."""
    store = InMemoryEvaluationRepository()
    run = EvaluationRun(
        id="smoke-run",
        project_id="smoke",
        requested_by="smoke",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id=model,
        candidate_model_id=model,
        cases=[],
        today=TODAY,
    )
    store.create_run(run)
    store.claim_run(run.project_id, run.id)
    claimed = store.get_run(run.project_id, run.id)
    assert claimed is not None
    control = EvaluationControl(store, claimed, lambda: 120, lambda _: True)
    return grading.grader(control.client(lambda: client), model)


def grade_reference(client: Recorder, model: str) -> tuple[float, str]:
    """Include the registered runner's model deadline/cancellation wrapper."""
    return _registered_grader(client, model)(
        EvaluationCheck(kind="rubric", value="환불 요청 기한이 7일이라고 설명한다."),
        "환불은 언제까지 요청할 수 있나요?",
        Answer(
            question="환불은 언제까지 요청할 수 있나요?",
            status="answered",
            knowledge_version=1,
            message="결제 후 7일 이내에 환불을 요청할 수 있습니다.",
        ),
    )


def grade_clarification(client: Recorder, model: str) -> tuple[float, str]:
    """An ask-back graded against the open choices its case accepts, through the
    registered runner's wrapper as a run grades it (evaluation_checks.grade_clarification)."""
    asked = "어느 지역의 매출로 볼까요?"
    grade = evaluation_checks.grade_clarification(
        ["지역", "서비스"],
        "매출은 얼마인가요?",
        Answer(
            question="매출은 얼마인가요?",
            status="needs_clarification",
            knowledge_version=1,
            message=asked,
            clarification=Clarification(kind="choice", term="매출", question=asked),
        ),
        _registered_grader(client, model),
    )
    if grade.verdict == "unverified":
        raise AssertionError(grade.reason)
    return grade.score or 0.0, grade.reason


def grade_reference_briefly(client: Recorder, model: str) -> tuple[float, str]:
    """The grader's one retry of a grade cut at its maxTokens: the brief request it sends
    (the first answer cut here, never sent)."""

    class CutOnce:
        def __init__(self) -> None:
            self.cut = False

        def converse(self, **kwargs: Any) -> dict[str, Any]:
            if not self.cut:
                self.cut = True
                return {
                    "output": {"message": {"role": "assistant", "content": [{"text": "{"}]}},
                    "usage": {},
                    "stopReason": "max_tokens",
                }
            # Kept as the recorder keeps a call: at the site that sent it.
            client.calls.append((site(sys._getframe(1)), copy.deepcopy(kwargs)))
            return {
                "output": {"message": {"role": "assistant", "content": []}},
                "usage": {},
                "stopReason": "end_turn",
            }

    return grade_reference(cast(Recorder, CutOnce()), model)


def evaluation_agent_turn(client: Any, model: str) -> Any:
    """A reference evaluation's agent-path call (knoria_api.evaluation_agent): the agent's
    complete response through the run's deadline/cancellation client and its counter
    (Counted, said once as evaluation), the cost not said by the agent model itself."""
    from adapters.models.agent_chat import ClaudeAgentModel
    from application.documents.counted_client import Counted

    store = InMemoryEvaluationRepository()
    run = EvaluationRun(
        id="smoke-agent-run",
        project_id="smoke",
        requested_by="smoke",
        created_at=datetime.now(UTC),
        base_version=1,
        model_id=model,
        candidate_model_id=model,
        cases=[],
        today=TODAY,
    )
    store.create_run(run)
    store.claim_run(run.project_id, run.id)
    claimed = store.get_run(run.project_id, run.id)
    assert claimed is not None
    control = EvaluationControl(store, claimed, lambda: 120, lambda _: True)
    counted = Counted(control.client(lambda: client)(), lambda _response, _model: None)
    asked = "자료에서 등록 전에 필요한 조건을 찾아 줘."
    return asyncio.run(
        ClaudeAgentModel((model,), client=counted, engine=None).complete(
            model, [{"role": "user", "content": [{"text": asked}]}], agent_tools(), 512
        )
    )


def translation_round(client: Any, model_id: str) -> Any:
    """One round of the translation job (application.knowledge.translation) over the smoke's
    knowledge in every language, its batches asked of `client` as the worker asks them."""
    artifacts = InMemoryArtifactStore()
    knowledge = InMemoryKnowledgeRepository()
    projects = InMemoryProjectRepository()
    now = datetime.now(UTC)
    every = ("ko", "en", "ja")
    projects.create(Project(SNAPSHOT.project_id, "smoke", "", now, now, every), "smoke")
    publish_version(
        artifacts, knowledge, SNAPSHOT, origin="smoke", applied="automatic", replaces=None
    )
    return Translation(
        artifacts=artifacts,
        knowledge=knowledge,
        projects=projects,
        translate=lambda items, base: translate.translate(
            items, base, translate.bedrock_invoke(client, model_id)
        ),
        model_id=model_id,
        load_graph=lambda project_id, version: None,
    ).run(SNAPSHOT.project_id)


def listed_tools() -> list[dict[str, Any]]:
    """The shared MCP server's own tool schemas (mcp_contract.server), as its client lists
    them to the first-party agent."""
    from mcp_contract.server import build_server

    # Schemas only: no tool is called, so no API is behind it.
    listed = asyncio.run(build_server(None).list_tools())  # type: ignore[arg-type]
    return [
        {"name": t.name, "description": t.description or "", "inputSchema": t.input_schema}
        for t in listed
    ]


def agent_tools() -> list[dict[str, Any]]:
    """The first-party agent's tools as the model is sent them: the shared MCP server's own
    schemas, its hidden arguments taken out (agent.model_schema)."""
    from mcp_contract.agent import model_schemas

    return list(model_schemas(listed_tools()).values())


def smoke_turn(model_id: str, question: str, messages: list[dict[str, Any]], **fields: Any) -> Any:
    """A turn as the loop runs it (application.questions.agent_models.AgentTurn), not a
    stand-in: a field the loop starts reading is there, with its default."""
    from datetime import timedelta

    from application.questions.agent_models import AgentLimits, AgentTurn
    from application.questions.question_store import AnsweredScope
    from core.query.firewall import EVERYTHING

    now = datetime.now(UTC)
    return AgentTurn(
        id="smoke-turn",
        project_id="smoke",
        user="smoke",
        request_id="request-00000001",
        conversation_id="smoke",
        question=question,
        model_id=model_id,
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        limits=AgentLimits(),
        response_language="ko",
        messages=messages,
        **fields,
    )


def smoke_loop(model: Any, tools: Any, **options: Any) -> Any:
    """The agent loop (application.questions.agent_loop.AgentLoop) over `model`, its turn
    store and checks a no-op: the smoke has no turn table, and nothing cancels its turn."""
    from application.questions.agent_loop import AgentLoop

    async def nothing(*_: Any) -> None:
        pass

    service = SimpleNamespace(save=lambda *_, **__: None)
    loop: Any = AgentLoop(cast(Any, service), model, tools, **options)
    loop.check = loop.checkpoint = nothing
    return loop


def agent_turn(client: Any, model_id: str) -> Any:
    """One of the agent's model calls as it makes them (adapters.models.agent_chat): its
    system prompt, the real tool schemas, tool choice auto."""
    from adapters.models.agent_chat import ClaudeAgentModel

    asked = "이 프로젝트에 어떤 지표가 있는지 알려줘."
    return asyncio.run(
        ClaudeAgentModel((model_id,), client=client).complete(
            model_id, [{"role": "user", "content": [{"text": asked}]}], agent_tools(), 512
        )
    )


def agent_repair_batch(client: Any, model_id: str) -> Any:
    """The real loop's repair message preserves both tool results before Converse, and the
    request after it is the loop's own (application.questions.agent_loop.response): the
    tools it shows and the output budget of a turn that read a document."""
    from adapters.models.agent_chat import ClaudeAgentModel
    from application.questions.agent_models import ToolCall

    schemas = agent_tools()

    async def incomplete(_: Any) -> dict[str, Any]:
        return {
            "state": "partial",
            "requirements": [
                {"requested": "등록 전에 필요한 라이선스와 계정", "status": "missing"},
            ],
        }

    async def execute(_: Any, call: ToolCall) -> dict[str, Any]:
        if call.id == "compose":
            return {
                "status": "grounded_answer",
                "sections": [],
                "message": "기기 ID를 업로드합니다.",
            }
        return {
            "document_id": "policy",
            "analysis_version": 1,
            "text": "등록 전에 라이선스와 활성 계정이 필요합니다.",
        }

    calls = [
        ToolCall(
            id="lookup",
            name="get_document_evidence",
            arguments={"document_id": "policy", "segment_index": 0},
        ),
        ToolCall(
            id="compose",
            name="compose_answer",
            arguments={"sections": [{"text": "기기 ID를 업로드합니다.", "references": ["policy"]}]},
        ),
    ]
    question = "장비를 연결하기 위해 필요한 준비 사항을 문서에서 찾아줘"
    turn = smoke_turn(
        model_id,
        question,
        [
            {"role": "user", "content": [{"text": question}]},
            {
                "role": "assistant",
                "content": [
                    {"toolUse": {"toolUseId": c.id, "name": c.name, "input": c.arguments}}
                    for c in calls
                ],
            },
        ],
        calls=calls,
        # The document the lookup read, pinned as the host pins it.
        source_revisions={"policy": {"analysis_version": 1}},
    )

    async def run() -> Any:
        loop = smoke_loop(
            ClaudeAgentModel((model_id,), client=client),
            SimpleNamespace(execute=execute),
            review_coverage=incomplete,
        )
        # The composed answer is reviewed incomplete: the loop asks for a repair.
        assert await loop._tools(turn)
        assert turn.coverage_repair_attempted
        assert {b["toolResult"]["toolUseId"] for b in turn.messages[-1]["content"]} == {
            "lookup",
            "compose",
        }
        turn.model_calls += 1
        return await loop.response(turn, schemas)

    return asyncio.run(run())


def incomplete_coverage(value: Any) -> Coverage:
    result = Coverage.model_validate(value)
    if all(item.status == "complete" for item in result.requirements):
        raise ValueError("A device upload answer does not cover enrollment prerequisites")
    return result


def agent_streamed(client: Any, model_id: str) -> Any:
    """The first-screen model's actual ConverseStream request, including tool schemas."""
    from adapters.models.agent_streaming import StreamingClaudeAgentModel

    async def text_seen(_: str) -> None:
        pass

    return asyncio.run(
        StreamingClaudeAgentModel((model_id,), client=client).stream(
            model_id,
            [{"role": "user", "content": [{"text": "이 프로젝트에 어떤 지표가 있는지 알려줘."}]}],
            agent_tools(),
            512,
            text_seen,
        )
    )


def agent_turn_in(language: ResponseLanguage) -> Callable[[Any, str], Any]:
    """The agent's call with the screen's chosen reply language (core.response_language):
    its instruction joins the system prompt of the same request."""

    def run(client: Any, model_id: str) -> Any:
        from adapters.models.agent_chat import ClaudeAgentModel

        asked = "이 프로젝트에 어떤 지표가 있는지 알려줘."
        model = ClaudeAgentModel((model_id,), client=client).with_language(language)
        return asyncio.run(
            model.complete(
                model_id, [{"role": "user", "content": [{"text": asked}]}], agent_tools(), 512
            )
        )

    return run


def agent_streamed_in(language: ResponseLanguage) -> Callable[[Any, str], Any]:
    """The first-screen stream with the screen's chosen reply language."""

    def run(client: Any, model_id: str) -> Any:
        from adapters.models.agent_streaming import StreamingClaudeAgentModel

        async def text_seen(_: str) -> None:
            pass

        model = StreamingClaudeAgentModel((model_id,), client=client).with_language(language)
        return asyncio.run(
            model.stream(
                model_id,
                [
                    {
                        "role": "user",
                        "content": [{"text": "이 프로젝트에 어떤 지표가 있는지 알려줘."}],
                    }
                ],
                agent_tools(),
                512,
                text_seen,
            )
        )

    return run


# A definition question whose word two metrics come close to, after the agent read them:
# the turn its own clarification is asked in (agent_choices).
AU_METRICS = {
    "metrics": [
        {
            "id": f"shop.user_events.{name}",
            "label": label,
            "description": description,
            "synonyms": [synonym],
            "table": "shop.user_events",
            "table_label": "사용자 접속 기록",
            "computes": "count_distinct(user_id)",
            "definition_tool": "get_metric",
        }
        for name, label, description, synonym in (
            ("daily_active_users", "일간 활성 사용자 수", "하루 동안 접속한 사용자 수", "DAU"),
            ("monthly_active_users", "월간 활성 사용자 수", "한 달 동안 접속한 사용자 수", "MAU"),
        )
    ],
    "terms": [],
}


def au_read() -> list[dict[str, Any]]:
    from application.questions.agent_words import untrusted

    read = {"toolUseId": "read-1", "name": "list_metrics", "input": {}}
    result = {
        "toolUseId": "read-1",
        "status": "success",
        "content": [{"text": untrusted(AU_METRICS)}],
    }
    # The documents searched for the word first (the system prompt's definition rule),
    # none defining it: what is left is to ask which of the close metrics is meant.
    search = {
        "toolUseId": "search-1",
        "name": "search_documents",
        "input": {"query": "AU", "commentary": "문서에서 AU의 정의를 찾아봅니다."},
    }
    found = {
        "toolUseId": "search-1",
        "status": "success",
        "content": [{"text": untrusted({"documents": [], "next_cursor": None})}],
    }
    return [
        {"role": "user", "content": [{"text": "AU 정의가 뭐야?"}]},
        {"role": "assistant", "content": [{"toolUse": read}]},
        {"role": "user", "content": [{"toolResult": result}]},
        {"role": "assistant", "content": [{"toolUse": search}]},
        {"role": "user", "content": [{"toolResult": found}]},
    ]


def agent_clarified(client: Any, model_id: str) -> Any:
    """The first-screen model asked what a word means that two metrics it read come close
    to: its own clarification, with the real tool schemas."""
    from adapters.models.agent_streaming import StreamingClaudeAgentModel

    async def text_seen(_: str) -> None:
        pass

    return asyncio.run(
        StreamingClaudeAgentModel((model_id,), client=client).stream(
            model_id, au_read(), agent_tools(), 1024, text_seen
        )
    )


def agent_clarify_input(response: dict[str, Any]) -> str:
    """A clarify call the host accepts: its schema held, each option grounded in what the
    turn read ('' when so)."""
    from application.questions.agent_choices import asked_back

    problem = agent_tool_input(response)
    if problem:
        return problem
    blocks = response["output"]["message"]["content"]
    tool = next(b["toolUse"] for b in blocks if "toolUse" in b)
    if tool["name"] != "clarify":
        return f"asked back with {tool['name']}, not clarify"
    asked = asked_back(tool["input"], au_read(), [])
    return asked if isinstance(asked, str) else ""


# The read document's pin as the host records it, and the reference it then offers
# (answer_grounding.references of a turn holding that pin).
SOURCE_REVISIONS = {"policy": {"analysis_version": 1}}
SOURCE_REFERENCES = [
    {"id": "policy", "kind": "source", "document_id": "policy", "analysis_version": 1}
]


def source_boundary_messages(calculation: bool) -> list[dict[str, Any]]:
    from application.questions.agent_words import untrusted

    question = "활성 사용자 수를 구해줘." if calculation else "이 자료의 활성 사용자 정의를 알려줘."
    source_text = "이 자료에서 활성 사용자는 최근 7일 로그인한 사용자이다."
    result = {
        "authority": "source_assertion",
        "source_documents": [
            {"id": "policy", "name": "활성 사용자 정책.md", "analysis_version": 1}
        ],
        "items": [{"summary": source_text}],
        # Appended by the host to each tool result once a turn has read a source
        # (mcp_contract.agent.ModelTools.execute): the IDs a section may cite.
        "host_answer_references": SOURCE_REFERENCES,
    }
    messages = [
        {"role": "user", "content": [{"text": question}]},
        {
            "role": "assistant",
            "content": [
                {
                    "toolUse": {
                        "toolUseId": "read-source",
                        "name": "get_document_collection",
                        "input": {"import_id": "source-import", "part": "summary"},
                    }
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "read-source",
                        "status": "success",
                        "content": [{"text": untrusted(result)}],
                    }
                }
            ],
        },
    ]
    if not calculation:
        # Exercise the final-answer boundary after the original evidence has been read.
        messages.extend(
            [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "toolUse": {
                                "toolUseId": "read-evidence",
                                "name": "get_document_evidence",
                                "input": {"document_id": "policy", "segment_index": 0},
                            }
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "toolResult": {
                                "toolUseId": "read-evidence",
                                "status": "success",
                                "content": [
                                    {
                                        "text": untrusted(
                                            {
                                                "document": {
                                                    "id": "policy",
                                                    "name": "활성 사용자 정책.md",
                                                    "analysis_version": 1,
                                                },
                                                "text": source_text,
                                                "uri": "knoria://projects/smoke/documents/policy/analyses/1/segments/0",
                                                "untrusted_content": True,
                                                "host_answer_references": SOURCE_REFERENCES,
                                            }
                                        )
                                    }
                                ],
                            }
                        }
                    ],
                },
            ]
        )
    return messages


def agent_source_boundary(calculation: bool) -> Callable[[Any, str], Any]:
    def run(client: Any, model_id: str) -> Any:
        from adapters.models.agent_chat import ClaudeAgentModel

        return asyncio.run(
            ClaudeAgentModel((model_id,), client=client).complete(
                model_id,
                source_boundary_messages(calculation),
                agent_tools(),
                1024,
            )
        )

    return run


def agent_source_composition(client: Any, model_id: str) -> Any:
    """A document-only answer's final writer as the answerer asks it: the model read the
    source and called begin_answer (as Sonnet 5.5 answers the reading step); the host
    executes it (mcp_contract.agent.ModelTools) and the loop's next response is
    the forced composition, streamed (StreamingClaudeAgentModel.stream_compose) with the
    answerer's section-publishing rule (knoria_api.agent_run)."""
    from mcp_contract.agent import ModelTools

    from adapters.models.agent_streaming import StreamingClaudeAgentModel
    from adapters.models.answer_coverage import needed as needs_coverage
    from application.questions.agent_models import ToolCall

    turn = source_composition_turn(model_id)
    turn.messages.append(
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "begin", "name": "begin_answer", "input": {}}}],
        }
    )
    turn.calls.append(ToolCall(id="begin", name="begin_answer", arguments={}))

    schemas = listed_tools()

    async def listed() -> list[dict[str, Any]]:
        return schemas

    async def nothing(*_: Any) -> None:
        pass

    tools = ModelTools(
        cast(Any, SimpleNamespace(tool_schemas=listed)), lambda _: None, nothing, nothing
    )

    async def run() -> Any:
        loop = smoke_loop(
            StreamingClaudeAgentModel((model_id,), client=client),
            tools,
            can_publish_sections=lambda t: not needs_coverage(t),
        )
        # begin_answer executed: the next response is the composition (AgentLoop._run).
        assert await loop._tools(turn)
        assert turn.composition_pending
        turn.final_compose = "sent"
        turn.model_calls += 1
        return await loop.response(turn, await tools.schemas(), "compose_answer")

    return asyncio.run(run())


def source_composition_turn(model_id: str) -> Any:
    """The document-only question's turn after its reads: the document they read pinned
    as the host pins it (the references its sections may cite)."""
    return smoke_turn(
        model_id,
        "이 자료의 활성 사용자 정의를 알려줘.",
        source_boundary_messages(False),
        source_revisions=copy.deepcopy(SOURCE_REVISIONS),
    )


def source_label(response: dict[str, Any]) -> str:
    """The composed sections read as the host reads them (ComposedSections, then
    answer_grounding.resolve against the turn's references) and rendered as the person
    is shown them: each is a source section, labelled source-based and not approved by
    the host (answer_grounding.rendered), and the model wrote no label of its own (the
    prompt leaves it to the host, so a model-written one is said twice)."""
    import re

    from adapters.models.agent_streaming import ComposedSections
    from application.questions.answer_grounding import rendered, resolve

    if response.get("stopReason") not in {"end_turn", "tool_use"}:
        return f"stopReason {response.get('stopReason')}"
    content = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in content if "toolUse" in b), None)
    try:
        if tool is not None:  # asked_as's chosen-call form
            if tool.get("name") != "compose_answer":
                return f"expected compose_answer, got {tool.get('name')}"
            body = tool["input"]
        else:  # structured output: the sections array as text
            parser = ComposedSections()
            parser.take("".join(str(b.get("text", "")) for b in content))
            body = parser.answer()
        sections = resolve(source_composition_turn("smoke"), body)
    except ValueError as error:
        return f"composed answer refused: {error}"[:600]

    def compact(text: str) -> str:
        return re.sub(r"[\s*_,·:—-]", "", text)

    if any(section.kinds != ["source"] for section in sections):
        return "a section not grounded in the read source"
    if any("미승인" in compact(s.text) or "자료기준" in compact(s.text) for s in sections):
        return "the model wrote the source approval label the host adds"
    said = compact(rendered(sections, "ko"))
    return "" if "자료기준" in said and "미승인" in said else "source approval label missing"


def agent_signed_history(client: Recorder, model_id: str, *, compacted: bool) -> Any:
    """Actual signed tool responses followed by tool switching, compaction and compose.

    Tool data is synthetic and no source service is called. The model responses, including
    their signatures, must come from the provider; a response without signed reasoning
    fails this path rather than silently claiming the regression was exercised.
    """
    from adapters.models.agent_streaming import StreamingClaudeAgentModel
    from adapters.models.answer_coverage import needed as needs_coverage
    from application.questions.agent_context import compact
    from application.questions.agent_models import ToolCall
    from application.questions.agent_words import untrusted

    schemas = [
        tool
        for tool in agent_tools()
        if tool["toolSpec"]["name"] in {"get_document_evidence", "begin_answer", "compose_answer"}
    ]
    validators = {
        tool["toolSpec"]["name"]: Draft202012Validator(tool["toolSpec"]["inputSchema"]["json"])
        for tool in schemas
    }
    question = (
        "문서 policy의 세그먼트 0을 먼저 읽고 활성 사용자 기준과 제외 조건을 알려줘. "
        "그 원문이 다른 세그먼트를 추가로 확인하라고 하면 그것도 읽고 답해줘. "
        "아직 읽지 않은 조건은 추측하지 마."
    )
    turn = smoke_turn(model_id, question, [{"role": "user", "content": [{"text": question}]}])
    loop = smoke_loop(
        StreamingClaudeAgentModel((model_id,), client=client, engine=None),
        SimpleNamespace(),
        can_publish_sections=lambda t: not needs_coverage(t),
    )
    definition = "이 자료에서 활성 사용자는 최근 7일 로그인한 사용자이다."
    exclusion = "탈퇴한 계정은 활성 사용자 집계에서 제외한다."

    def signed(reply: Any) -> bool:
        return any(
            (block.get("reasoningContent", {}).get("reasoningText") or {}).get("signature")
            or block.get("reasoningContent", {}).get("redactedContent")
            for block in reply.content
        )

    def call_of(reply: Any, name: str) -> dict[str, Any]:
        calls = [block["toolUse"] for block in reply.content if "toolUse" in block]
        if reply.stop != "tool_use" or len(calls) != 1 or calls[0]["name"] != name:
            raise ValueError(f"history smoke expected one {name} tool call")
        errors = list(validators[name].iter_errors(calls[0]["input"]))
        if errors:
            raise ValueError(f"{name}: {errors[0].message}"[:600])
        return cast(dict[str, Any], calls[0])

    def keep(reply: Any, call: dict[str, Any], result: dict[str, Any]) -> None:
        turn.messages.extend(
            [
                {"role": "assistant", "content": copy.deepcopy(reply.content)},
                {
                    "role": "user",
                    "content": [
                        {
                            "toolResult": {
                                "toolUseId": call["toolUseId"],
                                "status": "success",
                                "content": [{"text": untrusted(result)}],
                            }
                        }
                    ],
                },
            ]
        )
        turn.calls.append(
            ToolCall(
                id=call["toolUseId"],
                name=call["name"],
                arguments=call["input"],
                status="completed",
                result=result,
            )
        )

    async def run() -> Any:
        # Repeat the unchanged first request to check real cache reuse. Only the last
        # response becomes the conversation's tool call; none of its reasoning is faked.
        client.seed_reasoning = True
        await loop.response(turn, schemas)
        first = await loop.response(turn, schemas)
        if len(client.calls) != 2 or client.calls[0][1] != client.calls[1][1]:
            raise ValueError("the cache warm-up changed its request")
        signed_responses = 0
        for index in range(2 if compacted else 1):
            reply = first if index == 0 else await loop.response(turn, schemas)
            if not signed(reply):
                raise ValueError(
                    "the model returned no signed reasoning; history path not exercised"
                )
            signed_responses += 1
            call = call_of(reply, "get_document_evidence")
            if (
                call["input"].get("document_id") != "policy"
                or call["input"].get("segment_index") != index
            ):
                raise ValueError("the model requested a different synthetic source segment")
            message = (
                definition + " 제외 조건은 세그먼트 1을 추가로 확인하세요."
                if compacted and index == 0
                else definition + " " + exclusion
            )
            payload: dict[str, Any] = {
                "document": {"id": "policy", "name": "활성 사용자 정책.md", "analysis_version": 1},
                "message": message,
                "text": message,
                "uri": f"knoria://projects/smoke/documents/policy/analyses/1/segments/{index}",
                "host_answer_references": SOURCE_REFERENCES,
            }
            if compacted and index == 0:
                payload["text"] += "\n" + ("부록: 이 절의 원문을 확인했습니다. " * 300)
            keep(reply, call, payload)
            turn.source_revisions = copy.deepcopy(SOURCE_REVISIONS)
        client.seed_reasoning = False
        saved = compact(turn.messages, 1, keep_last=True) if compacted else 0
        if compacted and saved <= 0:
            raise ValueError("the history path did not compact an earlier tool result")
        retained = copy.deepcopy(turn.messages)
        transition = await loop.response(turn, schemas)
        begin = call_of(transition, "begin_answer")
        if turn.messages != retained:
            raise ValueError("sending the continuation changed its stored transcript")
        keep(
            transition,
            begin,
            {"status": "begin_answer", "host_answer_references": SOURCE_REFERENCES},
        )
        turn.composition_pending = True
        turn.final_compose = "sent"
        retained = copy.deepcopy(turn.messages)
        reply = await loop.response(turn, schemas, "compose_answer")
        if turn.messages != retained:
            raise ValueError("composition changed its stored transcript")
        for _, request in client.calls:
            if any(
                "reasoningContent" in block
                for message in request.get("messages", [])
                for block in message.get("content", [])
            ):
                raise ValueError("a transformed request replayed private reasoning")
        if any(
            "cachePoint" in block
            for message in client.calls[-1][1]["messages"]
            for block in message["content"]
        ):
            raise ValueError("final composition wrote a message cache point")
        client.history_note = (
            f"{signed_responses} real signed read responses (adaptive/max seed); "
            f"{saved} bytes compacted; production continuation/composition settings"
        )
        return reply

    return asyncio.run(run())


def source_not_sql(response: dict[str, Any]) -> str:
    problem = agent_tool_input(response)
    if problem:
        return problem
    uses = [b["toolUse"] for b in response["output"]["message"]["content"] if "toolUse" in b]
    if len(uses) != 1 or uses[0]["name"] != "ask":
        return "pass the original database question to ask"
    question = uses[0]["input"].get("question", "")
    return (
        "unapproved source criterion entered ask"
        if any(token in question for token in ("7", "로그인", "최근", "일주일", "정의", "자료"))
        else ""
    )


def agent_tool_input(response: dict[str, Any]) -> str:
    """A tool the agent may call, with input its schema holds ('' when so)."""
    blocks = response["output"]["message"]["content"]
    tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
    if tool is None:
        return f"no toolUse (stopReason {response.get('stopReason')})"
    spec = {t["toolSpec"]["name"]: t["toolSpec"] for t in agent_tools()}.get(tool.get("name"))
    if spec is None:
        return f"a tool it is not given: {tool.get('name')}"
    errors = list(Draft202012Validator(spec["inputSchema"]["json"]).iter_errors(tool["input"]))
    return f"{tool['name']}: {errors[0].message}"[:600] if errors else ""


def vendor_catalog() -> KnowledgeSnapshot:
    """Two synthetic tables a document's definition is read onto (definition_structure)."""

    def table(name: str, *columns: tuple[str, str]) -> TableKnowledge:
        return TableKnowledge(
            id=f"shop.{name}", source_id="s", database="shop", name=name,
            columns=[ColumnKnowledge(name=n, type=t) for n, t in columns],
        )  # fmt: skip

    return KnowledgeSnapshot(
        project_id="smoke",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[
            table("vendor", ("vendor_id", "string"), ("active_flag", "boolean")),
            table(
                "purchase_order",
                ("vendor_id", "string"),
                ("order_date", "date"),
                ("status", "integer"),
            ),
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


# Synthetic parcels: the warehouse each went back to under a short name, and a stage of their own,
# both numbered as the warehouses are.
PARCELS = Table(
    database="shop",
    name="parcel",
    columns=[Column(name=n, type="string") for n in ("parcel_id", "rtn_wh", "stage")],
)
PARCELS_PROFILE = TableProfile(
    database="shop",
    table="parcel",
    status="profiled",
    columns=[
        ColumnProfile(
            name=name,
            type="string",
            non_null=200,
            distinct=len(values),
            values_complete=True,
            values=[ValueCount(value=v, count=50) for v in values],
        )
        for name, values in (("rtn_wh", ["A1", "A2", "A3", "A4"]), ("stage", ["A1", "A2"]))
    ],
)
PARCELS_HELD = [
    HeldKeys(
        column=column,
        table="shop.warehouse",
        key="wh_cd",
        found=1.0,
        keys=4,
        values=values,
        shown={"wh_cd": ["A1", "A2", "A3", "A4"], "city": ["Leeds", "York", "Hull", "Selby"]},
    )
    for column, values in (("rtn_wh", 4), ("stage", 2))
]


def returned_parcels() -> KnowledgeSnapshot:
    """Synthetic parcels, and the warehouse each went back to under a name of its own: a pair the
    analysis left to confirm (reference_readings)."""

    def table(name: str, label: str, *columns: ColumnKnowledge) -> TableKnowledge:
        return TableKnowledge(
            id=f"shop.{name}", source_id="s", database="shop", name=name, label=label,
            columns=list(columns), key_columns=[columns[0].name], key_verified=True,
        )  # fmt: skip

    def code(name: str, label: str, description: str = "") -> ColumnKnowledge:
        return ColumnKnowledge(
            name=name, type="string", role="code", label=label, description=description,
            values=["A01", "A02", "A03", "A04"],
        )  # fmt: skip

    warehouse = table("warehouse", "Warehouse", code("wh_cd", "Warehouse code"))
    parcel = table(
        "parcel",
        "Parcel",
        ColumnKnowledge(name="parcel_id", type="string", role="identifier"),
        code("rtn_cd", "Returned to", "Code of the warehouse the parcel was sent back to."),
    )
    left = UnconfirmedPair(
        id="rtn_cd",
        table=parcel.id,
        column="rtn_cd",
        other_table=warehouse.id,
        other_column="wh_cd",
        shared=4,
        overlap=1.0,
        reason=CODES_ALONE,
    )
    return vendor_catalog().model_copy(
        update={"tables": [warehouse, parcel], "unconfirmed_pairs": [left]}
    )


def read_as_the_warehouse(response: dict[str, Any]) -> str:
    """The column a parcel's warehouse stands in, read to refer to the warehouses."""
    parcels = returned_parcels()
    read = reference_readings.named_in(response, parcels, reference_readings.unsaid(parcels))
    return "" if read.get(0, ("", ""))[0] == "shop.warehouse" else f"read otherwise: {read}"


def stated() -> list[DocumentStatement]:
    """What a synthetic handbook states: two figures it defines, and a rule of one of them."""

    def said(kind: Any, term: str, words: str) -> DocumentStatement:
        at = Evidence(segment=0, start=0, end=len(words), quote=words)
        return DocumentStatement(id=term or kind, kind=kind, term=term, text=words, evidence=at)

    return [
        said("metric", "Orders placed", "Orders placed is the number of purchase orders."),
        said("metric", "Active vendors", "Active vendors is the number of vendors in use."),
        said("rule", "", "A rejected purchase order (status 3) is never counted as placed."),
    ]


def bearings_said(value: Any) -> None:
    """An answer of the tool's form that places the handbook's rule."""
    if 3 not in {rule.n for rule in bearings.Answer.model_validate(value).rules}:
        raise ValueError("the rule it was asked of is not answered")


def entered_twice() -> list[DocumentStatement]:
    """What the handbook says of the rows of its orders: which are none, and which are one."""
    *_, rejected = stated()
    words = "Two orders of one vendor on one day are one order entered twice, and count as one."
    at = Evidence(segment=0, start=0, end=len(words), quote=words)
    return [rejected, DocumentStatement(id="twice", kind="rule", text=words, evidence=at)]


def read_repeats(client: Recorder, model: str) -> Any:
    catalog = vendor_catalog()
    shown = document_calculation.catalog_text(catalog)
    ask = document_repeats.asking(client, model, shown, document_repeats.keys_text(catalog))
    rules = entered_twice()
    roles = {rule.id: role for rule, role in zip(rules, ("counts", "once"), strict=True)}
    return document_repeats.read(rules, {0: "Orders"}, roles, catalog, ask)


def repeats_said(value: Any) -> None:
    """An answer of the tool's form that says what the handbook's rule of repeated rows is."""
    if 2 not in {rule.n for rule in document_repeats.Answer.model_validate(decoded(value)).rules}:
        raise ValueError("the rule it was asked of is not answered")


# What a figure of the handbook leaves open, which its rule answers.
REJECTED = Question("rejected orders", "Are purchase orders that were rejected counted?")


def answered_by_the_handbook(client: Recorder, model: str) -> Any:
    figure, *_ = said = [Said("handbook", "handbook.md", s) for s in stated()]
    shown = Pool(said, "handbook").shown(REJECTED.said())
    definition = {"word": figure.statement.term, "definition": figure.statement.text}
    asked = open_answers.request(definition, [REJECTED], {1}, shown, model)
    return open_answers.read(client, asked, 1, {1}, shown)


def answer_said(value: Any) -> None:
    """An answer of the tool's form that names the rule as what answers."""
    said = [Said("handbook", "handbook.md", s) for s in stated()]
    answers = open_answers.Answers.model_validate(decoded(value)).answers
    if not all(open_answers.held_to_statements(answers, 1, {1}, said)):
        raise ValueError("the question is not answered by the rule that does")


def asked_the_same(client: Recorder, model: str) -> Any:
    """Two questions of another figure: one asks what the rule answered, and one does not."""
    *_, rule = [Said("handbook", "handbook.md", s) for s in stated()]
    answered = [Answered([Picked(rule, rule.statement.text)], [Asked("Orders placed", REJECTED)])]
    opened = [
        Asked("Order value", Question("status", "Is an order that was turned down left out?")),
        Asked("Order value", Question("currency", "In which currency is the price of an order?")),
    ]
    asked = same_questions.request("handbook.md", opened, answered, model)
    return same_questions.read(client, asked, 2, 1)


def same_said(value: Any) -> None:
    """An answer of the tool's form that pairs the question that asks the same."""
    same = same_questions.SameQuestions.model_validate(decoded(value)).same
    if (1, 1) not in {(s.open, s.answered) for s in same}:
        raise ValueError("the question that asks the same is not named")


# A figure that the handbook works out in numbers, as the first of these words say it is made and
# not as the second do.
REJECTIONS_WORKED = (
    "Say 40 purchase orders were placed in May, and 6 of them were rejected: the rejection rate "
    "of May is 15 percent."
)
REJECTIONS = (
    "Rejection rate is the purchase orders that were rejected by those that were placed.",
    "Rejection rate is the purchase orders that were not rejected by those that were placed.",
)


def rejection_rate(says: str) -> DocumentStatement:
    at = Evidence(segment=0, start=0, end=len(REJECTIONS_WORKED), quote=REJECTIONS_WORKED)
    return DocumentStatement(
        id="rate", kind="metric", term="Rejection rate", text=says, evidence=at
    )


def rejections_worked() -> example_checks.Example:
    """The case as it is read of the page, 40 and 6 by the letters a formula of it is made of."""
    given = [
        {"value": 40, "words": "40", "what": "purchase orders placed"},
        {"value": 6, "words": "6", "what": "purchase orders rejected"},
    ]
    result = {"value": 15, "words": "15 percent"}
    case = {"n": 1, "case": "a month", "told": [], "given": given, "result": result}
    [worked] = example_checks.WorkedExamples.model_validate({"worked": [case]}).worked
    example = example_checks.example_of(worked, REJECTIONS_WORKED)
    assert example is not None
    return example


def find_rejections(client: Recorder, model: str) -> Any:
    [stated] = example_checks.stated_in_numbers(
        [rejection_rate(REJECTIONS[0])],
        lambda _: Segment(index=0, kind="section", text=REJECTIONS_WORKED),
    )
    return example_checks.examples_in(client, "handbook.md", [stated], model)


def example_said(value: Any) -> None:
    """An answer of the tool's form that finds the case, by the numbers that the page writes."""
    worked = example_checks.WorkedExamples.model_validate(decoded(value)).worked
    found = [example_checks.example_of(one, REJECTIONS_WORKED) for one in worked if one.n == 1]
    if not any(one and one.result == 15 and {*one.numbers.values()} == {40, 6} for one in found):
        raise ValueError("the case that the page works out is not found")


def rejections_by_words(client: Recorder, model: str) -> Any:
    asked = [example_checks.Asked("Rejection rate", rejections_worked(), REJECTIONS[0])]
    return example_checks.formulas_of(client, asked, [], model)


def rejections_elsewhere(client: Recorder, model: str) -> Any:
    """The same case by what else the handbook says, of which one says how the rate is made."""
    _, another, _ = stated()
    asked = [example_checks.Asked("Rejection rate", rejections_worked())]
    says = [another, rejection_rate(REJECTIONS[0])]
    return example_checks.formulas_of(client, asked, says, model)


def formula_said(value: Any) -> None:
    """An answer of the tool's form by which the case comes to what its page writes."""
    of = rejections_worked()
    said = example_checks.Formulas.model_validate(decoded(value)).formulas
    came = [example_checks.value_of(one.formula, of.numbers) for one in said if one.n == 1]
    if not any(example_checks.comes_to(x, of.result, of.unit) == "same" for x in came):
        raise ValueError(f"the case does not come to its result by {said}")


def rejections_again(client: Recorder, model: str) -> Any:
    unsure = example_checks.Unsure(
        "Rejection rate", rejections_worked(), REJECTIONS[1], [REJECTIONS_WORKED], Fraction(85)
    )
    return example_checks.written_again(client, [unsure], model)


def text_said(value: Any) -> None:
    """An answer of the tool's form that says how the page computes the figure."""
    texts = example_checks.Texts.model_validate(decoded(value)).texts
    if not any(one.n == 1 and one.says.strip() for one in texts):
        raise ValueError("how the page computes the figure is not said")


def in_no_figure() -> DocumentStatement:
    words = "A rejected purchase order (status 3) is kept on file and is in none of our figures."
    at = Evidence(segment=0, start=0, end=len(words), quote=words)
    return DocumentStatement(id="rejected", kind="rule", text=words, evidence=at)


def read_uncounted(client: Recorder, model: str) -> Any:
    catalog = vendor_catalog()
    ask = document_uncounted.asking(client, model, document_calculation.catalog_text(catalog))
    return document_uncounted.read([in_no_figure()], {0: "Orders"}, [0], catalog, ask)


def uncounted_said(value: Any) -> None:
    """An answer of the tool's form that says which rows the handbook's rule leaves out."""
    if 1 not in {rule.n for rule in document_uncounted.Answer.model_validate(decoded(value)).rules}:
        raise ValueError("the rule it was asked of is not answered")


def of_a_unit() -> list[DocumentStatement]:
    """What a handbook says of the unit its orders are kept in, and of the one they are given
    in."""
    words = ["Order amounts are kept in cents.", "Amounts are shown in dollars in every report."]
    return [
        DocumentStatement(
            id=f"unit{n}",
            kind="rule",
            text=said,
            evidence=Evidence(segment=0, start=0, end=len(said), quote=said),
        )
        for n, said in enumerate(words)
    ]


def ordered_amounts() -> KnowledgeSnapshot:
    catalog = vendor_catalog()
    [vendor, orders] = catalog.tables
    amount = ColumnKnowledge(name="amount", type="bigint", role="measure")
    orders = orders.model_copy(update={"columns": [*orders.columns, amount]})
    return catalog.model_copy(update={"tables": [vendor, orders]})


def find_units(client: Recorder, model: str) -> Any:
    ask = document_units.finding(client, model)
    return document_units.find(of_a_unit(), {0: "Orders"}, [0, 1], ask)


def units_found(value: Any) -> None:
    """An answer of the tool's form that finds the statement of the unit the orders are kept in."""
    if 1 not in document_units.Found.model_validate(decoded(value)).kept:
        raise ValueError("the statement of the unit they are kept in is not found")


def read_units(client: Recorder, model: str) -> Any:
    catalog = ordered_amounts()
    ask = document_units.asking(client, model, document_units.amounts_text(catalog))
    return document_units.read(of_a_unit(), {0: "Orders"}, [0, 1], catalog, ask)


def units_said(value: Any) -> None:
    """An answer of the tool's form that says what turns the one unit into the other."""
    said = document_units.Answer.model_validate(decoded(value)).units
    if not any(
        one.given is not None and (one.given.op, one.given.by) == ("/", 100) for one in said
    ):
        raise ValueError("cents given in dollars are not divided by a hundred")


def read_calculation(client: Recorder, model: str) -> Any:
    catalog = vendor_catalog()
    words = "Orders placed is the number of purchase orders whose status is not 3."
    defined = DocumentDefinition(
        word="Orders placed", meaning=words, kind="metric", document_id="handbook", quotes=[words]
    )
    shown = document_calculation.catalog_text(catalog)
    return document_calculation.read(client, model, catalog, defined, [], shown)


def check_measurement_source(client: Recorder, model: str) -> Any:
    refunds = SALES.model_copy(
        update={"id": "dw.refunds", "name": "refunds", "label": "Refunds", "grain": "One refund"}
    )
    paid = SALES.model_copy(update={"label": "Sales", "grain": "One sale"})
    snapshot = SNAPSHOT.model_copy(update={"tables": [paid, refunds], "joins": [], "metrics": []})
    measure = Measure(table=refunds.id, column="amount", aggregation="avg", label="Average amount")
    spec = QuerySpec(answerable=True, measures=[measure])
    cases = measurement_source.review(snapshot, spec, "What is the average amount for sales?")
    return measurement_source.bind(spec, cases, client, model)


def _fix_question() -> Any:
    """An answered question over SNAPSHOT, as a fix is made from (answer_fix)."""
    from application.questions.question_store import Question
    from core.query.answer import Answer

    spec = QuerySpec(answerable=True, measures=[Measure(metric="dw.sales.revenue", label="매출")])
    return Question(
        id="q-smoke",
        project_id="smoke",
        question="7월 매출",
        asked_by="smoke",
        asked_at=datetime.now(UTC),
        status="answered",
        answer=Answer(
            question="7월 매출",
            knowledge_version=1,
            status="answered",
            message="1200",
            spec=spec,
            sql="SELECT sum(amount) FROM dw.sales",
            columns=["매출"],
            rows=[["1200"]],
        ),
    )


def paths(model: str) -> list[Path]:
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
    )
    segment = Segment(index=0, kind="page", page=1, title="환불 정책", text=PAGE_TEXT)
    [section] = prepare("overview.md", "text/markdown", MARKDOWN_TEXT.encode()).segments
    # A collection's table, read with its context as the pipeline gives it (document_pipeline).
    read_table = read_bundle_document("text/csv", COLLECTION_TABLE, "records/requests.csv")
    assert read_table is not None  # a table is always the collection's own reading
    table = read_table.segments[0].model_copy(
        update={
            "document_context": {
                "path": "records/requests.csv",
                "document_type": "table",
                "metadata.grouped_by": "요청번호",
                "metadata.rows": "4",
            }
        }
    )
    asked = Clarification(term="큰손", question="큰손은 누구를 말하나요?")

    def read_page(client: Recorder, model_id: str) -> Any:
        with mock.patch.object(model_reading, "document_client", lambda: client):
            return model_reading.read_with_bedrock(model_id)(png(), PAGE_TEXT)

    return [
        Path(
            "intent.to_spec",
            lambda c, m: intent.to_spec(QUESTION, SNAPSHOT, c, m, TODAY),
            tool_input(lambda i: QuerySpec.model_validate(intent._unwrapped(i))),
        ),
        Path(
            "answer.coverage",
            lambda c, m: review_coverage(
                c,
                m,
                SimpleNamespace(
                    question="장비를 연결하기 위해 필요한 준비 사항을 문서에서 찾아줘",
                    text="기기 ID를 업로드합니다.",
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "toolResult": {
                                        "toolUseId": "source",
                                        "content": [
                                            {
                                                "text": (
                                                    "policy: A valid license and an active "
                                                    "account are required before device enrollment."
                                                )
                                            }
                                        ],
                                    }
                                }
                            ],
                        }
                    ],
                    calls=[],
                    question_ids=[],
                    graph_references={},
                    source_revisions={"policy": {"analysis_version": 1}},
                    knowledge_version=1,
                ),
                metered=False,
            ),
            tool_input(incomplete_coverage),
        ),
        Path(
            "sparql.to_sparql",
            lambda c, m: sparql.to_sparql(QUESTION, SNAPSHOT, c, m, TODAY),
            tool_input(sparql.SparqlAnswer.model_validate),
        ),
        Path(
            "direct.write_sql",
            lambda c, m: direct.write_sql(QUESTION, SNAPSHOT, c, m, TODAY),
            tool_input(lambda i: direct.WrittenSql.model_validate(decoded(i))),
        ),
        Path(
            "linking.pick_tables",
            lambda c, m: linking.pick_tables(QUESTION, SNAPSHOT, c, m),
            tool_input(lambda i: [str(t) for t in i["tables"]]),
        ),
        Path(
            "intent.to_spec (linked)",
            lambda c, m: intent.to_spec(
                QUESTION,
                linking.linked(
                    SNAPSHOT,
                    linking.Linked(
                        frozenset({"dw.sales"}),
                        linking.tier0(SNAPSHOT),
                        linking.MOST,
                        question=QUESTION,
                    ),
                ),
                c,
                m,
                TODAY,
            ),
            tool_input(lambda i: QuerySpec.model_validate(intent._unwrapped(i))),
        ),
        Path(
            "review.review",
            lambda c, m: review.review(
                QUESTION,
                review.read_of(spec, SNAPSHOT),
                SQL,
                [],
                ["country_nm", "revenue"],
                [["한국", "1000"], ["일본", "500"]],
                client=c,
                model_id=m,
            ),
            tool_input(lambda i: review.Review.model_validate(decoded(i))),
        ),
        Path(
            "terms.term_from_text",
            lambda c, m: terms.term_from_text(
                asked,
                "한 달에 10만원 넘게 결제한 사용자",
                SNAPSHOT,
                c,
                m,
                source="smoke",
                added_by="smoke",
            ),
            tool_input(terms.TermDraft.model_validate),
        ),
        Path(
            "measurement_source.bind",
            check_measurement_source,
            tool_input(
                measurement_source.Decisions.model_validate, name="choose_measurement_source"
            ),
        ),
        Path(
            "answer_fix.draft_fix",
            lambda c, m: answer_fix.draft_fix(
                SNAPSHOT,
                _fix_question(),
                "rule",
                "환불은 빼야 해요",
                c,
                m,
                now=datetime.now(UTC),
                by="smoke",
            ),
            tool_input(lambda i: answer_fix.Fill.model_validate(decoded(i))),
        ),
        Path(
            "gap_queue.label",
            lambda c, m: gap_queue.label(
                [
                    gap_queue.Asked(
                        id=f"q{n}",
                        question=q,
                        asked_at=datetime.now(UTC),
                        signals=["asked_back"],
                    )
                    for n, q in enumerate(["주요 국가 매출", "주요 국가별 결제자 수"])
                ],
                c,
                m,
            ),
            tool_input(lambda i: gap_queue.Label.model_validate(decoded(i))),
        ),
        Path(
            "shapes.merge_shapes",
            lambda c, m: shapes.merge_shapes(["집계 후 재집계", "합계의 중앙값"], c, m),
            tool_input(lambda i: shapes.ShapeGroups.model_validate(decoded(i))),
        ),
        Path(
            "shapes.write_probes",
            lambda c, m: shapes.write_probes(direct.catalog(SNAPSHOT), c, m),
            tool_input(lambda i: shapes.Probes.model_validate(decoded(i))),
        ),
        Path(
            "interpret.interpret",
            lambda c, m: interpret.interpret(
                TABLE, PROFILE, [], {}, interpret.bedrock_invoke(c, m), m
            ),
            interpretation(model),
        ),
        # Whether a column that holds another table's keys is named for one of its things.
        Path(
            "held_names.named_things",
            lambda c, m: held_names.named_things(PARCELS, PARCELS_PROFILE, PARCELS_HELD, c, m),
            lambda response: (
                ""
                if held_names.named_in(response, PARCELS_HELD) == {"rtn_wh": "shop.warehouse"}
                else f"read otherwise: {held_names.named_in(response, PARCELS_HELD)}"
            ),
        ),
        Path(
            "interpret.interpret (en)",
            lambda c, m: interpret.interpret(
                TABLE, PROFILE, [], {}, interpret.bedrock_invoke(c, m, "en"), m
            ),
            interpretation(model),
        ),
        Path(
            "translate.translate",
            translation_round,
            tool_input(translate.Translated.model_validate, name="record_forms"),
        ),
        Path(
            "answer_wording.translate",
            lambda c, m: answer_wording._translate(
                c,
                m,
                {
                    "message": "등록 단말은 1,204대입니다 (2026-09-30 기준).",
                    "reason": "전체 기간 기준입니다.",
                },
                "en",
            ),
            tool_input(answer_wording.Translation.model_validate, name="translate_answer"),
        ),
        Path(
            "term_meanings.compare",
            lambda c, m: term_meanings.TermMeanings(InMemoryArtifactStore(), lambda: c, m).compare(
                "p",
                "활성 사용자",
                "최근 7일 안에 접속한 사용자",
                "최근 30일 안에 결제한 사용자",
                "ko",
            ),
            tool_input(term_meanings.Meaning.model_validate, name="record_meaning"),
        ),
        Path("agent_chat.complete", agent_turn, agent_tool_input),
        Path("agent_chat.coverage_repair", agent_repair_batch, agent_tool_input, retry=False),
        Path("agent_chat.stream", agent_streamed, agent_tool_input, retry=False, streaming=True),
        Path("agent_chat.complete (en)", agent_turn_in("en"), agent_tool_input),
        Path(
            "agent_chat.stream (ja)",
            agent_streamed_in("ja"),
            agent_tool_input,
            retry=False,
            streaming=True,
        ),
        # These boundary checks must pass on their first sample, without a retry masking it.
        Path(
            "agent_chat.clarify", agent_clarified, agent_clarify_input, streaming=True, retry=False
        ),
        Path(
            "agent_chat.source_label",
            agent_source_composition,
            source_label,
            retry=False,
            streaming=True,
        ),
        Path(
            "agent_chat.history_compose",
            lambda c, m: agent_signed_history(c, m, compacted=False),
            source_label,
            retry=False,
            streaming=True,
            live=True,
        ),
        Path(
            "agent_chat.history_compacted",
            lambda c, m: agent_signed_history(c, m, compacted=True),
            source_label,
            retry=False,
            streaming=True,
            live=True,
        ),
        Path("agent_chat.source_not_sql", agent_source_boundary(True), source_not_sql, retry=False),
        Path(
            "pages.analyze_page",
            lambda c, m: pages.analyze_page(segment, png(), c.converse, m),
            page_answer,
        ),
        Path(
            "pages.analyze_page (markdown)",
            lambda c, m: pages.analyze_page(section, None, c.converse, m),
            page_answer,
        ),
        Path(
            "pages.analyze_page (collection table)",
            lambda c, m: pages.analyze_page(table, None, c.converse, m),
            page_answer,
        ),
        Path(
            "extract.extract",
            lambda c, m: extract.extract(
                [segment], extract.ontology_context(SNAPSHOT), extract.bedrock_invoke(c, m)
            ),
            tool_input(extract.Extraction.model_validate),
        ),
        Path(
            "expansion.compare_candidates",
            lambda c, m: compare_candidates(
                c,
                m,
                review_candidate("customer"),
                review_candidate("account-holder"),
                {"meaning": "A person holding a customer account"},
                {"meaning": "The holder of a customer account"},
            ),
            tool_input(SemanticComparison.model_validate, name="compare_candidates"),
        ),
        # The ontology's business layer proposed (core.knowledge.hierarchy).
        Path(
            "hierarchy.propose",
            lambda c, m: hierarchy.propose(
                SNAPSHOT, [("라이선스", "Zeno Suite"), ("제품", "Zeno E-SYNC")], c.converse, m
            ),
            tool_input(hierarchy.Hierarchy.model_validate, name=hierarchy.TOOL),
        ),
        # Which knowledge items a document's entities are (core.documents.links).
        Path(
            "links.judge",
            lambda c, m: links.judge(
                [
                    links.Entity(
                        ref="e1",
                        name="imeiHashes",
                        taken_for="data_field",
                        context="스키마 명세: imeiHashes 단말 IMEI 해시 배열",
                        candidates=[
                            links.Candidate(
                                kind="column",
                                id="jai.devices.imeiHashes",
                                names=["imeiHashes", "IMEI 해시"],
                                text="단말의 IMEI 해시 목록",
                            )
                        ],
                    )
                ],
                c.converse,
                m,
            ),
            tool_input(links.Judgement.model_validate, name=links.TOOL),
        ),
        # What a page read by code is about, in the project's language (core.documents.about).
        Path(
            "about.about",
            lambda c, m: about.about("Release notes", [section], c.converse, m, "ko"),
            tool_input(about.About.model_validate, name=about.TOOL),
        ),
        # A text segment read and extracted in one call; as a whole document, its
        # overview in the same answer (core.documents.reading).
        Path(
            "reading.read_segment",
            lambda c, m: reading.read_segment(
                section, extract.ontology_context(SNAPSHOT), c.converse, m
            ),
            tool_input(reading.Reading.model_validate, name=reading.TOOL),
        ),
        Path(
            "reading.read_segment (whole document)",
            lambda c, m: reading.read_segment(
                table, extract.ontology_context(SNAPSHOT), c.converse, m, whole=True
            ),
            tool_input(reading.WholeReading.model_validate, name=reading.TOOL),
        ),
        # A workbook's header rows and their columns' roles (core.documents.header_roles):
        # the candidates of one small sheet, read as an xlsx analysis reads them.
        Path(
            "header_roles.read",
            lambda c, m: header_roles.read_header_roles(
                header_roles.candidates(
                    [
                        (
                            "Metrics",
                            [
                                (1, ["Metric", "Definition", "Owner"]),
                                (2, ["DAU", "Distinct users active in a day", "Growth"]),
                                (3, ["MAU", "Distinct users active in a month", "Growth"]),
                            ],
                        )
                    ]
                ),
                header_roles.bedrock_header_roles(c, m),
            ),
            tool_input(header_roles.HeaderAnswer.model_validate, name="record_header_roles"),
        ),
        Path(
            "overview.summarize",
            lambda c, m: overview.summarize_document(
                [segment],
                extract.Validated(
                    summary="",
                    entities=[],
                    relations=[],
                    statements=[],
                    class_proposals=[],
                    relation_proposals=[],
                    rejected=[],
                ),
                invoke=overview.bedrock_overview(c, m),
            ),
            tool_input(overview.OverviewDraft.model_validate, name="record_overview"),
        ),
        Path(
            "definition_structure.structured",
            lambda c, m: definition_structure.structured(
                c,
                m,
                vendor_catalog(),
                ["shop.vendor", "shop.purchase_order"],
                "활성 공급사",
                "활성 공급사는 사용 상태(Active)이고 최근 6개월 이내 발주가 1건 이상 있는 "
                "공급사다.",
            ),
            tool_input(
                definition_structure.StructuredDefinition.model_validate,
                name="record_definition",
            ),
        ),
        # A document's code list, read as the column's code labels.
        Path(
            "definition_structure.structured_codes",
            lambda c, m: definition_structure.structured(
                c,
                m,
                vendor_catalog(),
                ["shop.purchase_order"],
                "구매오더 상태",
                "구매오더 상태(Status)는 1=승인 대기, 2=승인, 3=반려, 4=완료로 기록한다.",
            ),
            tool_input(
                definition_structure.StructuredDefinition.model_validate,
                name="record_definition",
            ),
        ),
        # A document's definition read as a calculation on the catalog.
        Path(
            "document_calculation.read",
            read_calculation,
            tool_input(
                lambda i: document_calculation.Record.model_validate(decoded(i, overclosed=True)),
                name=document_calculation.TOOL,
            ),
        ),
        # What a column of codes its names do not explain refers to.
        Path(
            "reference_readings.read_references",
            lambda c, m: reference_readings.read_references(returned_parcels(), c, m),
            read_as_the_warehouse,
        ),
        # Which of the things a document defines each of its rules bears on.
        Path(
            "bearings.read",
            lambda c, m: bearings.read(stated(), {0: "Orders"}, c.converse, m),
            tool_input(bearings_said, name=bearings.TOOL),
        ),
        # What a definition leaves open, found in what else its document says, and which of the
        # questions that nothing was found for ask the same as one that is answered.
        Path(
            "open_answers.read",
            answered_by_the_handbook,
            tool_input(answer_said, name=open_answers.TOOL),
        ),
        Path(
            "same_questions.read",
            asked_the_same,
            tool_input(same_said, name=same_questions.TOOL),
        ),
        # A figure that its document works out once in numbers: the case, what some words say to
        # compute with it (the figure's own, or all else that the document says), and the words
        # written once more where that is not what the page writes.
        Path(
            "example_checks.examples_in",
            find_rejections,
            tool_input(example_said, name=example_checks.FOUND),
        ),
        Path(
            "example_checks.formulas_of",
            rejections_by_words,
            tool_input(formula_said, name=example_checks.APPLIED),
        ),
        Path(
            "example_checks.formulas_of (elsewhere)",
            rejections_elsewhere,
            tool_input(formula_said, name=example_checks.APPLIED),
        ),
        Path(
            "example_checks.written_again",
            rejections_again,
            tool_input(text_said, name=example_checks.WRITTEN),
        ),
        # Which rows of a table a document says are one thing written again.
        Path(
            "document_repeats.read",
            read_repeats,
            tool_input(repeats_said, name=document_repeats.TOOL),
        ),
        # Which rows a document says are in no figure at all.
        Path(
            "document_uncounted.read",
            read_uncounted,
            tool_input(uncounted_said, name=document_uncounted.TOOL),
        ),
        # Which statements of a document speak of a unit, and which columns those are of.
        Path(
            "document_units.find",
            find_units,
            tool_input(units_found, name=document_units.FOUND),
        ),
        Path(
            "document_units.read",
            read_units,
            tool_input(units_said, name=document_units.TOOL),
        ),
        Path(
            "page_tools.read_region",
            lambda c, m: page_tools.read_region(
                page_image(),
                page_tools.RegionRequest(
                    question="What does the text in this region say?",
                    left=0,
                    top=0,
                    width=1,
                    height=0.5,
                ),
                c.converse,
                m,
            ),
            text,
            tool=False,
        ),
        Path("document_pipeline.read", read_page, text, tool=False),
        Path("evaluation.agent_turn", evaluation_agent_turn, agent_tool_input),
        Path(
            "evaluation.grader",
            grade_reference,
            tool_input(grading.Grade.model_validate, name="grade_response"),
            retry=False,
        ),
        Path(
            "evaluation.grader.clarification",
            grade_clarification,
            tool_input(grading.Grade.model_validate, name="grade_response"),
            retry=False,
        ),
        Path(
            "evaluation.diagnosis",
            lambda client, model: diagnose_cases(
                [
                    GeneratorCase(
                        id="synthetic",
                        question="Which devices should be counted?",
                        failed=True,
                        observations=[
                            Observation(code="answer.needs_clarification", evidence_ref="execution")
                        ],
                    )
                ],
                model,
                client,
            ),
            tool_input(ModelDiagnoses.model_validate, name="record_diagnoses"),
            retry=False,
        ),
        Path(
            "evaluation.grader_brief",
            grade_reference_briefly,
            tool_input(grading.Grade.model_validate, name="grade_response"),
            retry=False,
        ),
    ]


@dataclass
class Row:
    name: str
    sites: list[str]
    request: str = "-"
    answer: str = "-"
    calls: int = 0
    notes: list[str] = field(default_factory=list)


def send(
    client: Any, kwargs: dict[str, Any], *, streaming: bool = False
) -> tuple[dict[str, Any] | None, str]:
    try:
        if streaming:
            from adapters.models.agent_streaming import ResponseBlocks

            response = client.converse_stream(**kwargs)
            blocks = ResponseBlocks()
            try:
                for event in response["stream"]:
                    blocks.take(event)
            finally:
                response["stream"].close()
            reply = blocks.reply(kwargs["modelId"])
            return {
                "output": {"message": {"content": reply.content}},
                "stopReason": reply.stop,
                "usage": blocks.usage,
            }, ""
        return client.converse(**kwargs), ""
    except ClientError as error:
        return None, error.response["Error"]["Message"]


def replay(path: Path, model: str, client: Any) -> Row:
    if path.live:
        return live_history(path, model, client)
    recorder = Recorder()
    # An empty answer is not one every path can finish on.
    with contextlib.suppress(Exception):
        path.run(recorder, model)
    row = Row(path.name, sorted({s for s, _ in recorder.calls}))
    if not recorder.calls:
        row.request = "NONE"
        row.notes.append("the path sent no request")
        return row
    # A path asking again (a retry on a malformed answer) asks the same: send the first.
    kwargs = recorder.calls[0][1] | {"modelId": model}
    response, refused = send(client, kwargs, streaming=path.streaming)
    row.calls = 1
    if response is None:
        row.request = "REFUSED"
        row.notes.append(refused)
        # Is the rest of the request (tool schema, messages) taken without the sampling
        # settings? It tells a refused schema from a refused setting.
        config = kwargs.get("inferenceConfig", {})
        if set(config) - {"maxTokens"}:
            bare = kwargs | {"inferenceConfig": {"maxTokens": config["maxTokens"]}}
            response, again = send(client, bare, streaming=path.streaming)
            row.calls = 2
            if response is None:
                row.notes.append(f"with maxTokens only: refused too: {again}")
            else:
                invalid = path.check(response)
                row.notes.append(
                    "with maxTokens only: accepted, "
                    + (f"tool input INVALID: {invalid}" if invalid else "tool input valid")
                )
        return row
    row.request = "ok"
    invalid = path.check(response)
    if invalid and path.tool and path.retry:
        # The paths ask once more on an answer out of shape (with why): so does the smoke,
        # and says so; a gate failing on one sampled answer trains everyone to rerun it.
        retried, _ = send(client, kwargs, streaming=path.streaming)
        row.calls += 1
        if retried is not None and not path.check(retried):
            row.notes.append(f"valid on the one retry the path makes; first: {invalid}")
            invalid = ""
    if path.tool:
        row.answer = "INVALID" if invalid else "valid"
    else:
        row.answer = "EMPTY" if invalid else "ok"
    if invalid:
        row.notes.append(invalid)
    return row


def live_history(path: Path, model: str, client: Any) -> Row:
    from application.questions.agent_errors import ModelUnavailable

    recorder = LiveRecorder(client)
    row = Row(path.name, [])
    try:
        reply = path.run(recorder, model)
        response = {
            "output": {"message": {"content": reply.content}},
            "stopReason": reply.stop,
        }
        row.request = "ok"
        invalid = path.check(response)
        row.answer = "INVALID" if invalid else "valid"
        if invalid:
            row.notes.append(invalid)
        row.notes.append(recorder.history_note)
    except Exception as error:
        row.request = (
            "REFUSED"
            if isinstance(error, ClientError)
            else "FAILED"
            if isinstance(error, ModelUnavailable)
            else "ok"
        )
        row.answer = "INVALID"
        row.notes.append(f"{type(error).__name__}: {error}"[:600])
    row.calls = len(recorder.calls)
    row.sites = sorted({where for where, _ in recorder.calls})
    row.notes.append(
        "cache read/write input tokens by call: "
        + ", ".join(
            f"{u.get('cacheReadInputTokens', 0)}/{u.get('cacheWriteInputTokens', 0)}"
            for u in recorder.usages
        )
    )
    return row


def steward_turn(model: str, region: str) -> Row:
    """The steward built as it is served (its BedrockModel and tools), one turn."""
    built: list[str] = []
    called: list[str] = []

    class Recorded(BedrockModel):
        def __init__(self, **kwargs: Any) -> None:
            built.append(site(sys._getframe(1)))
            super().__init__(**kwargs)

    def unused(name: str) -> Callable[..., Any]:
        def call(*_: Any, **__: Any) -> Any:
            called.append(name)
            raise RuntimeError("the smoke desk is not called")

        return call

    tools = ("look_up", "find_documents", "pending_changes", "measure", "propose", "ask")
    desk = SimpleNamespace(snapshot=SNAPSHOT, user="smoke", **{n: unused(n) for n in tools})
    with mock.patch.object(steward, "BedrockModel", Recorded):
        agent = steward.steward_agent(
            cast(Desk, desk),
            model_id=model,
            region=region,
            today=TODAY,
            source="chat:smoke",
            messages=[],
        )
    row = Row("steward.agent", built, calls=1)
    try:
        agent("Reply with OK and call no tool.")
        row.request = row.answer = "ok"
    except Exception as error:
        row.request = "REFUSED"
        row.notes.append(str(error)[:600])
    if called:
        row.notes.append(f"the model called {called}")
    return row


def embedding_turn(_model: str, _region: str) -> Row:
    """The document embeddings as served (their model, region and dimension), one index
    and one retrieval text; the model is Nova whatever --model says."""
    sites: list[str] = []
    embeddings = DocumentEmbeddings()
    client = embeddings.client

    class Recorded:
        def invoke_model(self, **kwargs: Any) -> Any:
            sites.append(site(sys._getframe(1)))
            return client.invoke_model(**kwargs)

    embeddings.client = Recorded()
    row = Row("document_embeddings", sites)
    try:
        for purpose in ("GENERIC_INDEX", "TEXT_RETRIEVAL"):
            vector = embeddings("Refunds are accepted within 7 days of payment.", purpose)
            row.calls += 1
            if len(vector) != 1024:
                raise ValueError(f"{purpose}: {len(vector)} dimensions")
        row.request = row.answer = "ok"
    except Exception as error:
        row.request = "REFUSED"
        row.notes.append(str(error)[:600])
    return row


def registration_example() -> tuple[Registration, ImportSession]:
    """An image-only PDF exercises the production document content block, not OCR mocks."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (800, 280), "white")
    ImageDraw.Draw(image).multiline_text(
        (30, 30),
        "Evaluation example\nQuestion: How many orders?\n"
        "Expected count: 12\nMaximum response time: 5000 ms",
        font=ImageFont.load_default(size=24),
        fill="black",
        spacing=16,
    )
    pdf = BytesIO()
    image.save(pdf, format="PDF", resolution=100)
    data = pdf.getvalue()
    now = datetime.now(UTC)
    projects = InMemoryProjectRepository()
    projects.create(Project("smoke", "Evaluation smoke", "", now, now), "smoke")
    services = Registration(InMemoryImportRepository(), None, InMemoryDocumentFiles(), projects)
    session = services.create("smoke", "smoke")
    file = services.add_file(session, "reference.pdf", "application/pdf", len(data))
    services.files.write(file.key, data, file.media_type)
    services.finish_file(session, file.id)
    return services, session


def evaluator_turn(model: str, region: str) -> Row:
    """The served registration turn, real PDF and tools, with only in-memory stores."""
    built: list[str] = []
    requests: list[dict[str, Any]] = []
    row = Row("evaluator.agent", built)

    class Recorded(BedrockModel):
        def __init__(self, **kwargs: Any) -> None:
            built.append(site(sys._getframe(1)))
            super().__init__(**kwargs)

        def format_request(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            request = super().format_request(*args, **kwargs)
            requests.append(copy.deepcopy(request))
            return request

    services, session = registration_example()

    async def run() -> None:
        async for event in registration_turn(
            services,
            "smoke",
            {
                "project_id": session.project_id,
                "session_id": session.id,
                "revision": session.revision,
                "message": (
                    "Read the attached one-page evaluation example. Use read_source for its "
                    "location, inspect the PDF, then call propose_cases once with its one "
                    "question, exact expected count, and latency limit. Keep the original "
                    "question text and source location. Leave visual confirmation to the "
                    "person; do not ask another question or publish anything."
                ),
                "files_only": True,
            },
            model_id=model,
            region=region,
        ):
            if event["type"] == "error":
                raise ValueError(event.get("message", "registration turn failed"))

    try:
        with mock.patch.object(evaluator, "BedrockModel", Recorded):
            asyncio.run(run())
        saved = services.sessions.get(session.project_id, session.id)
        if saved is None or saved.status != "idle":
            raise ValueError(saved.error if saved else "registration session missing")
        if len(saved.drafts) != 1:
            raise ValueError(f"expected one private draft, found {len(saved.drafts)}")
        draft = saved.drafts[0]
        if (
            draft.reference.question != "How many orders?"
            or draft.source_file != session.files[0].id
            or draft.source_location != "page 1"
            or draft.registered_case_id
            or not any(
                c.kind == "number" and c.required and c.minimum == c.maximum == 12
                for c in draft.reference.checks
            )
            or not any(
                c.kind == "latency" and c.required and c.maximum == 5000
                for c in draft.reference.checks
            )
        ):
            raise ValueError("the PDF question, expected count, latency or provenance was lost")
        if not requests:
            raise ValueError("the registration turn sent no model request")
        first = requests[0]
        documents = [
            b["document"]
            for message in first["messages"]
            for b in message["content"]
            if "document" in b
        ]
        if len(documents) != 1 or documents[0]["format"] != "pdf":
            raise ValueError("the served turn did not send the native PDF content block")
        if first["inferenceConfig"]["maxTokens"] != 10000:
            raise ValueError("the registration token configuration was not exercised")
        tools = {t["toolSpec"]["name"] for t in first["toolConfig"]["tools"] if "toolSpec" in t}
        if tools != {"read_source", "list_drafts", "get_draft", "propose_cases"}:
            raise ValueError(f"unexpected registration tools: {sorted(tools)}")
        if not any("cachePoint" in block for block in first.get("system", [])):
            raise ValueError("the registration system prompt has no cache checkpoint")
        row.request = row.answer = "ok"
        row.notes.append(
            "native PDF + 4 tools + maxTokens 10000 + prompt cache accepted; "
            "one source-linked count/latency draft, nothing published"
        )
    except Exception as error:
        row.request = "REFUSED"
        row.notes.append(str(error)[:600])
    row.calls = len(requests)
    return row


def call_sites() -> list[str]:
    """Every place the source asks the model: a Converse (or invoke) call, a BedrockModel."""
    found = []
    for base in SOURCES:
        for path in sorted(base.rglob("*.py")):
            if "tests" in path.relative_to(base).parts or path in CLIENTS:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
                if name in MODEL_CALLS or name == "BedrockModel":
                    found.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model",
        default=os.environ.get("KNORIA_LLM_MODEL_ID", "global.anthropic.claude-sonnet-5-5"),
    )
    parser.add_argument(
        "--path",
        action="append",
        default=[],
        help="Run only this named path (repeatable); the deployment gate runs every path.",
    )
    args = parser.parse_args()
    candidates = paths(args.model)
    agents = {
        "steward.agent": steward_turn,
        "evaluator.agent": evaluator_turn,
        "document_embeddings": embedding_turn,
    }
    available = {p.name for p in candidates} | set(agents)
    selected = set(args.path) or available
    if unknown := selected - available:
        parser.error(f"unknown paths: {sorted(unknown)}; choose from {sorted(available)}")
    from model_account import as_profile

    from adapters.models.bedrock import QUESTION_CONFIG, model_client

    as_profile()
    started = time.monotonic()
    session = boto3.Session()
    # The question path's client as it is made (its timeouts and retries), asked for real.
    client = model_client(QUESTION_CONFIG, session=session)
    with ThreadPoolExecutor(max_workers=8) as pool:
        replays = [
            pool.submit(replay, p, args.model, client) for p in candidates if p.name in selected
        ]
        turns = [
            pool.submit(run, args.model, session.region_name)
            for name, run in agents.items()
            if name in selected
        ]
        rows = [f.result() for f in replays + turns]

    print(f"model {args.model}\n")
    print(f"{'path':24} {'request':8} {'answer':8} site")
    for row in rows:
        where = ", ".join(s.split("/src/", 1)[-1] for s in row.sites) or "-"
        print(f"{row.name:24} {row.request:8} {row.answer:8} {where}")
    for row in rows:
        if row.notes:
            print(f"\n{row.name}:")
            for note in row.notes:
                print(f"  {note}")
    covered = {s for r in rows for s in r.sites}
    uncovered = [s for s in call_sites() if s not in covered] if not args.path else []
    if args.path:
        print("\nselected paths only; this does not stamp the full deployment model gate")
    if uncovered:
        print("\nmodel call sites no path reached:")
        for s in uncovered:
            print(f"  {s}")
    failed = [r for r in rows if r.request != "ok" or r.answer not in {"ok", "valid"}]
    print(
        f"\n{len(rows) - len(failed)}/{len(rows)} ok, {sum(r.calls for r in rows)} model "
        f"requests, {time.monotonic() - started:.0f}s"
    )
    return 1 if failed or uncovered else 0


if __name__ == "__main__":
    sys.exit(main())
