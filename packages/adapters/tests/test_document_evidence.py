"""The graph reader asked for an answer's evidence: bounded reads, run together, a read
that fails or outlasts the deadline leaving the others' evidence and saying so."""

import threading
from datetime import UTC, datetime

from adapters.execution.evidence import graph_evidence
from application.questions.evidence import partial_note, with_evidence
from core.documents.evidence import CHUNK, document_graph_name
from core.documents.model import Document
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Measure, QuerySpec

SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime.now(UTC),
    analysis_runs=["r"],
    tables=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
    terms=[],
)
SPEC = QuerySpec(answerable=True, measures=[Measure(table="t", column="c", label="NPU")])


class Documents:
    def __init__(self, n: int) -> None:
        self.documents = [
            Document(
                id=f"d{i:03}",
                project_id="p",
                name=f"d{i:03}.md",
                media_type="text/markdown",
                uploaded_by="u",
                uploaded_at=datetime.now(UTC),
                analysis_version=1,
            )
            for i in range(n)
        ]

    def list(self, project_id: str) -> list[Document]:
        return self.documents


def row(document: str) -> dict:
    return {
        "doc": {"value": f"urn:knoria:p:document/{document}"},
        "name": {"value": f"{document}.md"},
        "kind": {"value": "definition"},
        "text": {"value": f"NPU는 {document}에서 정의한다"},
        "quote": {"value": f"NPU {document}"},
        "segment": {"value": "0"},
        "of": {"value": "NPU"},
    }


def test_the_graphs_are_read_in_chunks_and_one_failing_keeps_the_others():
    sent: list[list[str]] = []
    lock = threading.Lock()

    def call(function, payload, *, read_timeout):
        with lock:
            sent.append(payload["graphs"])
        first = payload["graphs"][0].split("/document/")[1].split("/")[0]
        if first == "d050":
            raise TimeoutError("read timed out")
        return {"bindings": [row(first)]}

    read = graph_evidence("reader", Documents(160), call=call)("p", SNAPSHOT, SPEC)
    assert len(sent) == 4 and all(len(graphs) <= CHUNK for graphs in sent)
    assert sorted(g for graphs in sent for g in graphs) == sorted(
        document_graph_name("p", f"d{i:03}", 1) for i in range(160)
    )
    # The chunk that failed is left out; the others' evidence stands, said to be partial.
    assert sorted(e.document_id for e in read.found) == ["d000", "d100", "d150"]
    assert read.partial and [n.code for n in partial_note(read)] == ["documents.evidence_partial"]


def test_a_read_past_the_deadline_is_left_out_and_the_answer_is_told():
    release = threading.Event()

    def call(function, payload, *, read_timeout):
        first = payload["graphs"][0].split("/document/")[1].split("/")[0]
        if first != "d000":
            release.wait(5)
        return {"bindings": [row(first)]}

    try:
        read = graph_evidence("reader", Documents(120), call=call, deadline=0.2)(
            "p", SNAPSHOT, SPEC
        )
    finally:
        release.set()
    assert [e.document_id for e in read.found] == ["d000"] and read.partial


def test_a_read_that_raises_leaves_no_evidence_and_says_so():
    def broken(project, snapshot, spec):
        raise TimeoutError("graph unreachable")

    kept = with_evidence(broken)
    assert kept is not None
    read = kept("p", SNAPSHOT, SPEC)
    assert read.found == [] and read.partial
    complete = graph_evidence("reader", Documents(3), call=lambda *a, **k: {"bindings": []})
    assert not complete("p", SNAPSHOT, SPEC).partial


def test_parallel_reads_keep_timing_in_the_callers_trace_without_source_text():
    from core.query.execution_trace import Trace, tracing

    def call(*args, **kwargs):
        return {
            "bindings": [row("d000")],
            "timings": {
                "cold_start": True,
                "lambda_request_id": "request-1",
                "connect_ms": 17.0,
                "response_wait_ms": float("nan"),
                "body_read_ms": -1,
                "sign_ms": True,
                "request_ms": 10**1000,
                "handler_ms": 0,
                "private": "do not keep this",
            },
        }

    trace = Trace({"turn_id": "turn-1"})
    with tracing(trace):
        read = graph_evidence("reader", Documents(60), call=call)("p", SNAPSHOT, SPEC)
    assert not read.partial and read.found
    observations = [s for s in trace.spans if s["kind"] == "evidence.invoke"]
    assert len(observations) == 2
    for observed in observations:
        assert observed["connect_ms"] == 17
        assert observed["cold_start"] is True
        assert observed["outside_handler_ms"] == observed["invoke_ms"]
        assert observed["lambda_request_id"] == "request-1"
        assert (
            not {"private", "response_wait_ms", "body_read_ms", "sign_ms", "request_ms"}
            & observed.keys()
        )
