"""Evaluate frozen references with private state, shared gold and resumable checkpoints."""

import builtins
import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, fields, replace
from datetime import UTC, date, datetime
from threading import Lock
from typing import Any, Literal, Protocol

from application import process_memory
from application.documents.counted_client import Counted
from application.knowledge.ablation import ablated
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.evaluation_capture import capture_case, observed_answer, record_actual
from application.knowledge.evaluation_checks import (
    Judge,
    check_answer,
    grade_clarification,
    overall,
)
from application.knowledge.evaluation_control import (
    MODEL_SECONDS,
    WRITE_SECONDS,
    BudgetExhausted,
    EvaluationControl,
    PauseEvaluation,
    PrivateArtifacts,
    StopEvaluation,
)
from application.knowledge.evaluation_models import (
    CaseProgress,
    ChangeOutcome,
    EvaluationAnswer,
    EvaluationCheck,
    EvaluationRun,
    ReferenceCase,
    ReferenceResult,
    ReferenceRows,
)
from application.knowledge.evaluation_preparation import PreparationArtifacts, PreparationChanged
from application.knowledge.evaluation_results import (
    EXACT_DIGEST_PREFIX,
    answer_digest,
    bounded_result,
    exact_answer_digest,
    full_sql,
    preview,
    result_of,
)
from application.knowledge.evaluation_store import EvaluationConflict, EvaluationRepository
from application.questions import cost_metrics
from application.questions.evidence import partial_note
from application.questions.pins import Pins
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question
from application.questions.scoped_sql import Billed
from application.questions.verified_store import VerifiedQuery, VerifiedRepository
from core.analysis.athena import QueryResult
from core.bedrock import tokens_of
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.identifiers import on_source, physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer
from core.query.chosen_relationship import Chosen, chosen_by_asker, taken
from core.query.column_schema import project_schema, read_schema
from core.query.computed_terms import answered_word, formula_asked, options_of, questions_of
from core.query.evaluate import read_only_tables
from core.query.execution_trace import annotate, span
from core.query.explore import held_now
from core.query.explored import rested_on
from core.query.firewall import EVERYTHING, DataScope
from core.query.spec import Clarification
from core.query.terms import relationship_taken, term_from_text
from core.query.told_parts import compact_reply
from core.stopping import Cancelled

log = logging.getLogger(__name__)

RUN_SECONDS = 600  # local runs; Lambda supplies its actual remaining time
# Cases answered at once, and how many one invocation answers before it hands on.
CASE_LANES = 4
PAUSE_AFTER = 4
# The share of the function's memory past which no wave begins, and a running one is
# handed on (its state written) instead of thrashing into the timeout.
MEMORY_SHARE = 0.85
# How often a wave's thread looks at its deadline and memory, and how long its answers
# are given to hand on once told to.
JOIN_POLL_SECONDS = 2.0
PAUSE_GRACE_SECONDS = 20.0

# What an evaluation's answers cost is said under (cost_metrics); its grades under
# adapters.models.evaluation's.
EVALUATION_ENGINE = "evaluation"


# How a run's cases are answered (EvaluationRun.runtime["answer_path"], in its fingerprint):
# the data engine asked directly, or the first-screen agent, as the deployment answers its
# users' questions (Settings.agent_chat; knoria_api.chat_capabilities).
AnswerPath = Literal["engine", "agent"]


def answer_path(run: EvaluationRun) -> AnswerPath:
    return "agent" if run.runtime.get("answer_path") == "agent" else "engine"


@dataclass(kw_only=True)
class CaseRunner(QuestionRunner):
    """The run's private runner as one case is answered by the agent: the questions its
    `ask` tool records answered as a user's are (QuestionRunner.run), over the case's
    knowledge (a candidate's changes applied) and its pins, never the active version's
    or today's. Its questions and taught words are this answer's alone (in memory)."""

    case_snapshot: KnowledgeSnapshot
    case_pins: Pins
    # Whether the case's knowledge is not a stored version (a candidate's changes).
    case_changed: bool = False
    # Whether the agent's tools read the case's knowledge, not the stored version's: a
    # candidate's changes, or the parts an ablation left out (application/knowledge/
    # ablation.py), else a tool's lookup would see what its answer was computed without.
    case_served: bool = False

    @classmethod
    def of(
        cls,
        runner: QuestionRunner,
        snapshot: KnowledgeSnapshot,
        pins: Pins,
        *,
        changed: bool,
        served: bool | None = None,
    ) -> CaseRunner:
        values = {f.name: getattr(runner, f.name) for f in fields(QuestionRunner) if f.init}
        values |= {
            "questions": InMemoryQuestionRepository(membership_writes=runner.membership_writes),
            "changes": InMemoryChangeRepository(),
            # Documents describe the stored knowledge, not a candidate's (as the engine path).
            "evidence": None if changed else runner.evidence,
            "operational": False,
        }
        return cls(
            **values,
            case_snapshot=snapshot,
            case_pins=pins,
            case_changed=changed,
            case_served=changed if served is None else served,
        )

    def snapshot(
        self, project_id: str, user: str | None = None, scope: DataScope | None = None
    ) -> KnowledgeSnapshot:
        return self.case_snapshot

    def ask(self, *args: Any, **kwargs: Any) -> Answer:
        kwargs |= {"pins": self.case_pins, "today": self.case_pins.today}
        answer = observed_answer(super().ask, *args, **kwargs)
        record_actual(answer)
        return answer

    def _reference_day(self, question: Question | None = None) -> date:
        return self.case_pins.today


@dataclass
class AgentAnswered:
    """An agent's answer to one case, as its grader reads it: the composed words, the
    status and the rows of the data question it answered from (none: its words alone)."""

    answer: Answer
    turns: int
    billed_bytes: int
    documents: list[str]
    # From its first turn's acceptance to the first result it showed (agent_steps).
    first_result_ms: int | None = None


class AgentAnswers(Protocol):
    """The first-screen agent answering `question` privately (knoria_api.evaluation_agent):
    its `ask` answered by `runner`; `replies`, in turn, to what it asks back."""

    def __call__(
        self, runner: CaseRunner, run: EvaluationRun, question: str, replies: list[str]
    ) -> AgentAnswered: ...


def sql_base(snapshot: KnowledgeSnapshot, sql: str, hints: list[str]) -> str:
    """Bind SQL to its declared source, preserving canonical hints over old SQL names."""
    ids = {table.id for table in snapshot.tables}
    chosen = ids.intersection(hints)
    if not chosen:
        chosen = {snapshot.table_aliases[name] for name in hints if name in snapshot.table_aliases}
    sources = {snapshot.table(table).source_id for table in chosen}
    if len(sources) == 1:
        snapshot = on_source(snapshot, next(iter(sources)))
    names = physical_ids(snapshot)
    tables = sorted(read_only_tables(sql))
    if not tables or any(table.lower() not in names for table in tables):
        raise ValueError("기준 SQL의 소스를 하나로 식별할 수 없습니다.")
    return names[tables[0].lower()]


class EvaluationExamples:
    """Regression uses approved examples; generalization uses none of their SQL.

    Excluding the entire example source for just that case also excludes equivalent SQL
    or results under differently worded questions without querying the example set.
    Every reader of a case reads it here: a case the knowledge index finds is read again
    from this source before it is shown (verified_examples), so a generalization case is
    written with none, whatever its records, translations or caches hold.
    """

    def __init__(self, source: VerifiedRepository, case: ReferenceCase) -> None:
        self.source, self.held_out = source, case.purpose == "generalization"

    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        return [] if self.held_out else self.source.list(project_id)

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        return None if self.held_out else self.source.get(project_id, verified_id)

    def get_many(self, project_id: str, ids: tuple[str, ...]) -> dict[str, VerifiedQuery]:
        return {} if self.held_out else self.source.get_many(project_id, ids)

    def create(self, verified: VerifiedQuery) -> VerifiedQuery:
        raise RuntimeError("평가는 학습 예시를 저장하지 않습니다.")

    def put(self, verified: VerifiedQuery) -> None:
        raise RuntimeError("평가는 학습 예시를 저장하지 않습니다.")

    def replace(self, verified: VerifiedQuery) -> VerifiedQuery | None:
        raise RuntimeError("평가는 학습 예시를 저장하지 않습니다.")

    def delete(self, project_id: str, verified_id: str) -> None:
        raise RuntimeError("평가는 학습 예시를 삭제하지 않습니다.")


class ReferenceCache:
    def __init__(
        self,
        runner: QuestionRunner,
        snapshot: KnowledgeSnapshot,
        case: ReferenceCase,
        progress: CaseProgress,
        control: EvaluationControl,
        confirmed: Answer | None = None,
    ) -> None:
        """`confirmed`: the answer the case was kept from (its origin_question), whose SQL
        may be right only while the data keeps something (core.query.explored)."""
        self.runner, self.snapshot, self.case = runner, snapshot, case
        self.progress, self.control, self.confirmed = progress, control, confirmed

    def save(self) -> None:
        self.control.store.save_checkpoint(self.control.run, self.case.id, self.progress)

    def read(self, sql: str) -> QueryResult:
        self.control.check()
        if sql in self.progress.reference_errors:
            raise ValueError(self.progress.reference_errors[sql])
        if sql not in self.progress.references:
            try:
                base = sql_base(self.snapshot, sql, self.case.tables)
                run = self.runner.sql_runner(
                    self.control.run.project_id,
                    self.snapshot,
                    EVERYTHING,
                    stop=self.control.stop,
                )
                self._hold(sql, run)
                result = run(base, sql)
                kept = ReferenceRows(
                    columns=result.columns,
                    rows=result.rows,
                    types=list(result.types),
                    truncated=result.truncated,
                )
                if len(kept.model_dump_json().encode()) > 8_000_000:
                    raise ValueError("기준 결과가 너무 큽니다. 집계된 기준 SQL로 나누어 주세요.")
                self.progress.references[sql] = kept
            except Exception as error:
                self.progress.reference_errors[sql] = str(error)[:500]
                self.save()
                raise
            self.save()
        rows = self.progress.references[sql]
        return QueryResult(
            rows.columns, rows.rows, 0, truncated=rows.truncated, types=tuple(rows.types)
        )

    def _hold(self, sql: str, run: Callable[..., QueryResult]) -> None:
        """A confirmed answer's SQL is a reference only while the data keeps what it rests
        on: ValueError, saying what it no longer keeps, once it does not."""
        if self.confirmed is None or sql != self.confirmed.sql:
            return
        premises = rested_on(self.confirmed.explored)
        held, _ = held_now(premises, self.snapshot, self.case.question, run)
        if broken := " / ".join(h.said for h in held if h.holds is not True):
            raise ValueError(f"기준 SQL이 기대는 전제가 확인되지 않았습니다: {broken}")


@capture_case
def answer_case(
    runner: QuestionRunner,
    run: EvaluationRun,
    case: ReferenceCase,
    snapshot: KnowledgeSnapshot,
    pins: Pins,
    control: EvaluationControl,
    reference: ReferenceCache,
    judge: Judge | None,
    *,
    candidate: bool = False,
    agent: AgentAnswers | None = None,
) -> EvaluationAnswer:
    # Every model call this answer makes (its paths, the replies it is taught), counted
    # and said once as the evaluation's cost (cost_metrics), answered or not.
    used: dict[str, dict[str, int]] = {}
    usage_lock = Lock()

    def count(response: dict[str, Any], model_id: str) -> None:
        with usage_lock:
            kept = used.setdefault(model_id or runner.model_id, {})
            for kind, value in tokens_of(response.get("usage", {})).items():
                kept[kind] = kept.get(kind, 0) + value

    # The parts of the ontology's use the run leaves out (ablation): its answers alone; the
    # reference it is graded against is read on the whole knowledge (ReferenceCache).
    runner, snapshot = ablated(runner, snapshot, run.ablate)
    runner = runner.through(lambda client: Counted(client, count))
    try:
        return _answer_case(
            runner, run, case, snapshot, pins, control, reference, judge, candidate, agent
        )
    finally:
        for model_id, tokens in used.items():
            cost_metrics.spent(tokens, model_id, EVALUATION_ENGINE)


def _answer_case(
    runner: QuestionRunner,
    run: EvaluationRun,
    case: ReferenceCase,
    snapshot: KnowledgeSnapshot,
    pins: Pins,
    control: EvaluationControl,
    reference: ReferenceCache,
    judge: Judge | None,
    candidate: bool,
    agent: AgentAnswers | None = None,
) -> EvaluationAnswer:
    billed = Billed()
    spent = _Spent()
    path = answer_path(run)
    documents: list[str] = []
    try:
        if path == "agent":
            if agent is None:
                raise RuntimeError("이 실행 환경은 에이전트 경로로 평가할 수 없습니다.")
            changed = candidate and bool(run.changes)
            control.check(MODEL_SECONDS)
            started = time.monotonic()
            # The case's own trace: the agent's turns keep their spans as child traces.
            with span("evaluation.agent"):
                got = agent(
                    CaseRunner.of(
                        runner, snapshot, pins, changed=changed, served=changed or bool(run.ablate)
                    ),
                    run,
                    case.question,
                    list(case.replies),
                )
                annotate(
                    answer_status=got.answer.status,
                    turns=got.turns,
                    error=got.answer.message[:300] if got.answer.status == "failed" else None,
                )
            spent.elapsed += int((time.monotonic() - started) * 1000)
            spent.first_result = got.first_result_ms
            billed.add(got.billed_bytes)
            spent.turns = got.turns
            control.check()
            if control.exhausted:
                raise BudgetExhausted()
            answer, documents = got.answer, got.documents
            evidence_mode: Literal["base", "unavailable", "none"] = (
                "unavailable" if changed else "base" if answer.evidence else "none"
            )
        else:
            answer, snapshot, evidence_mode = _engine_answer(
                runner, run, case, snapshot, pins, control, billed, candidate, spent
            )
        return _graded(
            runner,
            run,
            case,
            snapshot,
            control,
            reference,
            judge,
            answer,
            billed,
            spent,
            evidence_mode,
            path,
            documents,
        )
    except Exception as error:
        return EvaluationAnswer(
            status="failed",
            billed_bytes=billed.bytes,
            elapsed_ms=spent.elapsed,
            error=f"{type(error).__name__}: {error}"[:500],
            turns=spent.turns,
            answer_path=path,
        )


@dataclass
class _Spent:
    """An answer's turns and time so far: said even when it fails partway."""

    turns: int = 0
    elapsed: int = 0
    # The agent's first useful result (AgentAnswered); the engine's is its answer.
    first_result: int | None = None


def _engine_answer(
    runner: QuestionRunner,
    run: EvaluationRun,
    case: ReferenceCase,
    snapshot: KnowledgeSnapshot,
    pins: Pins,
    control: EvaluationControl,
    billed: Billed,
    candidate: bool,
    spent: _Spent,
) -> tuple[Answer, KnowledgeSnapshot, Literal["base", "unavailable", "none"]]:
    """The data engine asked the case directly, a reply taught for each clarification: the
    knowledge it ended on is the case's, the replies' words added."""
    taught: list[dict[str, str]] = []
    # What each reply was asked (computed_terms): said with the word it is read as.
    asked_back: list[Clarification] = []
    # The relationships its replies took of those asked back (QuestionRunner's own answers).
    chose: list[Chosen] = []
    while True:
        control.check()
        spent.turns += 1
        started = time.monotonic()
        with chosen_by_asker(chose):
            answer = observed_answer(
                runner.ask,
                run.project_id,
                case.question,
                snapshot,
                scope=EVERYTHING,
                answered=taught or None,
                pins=pins,
                today=pins.today,
                later=runner.later(
                    run.project_id, EVERYTHING, today=pins.today, billed=billed, stop=control.stop
                ),
                split=runner.split_questions,
                billed=billed,
                stop=control.stop,
            )
        spent.elapsed += int((time.monotonic() - started) * 1000)
        record_actual(answer)
        control.check()
        if (
            answer.status != "needs_clarification"
            or spent.turns > len(case.replies)
            or answer.clarification is None
        ):
            break
        # Parsing a supplied clarification is setup for the next answer, not its latency.
        control.check(MODEL_SECONDS)
        reply = case.replies[spent.turns - 1]
        term = term_from_text(
            answer.clarification,
            reply,
            snapshot,
            runner.model_client(),
            runner.model_id,
            source=f"evaluation:{run.id}",
            added_by=run.requested_by,
        )
        control.check()
        snapshot = apply_changes(snapshot, [TermAdd(term=term)])
        said = compact_reply(reply)
        way = relationship_taken(answer.clarification, said, term.meaning)
        if (one := taken(answer.clarification, answer.spec, way, said)) is not None:
            chose.append(one)
        asked_back.append(answer.clarification)
        taught.append(
            answered_word(
                term, formula_asked(asked_back), questions_of(asked_back), options_of(asked_back)
            )
        )
    evidence_mode: Literal["base", "unavailable", "none"] = (
        "unavailable" if candidate and run.changes else "none"
    )
    if (
        runner.evidence
        and answer.status == "answered"
        and answer.spec is not None
        and not (candidate and run.changes)
    ):
        control.check(40)
        started = time.monotonic()
        evidence_read = runner.evidence(run.project_id, snapshot, answer.spec)
        answer.evidence = evidence_read.found
        answer.notes += partial_note(evidence_read)
        spent.elapsed += int((time.monotonic() - started) * 1000)
        evidence_mode = "base"
        control.check()
    return answer, snapshot, evidence_mode


def _graded(
    runner: QuestionRunner,
    run: EvaluationRun,
    case: ReferenceCase,
    snapshot: KnowledgeSnapshot,
    control: EvaluationControl,
    reference: ReferenceCache,
    judge: Judge | None,
    answer: Answer,
    billed: Billed,
    spent: _Spent,
    evidence_mode: Literal["base", "unavailable", "none"],
    path: AnswerPath,
    documents: list[str],
) -> EvaluationAnswer:
    record_actual(answer)
    actual = result_of(answer)
    actual_schema = read_schema(answer.columns, answer.column_schema)
    # SQL checks can read beyond the 1,000-row display bound. If an actual full result
    # cannot be obtained, checks keep the truncation and report missing evidence.
    if (
        answer.status == "answered"
        and actual.truncated
        and any(c.kind not in {"status", "latency", "scan_bytes"} for c in case.checks)
    ):
        sql = full_sql(answer)
        if sql:
            try:
                base = sql_base(
                    snapshot,
                    sql,
                    [table.id for table in answer.read.tables] if answer.read else [],
                )
                actual = runner.sql_runner(run.project_id, snapshot, EVERYTHING, stop=control.stop)(
                    base, sql
                )
                # This is a raw SQL projection. The displayed result may have names
                # inserted after execution; its roles cannot describe the new rows.
                actual_schema = None
            except Exception:
                control.check()

    def judged(check: EvaluationCheck, question: str, response: Answer) -> tuple[float, str]:
        control.check(MODEL_SECONDS)
        assert judge is not None
        value = judge(check, question, response)
        control.check()
        return value

    checks = [
        check_answer(
            c,
            case.question,
            answer,
            spent.elapsed,
            reference.read,
            judged if judge else None,
            actual=actual,
        )
        for c in case.checks
    ]
    control.check()
    # An ask-back about an open choice the case names is a correct outcome of its own.
    clarification = (
        grade_clarification(
            case.accepts_clarification,
            case.question,
            answer,
            judged if judge else None,
        )
        if answer.status == "needs_clarification" and case.accepts_clarification
        else None
    )
    control.check()
    columns, rows = preview(actual)
    verdict = overall(checks, answer.status, clarification)
    if (
        verdict == "passed"
        and answer.status == "answered"
        and answer.coverage.get("state") in {"partial", "unverified"}
    ):
        verdict = "unverified"
    return EvaluationAnswer(
        status=answer.status,
        engine=answer.engine,
        message=(answer.message or answer.reason_shown)[:4000],
        sql=answer.sql[:32_000],
        columns=columns,
        column_schema=project_schema(actual_schema, range(len(columns))),
        rows=rows,
        total_rows=answer.total_rows if actual.truncated else len(actual.rows),
        row_lower_bound=len(actual.rows),
        truncated=actual.truncated,
        elapsed_ms=spent.elapsed,
        first_result_ms=spent.first_result if path == "agent" else spent.elapsed,
        billed_bytes=billed.bytes,
        checks=checks,
        verdict=verdict,
        passed_by=(
            ("clarification" if clarification is not None else "answer")
            if verdict == "passed"
            else ""
        ),
        clarification=clarification,
        turns=spent.turns,
        result_digest=answer_digest(answer, actual),
        exact_result_digest=exact_answer_digest(answer, actual),
        evidence_mode=evidence_mode,
        answer_path=path,
        documents=documents,
        coverage=answer.coverage,
    )


def over_memory_limit() -> bool:
    """Whether this process holds more of its function's memory than a wave may begin
    or go on with (MEMORY_SHARE)."""
    return process_memory.share_used() >= MEMORY_SHARE


def _join(
    futures: list[Future[ReferenceResult]],
    control: EvaluationControl,
    over_memory: Callable[[], bool],
) -> bool:
    """Wait for a wave's cases, at most until its state must be written: True, all of
    them ended. Its answers' own checks stop them before the deadline, but only when
    they reach one: a lane in a long read, or a process thrashing near its memory
    limit, reaches none (eval-20261020133620: silent for 800 s, then timed out, the
    run left "running" until its lease expired). On the deadline's write margin, or
    the memory guard, the answers are told to hand on (control.pause); those that have
    not, PAUSE_GRACE_SECONDS later or at the margin, are left: their writes carry the
    run's lease, which the written state ends."""
    pending = set(futures)
    paused_at: float | None = None
    while pending:
        _, pending = wait(pending, timeout=JOIN_POLL_SECONDS)
        if not pending:
            return True
        at_margin = control.remaining_s() <= WRITE_SECONDS
        if paused_at is None and (at_margin or over_memory()):
            log.warning(
                "evaluation.wave_paused run=%s reason=%s rss_mb=%d",
                control.run.id,
                "deadline" if at_margin else "memory",
                process_memory.resident_mb(),
            )
            control.pause()
            paused_at = time.monotonic()
        elif paused_at is not None and (
            at_margin or time.monotonic() - paused_at >= PAUSE_GRACE_SECONDS
        ):
            return False
    return True


def outcome(old: EvaluationAnswer, new: EvaluationAnswer | None) -> ChangeOutcome:
    if new is None or old.verdict == "unverified" or new.verdict == "unverified":
        return "unverified"
    if old.verdict == "failed" and new.verdict == "passed":
        return "improved"
    if old.verdict == "passed" and new.verdict == "failed":
        return "regressed"
    # An old checkpoint has only the normalized digest and a display preview. Neither
    # can establish whether full values stayed the same under the exact comparison.
    digests = (old.exact_result_digest, new.exact_result_digest)
    if not all(value.startswith(EXACT_DIGEST_PREFIX) for value in digests):
        return "unverified"
    if old.exact_result_digest != new.exact_result_digest:
        return "changed"
    return "unchanged"


def settle_handed_on(run: EvaluationRun) -> bool:
    """A run claimed again whose invocation before handed on (paused at its deadline)
    with queries or model calls reserved and never settled: they ended with it. Left
    reserved, every query of the new invocation waits for room that never comes until its
    own deadline, and the run hands on again without a case (eval-20261129041215: 3 hours
    at 10 of 47). What they scanned or spent is not known, said so as a dead invocation's
    is (evaluation_store.expire). Whether there was any."""
    if not (run.reserved_bytes or run.model_reserved_micros):
        return False
    run.unknown_bytes += run.reserved_bytes
    run.reserved_bytes = 0
    run.model_unknown_micros += run.model_reserved_micros
    run.model_reserved_micros = 0
    return True


def execute(
    store: EvaluationRepository,
    runner: QuestionRunner,
    project_id: str,
    run_id: str,
    judge: Judge | None = None,
    continuation: Callable[[str, str], None] | None = None,
    remaining_s: Callable[[], float] | None = None,
    agent: AgentAnswers | None = None,
    diagnostic_cleanup: Callable[[str], object] | None = None,
    over_memory: Callable[[], bool] = over_memory_limit,
) -> None:
    """`agent`: how the first-screen agent answers a case, for a run recorded on the agent
    path (answer_path); a run on it without one fails before it answers any case.
    `over_memory`: whether the process is past what a wave may use (MEMORY_SHARE)."""
    if not store.claim_run(project_id, run_id):
        return
    run = store.get_run(project_id, run_id)
    if run is None:
        return
    if settle_handed_on(run):
        store.budget(run)
    deadline = time.monotonic() + RUN_SECONDS
    control = EvaluationControl(
        store, run, remaining_s or (lambda: deadline - time.monotonic()), runner.project_open
    )
    control.diagnostic_cleanup = diagnostic_cleanup or runner.artifacts.delete
    more = False
    try:
        private = replace(
            runner,
            questions=InMemoryQuestionRepository(membership_writes=runner.membership_writes),
            changes=InMemoryChangeRepository(),
            artifacts=PrivateArtifacts(runner.artifacts),
            version=run.base_version,
            query_factory=control.factory(runner.query_factory),
            scoped_query=control.scoped(runner.scoped_query),
            model_client=control.client(runner.model_client),
            patient_client=(
                control.client(runner.patient_client) if runner.patient_client is not None else None
            ),
            # Parts answered here, as many at a time as the worker runs them.
            start_part=None,
            parts_together=True,
        )
        if run.model_id not in private.choices or run.candidate_model_id not in private.choices:
            raise ValueError("평가에 선택한 모델이 더 이상 허용되지 않습니다.")
        if answer_path(run) == "agent" and agent is None:
            raise ValueError("이 실행 환경은 에이전트 경로로 평가할 수 없습니다.")
        before = private.snapshot(project_id)
        preparation = PreparationArtifacts(runner, before, control)
        private = replace(private, artifacts=preparation)
        after = apply_changes(before, run.changes)
        completed = {(r.case_id, r.revision) for r in run.results}
        pending = [c for c in run.cases if (c.id, c.revision) not in completed]

        def judged_case(case: ReferenceCase) -> ReferenceResult:
            control.check(MODEL_SECONDS)
            preparation.check()
            per_case = replace(private, verified=EvaluationExamples(runner.verified, case))
            baseline = per_case.with_model(run.model_id)
            candidate = per_case.with_model(run.candidate_model_id)
            progress = store.checkpoint(run, case.id)
            origin = (
                runner.questions.get(project_id, case.origin_question)
                if case.origin_question
                else None
            )
            reference = ReferenceCache(
                baseline, before, case, progress, control, origin.answer if origin else None
            )
            if progress.pins is None:
                # The operational pin path measures newest data and applies the as-of bound.
                with preparation.calendar(case.as_of or run.today):
                    progress.pins = baseline.pin(project_id, before, case.as_of or run.today)
                preparation.check()
                control.check()
                reference.save()
            old = progress.before
            if old is None:
                old = answer_case(
                    baseline,
                    run,
                    case,
                    before,
                    progress.pins,
                    control,
                    reference,
                    judge,
                    agent=agent,
                )
                progress.before = old
                reference.save()
            new = (
                answer_case(
                    candidate,
                    run,
                    case,
                    after,
                    progress.pins,
                    control,
                    reference,
                    judge,
                    candidate=True,
                    agent=agent,
                )
                if run.compare
                else None
            )
            change = outcome(old, new)
            preparation.check()
            return bounded_result(
                ReferenceResult(
                    case_id=case.id,
                    revision=case.revision,
                    title=case.title,
                    before=old,
                    after=new,
                    change=change,
                    observed_change=change,
                )
            )

        # Cases are answered a wave at a time (CASE_LANES at once): a case's time is its
        # model calls, which wait on the provider; warehouse queries stay serialized by
        # the control's lock, so the run's aggregate scan budget holds as before. Results
        # are written here, in case order, by this thread alone.
        processed = 0
        while pending:
            if continuation is not None and processed >= PAUSE_AFTER:
                raise PauseEvaluation()
            # A wave begun near the memory limit thrashes past the deadline: hand on.
            if processed and over_memory():
                raise PauseEvaluation()
            wave, pending = pending[:CASE_LANES], pending[CASE_LANES:]
            lanes = ThreadPoolExecutor(max_workers=len(wave))
            try:
                futures = [lanes.submit(judged_case, case) for case in wave]
                joined = _join(futures, control, over_memory)
            finally:
                # Never wait on a lane past the guard: the run's state is written first.
                lanes.shutdown(wait=False, cancel_futures=True)
            failure: BaseException | None = None if joined else PauseEvaluation()
            for future in futures:
                if not future.done():
                    continue
                error = future.exception()
                if error is not None:
                    failure = failure or error
                    continue
                result = future.result()
                store.save_result(run, result)
                run.results.append(result)
                store.save_run(run)
                processed += 1
            # The worker's peak memory after each wave: a worker killed for memory says
            # nothing itself (eval-20261019025614), its last wave's line does.
            log.info(
                "evaluation.wave run=%s path=%s cases=%d done=%d of=%d peak_mb=%d rss_mb=%d",
                run.id,
                answer_path(run),
                len(wave),
                len(run.results),
                len(run.cases),
                process_memory.peak_mb(),
                process_memory.resident_mb(),
            )
            if failure is not None:
                raise failure
        run.status = "completed"
    except PauseEvaluation:
        more = continuation is not None
        run.status = "queued" if more else "interrupted"
        run.error = "" if more else "실행 시간이 끝났습니다. 남은 사례부터 이어서 실행하세요."
    except BudgetExhausted:
        run.status = "failed"
        run.error = "이 실행의 모델 비용 또는 스캔 예산에 도달했습니다. 완료한 사례만 판정했습니다."
    except PreparationChanged as error:
        run.status, run.error = "failed", str(error)
    except StopEvaluation:
        run.status = "cancelled"
    except Cancelled:
        # A provider stopped between checks. No partial answer becomes a completed case.
        more = continuation is not None and not store.stopped(run)
        run.status = "queued" if more else "interrupted"
        run.error = "실행이 중단되었습니다. 완료한 사례는 보존했습니다."
    except Exception as error:
        run.status = "failed"
        run.error = f"{type(error).__name__}: {error}"[:500]
    finally:
        run.finished_at = None if more else datetime.now(UTC)
        if runner.project_open(project_id):
            try:
                store.save_run(run)
            except EvaluationConflict:
                more = False  # A late worker may not overwrite the next owner or a cancellation.
    if more and continuation is not None and runner.project_open(project_id):
        try:
            continuation(project_id, run_id)
        except Exception as error:
            store.fail_queued(
                project_id, run_id, f"다음 평가를 시작하지 못했습니다: {type(error).__name__}"
            )
