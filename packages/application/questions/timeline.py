"""Where a question's time went, read from the traces kept beside it (execution_trace.keep):
what was going on at each moment of it, and the instants of its answer.

Spans overlap: paths run beside each other, and each holds the calls it made. Their lengths
are never added up. Each moment is counted once, under everything that went on in it, so the
parts of a timeline add up to its whole.

A trace from before an answer's instants were marked (execution_trace.mark) has them read
from what it holds: the answering path's end, its review's, the attempt's."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime
from itertools import pairwise
from typing import Any

from pydantic import BaseModel

# What a span's own time is spent on. A moment with none of these is the code's own.
SPENT_ON = {
    "model": "model",
    "model_stream": "model",
    "sql": "sql",
    "sql.engine": "sql",
    "knowledge.prepare": "search",
    "search.knowledge": "search",
    "search.tables": "search",
    "search.examples": "search",
    "graph.rules": "search",
    "evidence.invoke": "search",
    "cases.wait": "search",
}
CODE = "code"
REVIEW = "record_review"
# A span still open when its trace was kept lasted to its end, if it is one of these; any
# other (work of its own beside the question) says nothing of how long it took.
_TO_THE_END = frozenset({"model", "sql"})

Stretch = tuple[float, float]


class ModelCall(BaseModel):
    question_id: str
    purpose: str
    path: str = ""
    start_ms: float
    elapsed_ms: float
    # Everything the model read, and of it what a cache held.
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    stop: str = ""


class QueryRun(BaseModel):
    question_id: str
    path: str = ""
    # What it ran for within its path: a look, a premise's check (core.query.explore), else "".
    purpose: str = ""
    start_ms: float
    elapsed_ms: float
    scanned_bytes: int | None = None
    # Athena's own: waiting for its turn, and running.
    queued_ms: int | None = None
    engine_ms: int | None = None
    failed: bool = False


class PathTime(BaseModel):
    path: str
    attempt: int
    start_ms: float
    end_ms: float
    # How it ended: its answer's status, or what stopped it.
    outcome: str = ""
    model_ms: float = 0
    sql_ms: float = 0


class QuestionTime(BaseModel):
    question_id: str
    start_ms: float
    end_ms: float
    outcome: str = ""
    # A part of a split question: how long after its question was split it began.
    waited_ms: float | None = None
    paths: list[PathTime] = []
    # Two of its paths running at once.
    together_ms: float = 0
    # Its answer first in hand, found to answer the question, chosen, and kept where its
    # asker reads it; and its last path's end.
    ready_ms: float | None = None
    checked_ms: float | None = None
    chosen_ms: float | None = None
    kept_ms: float | None = None
    paths_ended_ms: float | None = None
    # Its answer in hand and read over, held for a path nobody would read.
    held_ms: float = 0


class Timeline(BaseModel):
    started_at: str
    wall_ms: float
    # What went on (model, sql, search; code: none of them), each moment once: they add up
    # to `wall_ms`. Two at once are named together (model+sql).
    doing: dict[str, float]
    questions: list[QuestionTime] = []
    model_calls: list[ModelCall] = []
    queries: list[QueryRun] = []


class _Span:
    """One span placed on the timeline: its trace's start added to its own."""

    def __init__(
        self, record: Mapping[str, Any], trace: Mapping[str, Any], at: float, to: float
    ) -> None:
        self.record, self.trace = record, trace
        self.id, self.parent = record["id"], record.get("parent_id")
        self.kind = record["kind"]
        self.start = at + record["start_ms"]
        elapsed = record.get("elapsed_ms")
        self.open = elapsed is None
        self.end = to if elapsed is None else self.start + elapsed

    @property
    def spent_on(self) -> str:
        on = SPENT_ON.get(self.kind, "")
        return "" if self.open and on not in _TO_THE_END else on


def timeline(traces: Sequence[Mapping[str, Any]]) -> Timeline:
    """The traces of one question, or of a turn and the questions it asked, as one line."""
    if not traces:
        raise ValueError("a timeline is read from at least one trace")
    began = {id(t): datetime.fromisoformat(t["started_at"]) for t in traces}
    first = min(began.values())
    spans: list[_Span] = []
    wall = 0.0
    for trace in traces:
        at = (began[id(trace)] - first).total_seconds() * 1000
        wall = max(wall, at + trace["wall_ms"])
        spans += [_Span(s, trace, at, at + trace["wall_ms"]) for s in trace["spans"]]
    by_id = {s.id: s for s in spans}
    spans.sort(key=lambda s: s.start)
    asked = [(s, _question(s, spans, by_id)) for s in spans if s.kind == "question"]
    split = {q.question_id: q for _, q in asked if q.outcome == "split"}
    for own, part in asked:
        if whole := split.get(str(own.trace.get("parent_question_id"))):
            part.waited_ms = round(max(0.0, own.start - (whole.kept_ms or whole.end_ms)), 1)
    return Timeline(
        started_at=first.isoformat(),
        wall_ms=round(wall, 1),
        doing=_doing(spans, wall),
        questions=[q for _, q in asked],
        model_calls=[_model_call(s, by_id) for s in spans if s.spent_on == "model"],
        queries=[_query(s, spans, by_id) for s in spans if s.kind == "sql"],
    )


def _doing(spans: Sequence[_Span], wall: float) -> dict[str, float]:
    marked = [(s.start, s.end, s.spent_on) for s in spans if s.spent_on]
    edges = sorted({0.0, wall, *(min(max(t, 0.0), wall) for a, b, _ in marked for t in (a, b))})
    found: dict[str, float] = {}
    for a, b in pairwise(edges):
        on = "+".join(sorted({kind for start, end, kind in marked if start <= a and end >= b}))
        found[on or CODE] = found.get(on or CODE, 0.0) + (b - a)
    return {k: round(v, 1) for k, v in sorted(found.items(), key=lambda kv: -kv[1])}


def _above(span: _Span, by_id: Mapping[str, _Span]) -> Iterator[_Span]:
    while (parent := by_id.get(span.parent or "")) is not None:
        yield parent
        span = parent


def _path_of(span: _Span, by_id: Mapping[str, _Span]) -> str:
    return next((str(s.record["path"]) for s in _above(span, by_id) if s.kind == "path"), "")


def _covered(stretches: Iterable[Stretch]) -> float:
    """How long any of them lasted, a moment in several counted once."""
    total, reached = 0.0, float("-inf")
    for start, end in sorted(stretches):
        total += max(0.0, end - max(start, reached))
        reached = max(reached, end)
    return total


def _together(stretches: Sequence[Stretch]) -> float:
    """How long two or more of them lasted at once."""
    return sum(
        b - a
        for a, b in pairwise(sorted({t for s in stretches for t in s}))
        if sum(start <= a and end >= b for start, end in stretches) > 1
    )


def _question(own: _Span, spans: Sequence[_Span], by_id: Mapping[str, _Span]) -> QuestionTime:
    within = [s for s in spans if own in _above(s, by_id)]
    attempts = [s for s in within if s.kind == "attempt"]
    paths = [s for s in within if s.kind == "path"]

    def under(path: _Span, on: str) -> list[Stretch]:
        return [(s.start, s.end) for s in within if s.spent_on == on and path in _above(s, by_id)]

    def attempt_of(path: _Span) -> int:
        above = next((s for s in _above(path, by_id) if s.kind == "attempt"), None)
        return int(above.record.get("attempt", 1)) if above is not None else 1

    marks = {s.kind: s.start for s in within if s.kind.startswith("answer.")}
    ready, checked = marks.get("answer.ready"), marks.get("answer.checked")
    chosen = marks.get("answer.chosen")
    last = attempts[-1] if attempts else None
    held = 0.0
    if last is not None and last.record.get("outcome") == "answered":
        given = _given_by(last, [p for p in paths if last in _above(p, by_id)])
        if given is not None:
            reviews = [
                s.end
                for s in within
                if s.kind == "model" and s.record.get("purpose") == REVIEW and s.start >= given.end
            ]
            ready = given.end if ready is None else ready
            decided = max([given.end, *reviews])
            checked = decided if checked is None and reviews else checked
            # The rest of the attempt with another path still running: waited for.
            until = last.end if chosen is None else chosen
            others = [min(p.end, until) for p in paths if p is not given]
            held = max([0.0, *(end - decided for end in others)])
        chosen = last.end if chosen is None else chosen
    return QuestionTime(
        question_id=str(own.trace.get("question_id", "")),
        start_ms=round(own.start, 1),
        end_ms=round(own.end, 1),
        outcome=str(own.record.get("outcome", "")),
        paths=[
            PathTime(
                path=str(p.record.get("path", "")),
                attempt=attempt_of(p),
                start_ms=round(p.start, 1),
                end_ms=round(p.end, 1),
                outcome=str(p.record.get("outcome") or p.record.get("error_type") or ""),
                model_ms=round(_covered(under(p, "model")), 1),
                sql_ms=round(_covered(under(p, "sql")), 1),
            )
            for p in paths
        ],
        together_ms=round(_together([(p.start, p.end) for p in paths]), 1),
        ready_ms=_at(ready),
        checked_ms=_at(checked),
        chosen_ms=_at(chosen),
        kept_ms=_at(marks.get("answer.kept", own.end)),
        paths_ended_ms=_at(max((p.end for p in paths), default=None)),
        held_ms=round(held, 1),
    )


def _at(ms: float | None) -> float | None:
    return None if ms is None else round(ms, 1)


def _given_by(attempt: _Span, paths: Sequence[_Span]) -> _Span | None:
    """The path that gave the attempt's answer: the one that is no reason of its."""
    failed = {f.get("path") for f in attempt.record.get("failures", [])}
    answered = [p for p in paths if p.record.get("path") not in failed]
    # A path nobody read is no reason either, begun beside the one before it in its order:
    # the answer is the one that ended first.
    return min(answered, key=lambda p: p.end, default=None)


def _model_call(span: _Span, by_id: Mapping[str, _Span]) -> ModelCall:
    usage = span.record.get("usage") or {}
    cached = usage.get("cacheReadInputTokens", 0)
    return ModelCall(
        question_id=str(span.trace.get("question_id", "")),
        purpose=str(span.record.get("purpose", "")),
        path=_path_of(span, by_id),
        start_ms=round(span.start, 1),
        elapsed_ms=round(span.end - span.start, 1),
        input_tokens=usage.get("inputTokens", 0) + cached + usage.get("cacheWriteInputTokens", 0),
        cached_tokens=cached,
        output_tokens=usage.get("outputTokens", 0),
        stop=str(span.record.get("stop") or span.record.get("error_type") or ""),
    )


def _query(span: _Span, spans: Sequence[_Span], by_id: Mapping[str, _Span]) -> QueryRun:
    engine = next((s for s in spans if s.kind == "sql.engine" and span in _above(s, by_id)), None)
    said = (engine.record.get("engine_statistics") or {}) if engine is not None else {}
    return QueryRun(
        question_id=str(span.trace.get("question_id", "")),
        path=_path_of(span, by_id),
        purpose=next((s.kind for s in _above(span, by_id) if s.kind in {"look", "premise"}), ""),
        start_ms=round(span.start, 1),
        elapsed_ms=round(span.end - span.start, 1),
        scanned_bytes=span.record.get("scanned_bytes"),
        queued_ms=said.get("QueryQueueTimeInMillis"),
        engine_ms=said.get("EngineExecutionTimeInMillis"),
        failed=span.record.get("status") == "failed",
    )
