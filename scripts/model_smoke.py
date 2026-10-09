"""Send the configured model every request the code sends it, exactly, and read its answers
as the code does.

Unit tests answer with a fake model, so a request the real model refuses (a sampling
parameter it no longer takes, a token limit above its own, a tool schema it cannot take)
passes them. Each path that calls Converse runs here on small synthetic inputs with a
client that only records the request; each recorded request is then sent to the model
unchanged but for its model id, and the tool input it answers with is validated by the
model the path validates it with. The steward is built as it is served and runs one turn,
so its real tool specs are sent. A Converse or BedrockModel call site in the source that
no path here reached fails the check.

    mise exec -- uv run python scripts/model_smoke.py [--model MODEL_ID]
"""

import argparse
import ast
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
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

import boto3
from botocore.exceptions import ClientError
from prompt_ab import unnamed
from strands.models import BedrockModel

import application.documents.document_pipeline as document_pipeline
import knoria_steward.agent as steward
from adapters.models import document_pipeline as model_reading
from core.analysis import interpret
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.documents import extract, pages
from core.documents.model import Segment
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.query import direct, intent, linking, review, shapes, sparql, terms
from core.query.spec import Clarification, Dimension, Measure, QuerySpec
from core.query.tooluse import decoded
from core.sources.catalog import Column, Table
from knoria_steward.desk import Desk

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [
    ROOT / "packages" / "core",  # the folder is the package; its tests/ are not sources
    ROOT / "packages" / "application",
    ROOT / "packages" / "adapters",
    *(ROOT / "packages" / "apps" / p / "src" for p in ("api", "steward", "mcp")),
]
MODEL_CALLS = {"converse", "converse_stream", "invoke_model", "invoke_model_with_response_stream"}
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


def site(frame: Any) -> str:
    where = pathlib.Path(frame.f_code.co_filename).resolve().relative_to(ROOT)
    return f"{where}:{frame.f_lineno}"


class Recorder:
    """A Converse client that keeps each request and answers with no content."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((site(sys._getframe(1)), copy.deepcopy(kwargs)))
        return {
            "output": {"message": {"role": "assistant", "content": []}},
            "usage": {},
            "stopReason": "end_turn",
        }


Check = Callable[[dict[str, Any]], str]


def tool_input(validate: Callable[[Any], Any]) -> Check:
    """The forced tool input validated as the path validates it: '' when it holds."""

    def check(response: dict[str, Any]) -> str:
        blocks = response["output"]["message"]["content"]
        tool = next((b["toolUse"] for b in blocks if "toolUse" in b), None)
        if tool is None:
            return f"no toolUse (stopReason {response.get('stopReason')})"
        try:
            validate(tool["input"])
        except Exception as error:
            return f"stopReason {response.get('stopReason')}: {error}"[:600]
        return ""

    return check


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


def paths(model: str) -> list[Path]:
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="dw.sales.revenue", label="매출")],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
    )
    segment = Segment(index=0, kind="page", page=1, title="환불 정책", text=PAGE_TEXT)
    asked = Clarification(term="큰손", question="큰손은 누구를 말하나요?")

    def read_page(client: Recorder, model_id: str) -> Any:
        with mock.patch.object(document_pipeline, "_bedrock", lambda: client):
            return model_reading.read_with_bedrock(model_id)(png(), PAGE_TEXT)

    return [
        Path(
            "intent.to_spec",
            lambda c, m: intent.to_spec(QUESTION, SNAPSHOT, c, m, TODAY),
            tool_input(lambda i: QuerySpec.model_validate(intent._unwrapped(i))),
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
                    linking.Linked(frozenset({"dw.sales"}), linking.tier0(SNAPSHOT), linking.MOST),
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
        Path(
            "pages.analyze_page",
            lambda c, m: pages.analyze_page(segment, png(), c.converse, m),
            tool_input(pages._Page.model_validate),
        ),
        Path(
            "extract.extract",
            lambda c, m: extract.extract(
                [segment], extract.ontology_context(SNAPSHOT), extract.bedrock_invoke(c, m)
            ),
            tool_input(extract.Extraction.model_validate),
        ),
        Path("document_pipeline.read", read_page, text, tool=False),
    ]


@dataclass
class Row:
    name: str
    sites: list[str]
    request: str = "-"
    answer: str = "-"
    calls: int = 0
    notes: list[str] = field(default_factory=list)


def send(client: Any, kwargs: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    try:
        return client.converse(**kwargs), ""
    except ClientError as error:
        return None, error.response["Error"]["Message"]


def replay(path: Path, model: str, client: Any) -> Row:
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
    response, refused = send(client, kwargs)
    row.calls = 1
    if response is None:
        row.request = "REFUSED"
        row.notes.append(refused)
        # Is the rest of the request (tool schema, messages) taken without the sampling
        # settings? It tells a refused schema from a refused setting.
        config = kwargs.get("inferenceConfig", {})
        if set(config) - {"maxTokens"}:
            bare = kwargs | {"inferenceConfig": {"maxTokens": config["maxTokens"]}}
            response, again = send(client, bare)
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
    if invalid and path.tool:
        # The paths ask once more on an answer out of shape (with why): so does the smoke,
        # and says so; a gate failing on one sampled answer trains everyone to rerun it.
        retried, _ = send(client, kwargs)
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


def call_sites() -> list[str]:
    """Every place the source asks the model: a Converse (or invoke) call, a BedrockModel."""
    found = []
    for base in SOURCES:
        for path in sorted(base.rglob("*.py")):
            if "tests" in path.relative_to(base).parts:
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
        default=os.environ.get("KNORIA_LLM_MODEL_ID", "global.anthropic.claude-sonnet-5"),
    )
    args = parser.parse_args()
    from model_account import as_profile

    from adapters.models.bedrock import QUESTION_CONFIG, model_client

    as_profile()
    started = time.monotonic()
    session = boto3.Session()
    # The question path's client as it is made (its timeouts and retries), asked for real.
    client = model_client(QUESTION_CONFIG, session=session)
    with ThreadPoolExecutor(max_workers=8) as pool:
        replays = [pool.submit(replay, p, args.model, client) for p in paths(args.model)]
        turn = pool.submit(steward_turn, args.model, session.region_name)
        rows = [f.result() for f in replays] + [turn.result()]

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
    uncovered = [s for s in call_sites() if s not in covered]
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
