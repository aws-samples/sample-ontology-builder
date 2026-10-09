"""Run frozen reference cases on active and proposed knowledge without publishing either."""

import builtins
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from application.analysis.analysis import Stop
from application.knowledge.change_store import InMemoryChangeRepository
from application.knowledge.evaluation_checks import Judge, check_answer, overall
from application.knowledge.evaluation_models import (
    ChangeOutcome,
    EvaluationAnswer,
    EvaluationRun,
    ReferenceCase,
    ReferenceResult,
)
from application.knowledge.evaluation_store import EvaluationRepository
from application.questions.pins import Pins, TablePin
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository
from application.questions.scoped_sql import Billed
from application.questions.verified_store import VerifiedQuery, VerifiedRepository
from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.query.evaluate import read_only_tables
from core.query.firewall import EVERYTHING
from core.query.terms import term_from_text

# Leave time for the worker to write partial results before its invocation ends.
RUN_SECONDS = 600


class EvaluationExamples:
    """Production examples remain available, except the run's held-out questions.

    The reference registry is never an example source. A read-only wrapper also prevents
    future answering code from accidentally recording examples during an evaluation.
    """

    def __init__(self, source: VerifiedRepository, run: EvaluationRun) -> None:
        self.source = source
        held = [c for c in run.cases if c.purpose == "generalization"]
        self.words = {" ".join(c.question.casefold().split()) for c in held}
        self.ids = {c.origin_question for c in held if c.origin_question}

    def _keeps(self, query: VerifiedQuery) -> bool:
        return (
            query.question_id not in self.ids
            and " ".join(query.question.casefold().split()) not in self.words
        )

    def list(self, project_id: str) -> builtins.list[VerifiedQuery]:
        return [q for q in self.source.list(project_id) if self._keeps(q)]

    def get(self, project_id: str, verified_id: str) -> VerifiedQuery | None:
        query = self.source.get(project_id, verified_id)
        return query if query and self._keeps(query) else None

    def put(self, verified: VerifiedQuery) -> None:
        raise RuntimeError("평가는 학습 예시를 저장하지 않습니다.")

    def delete(self, project_id: str, verified_id: str) -> None:
        raise RuntimeError("평가는 학습 예시를 삭제하지 않습니다.")


def answer_case(
    runner: QuestionRunner,
    run: EvaluationRun,
    case: ReferenceCase,
    snapshot: KnowledgeSnapshot,
    deadline: float,
    judge: Judge | None,
) -> EvaluationAnswer:
    started = time.monotonic()
    billed = Billed()
    reference_bytes = 0
    stop = Stop(run.project_id, run.id, lambda: time.monotonic() >= deadline)
    day = case.as_of or run.today
    pins = Pins(
        today=day,
        tables={
            t.id: TablePin(latest_partition=t.latest_partition, newest_date=t.newest_date)
            for t in snapshot.tables
        },
    )
    turns = 0
    try:
        taught: list[dict[str, str]] = []
        while True:
            turns += 1
            answer = runner.ask(
                run.project_id,
                case.question,
                snapshot,
                scope=EVERYTHING,
                answered=taught or None,
                pins=pins,
                today=day,
                later=runner.later(run.project_id, EVERYTHING, today=day, billed=billed, stop=stop),
                split=runner.split_questions,
                billed=billed,
                stop=stop,
            )
            if answer.status != "needs_clarification" or turns > len(case.replies):
                break
            if answer.clarification is None:
                break
            term = term_from_text(
                answer.clarification,
                case.replies[turns - 1],
                snapshot,
                runner.model_client(),
                runner.model_id,
                source=f"evaluation:{run.id}",
                added_by=run.requested_by,
            )
            snapshot = apply_changes(snapshot, [TermAdd(term=term)])
            taught.append({"term": term.term, "meaning": term.meaning})
        if runner.evidence and answer.status == "answered" and answer.spec is not None:
            answer.evidence = runner.evidence(run.project_id, snapshot, answer.spec)
        elapsed = int((time.monotonic() - started) * 1000)

        def reference(sql: str) -> QueryResult:
            nonlocal reference_bytes
            tables = sorted(read_only_tables(sql))
            if not tables:
                raise ValueError("기준 SQL은 프로젝트의 테이블을 읽어야 합니다.")
            meter = Billed()
            try:
                return runner.sql_runner(run.project_id, snapshot, EVERYTHING, meter, stop)(
                    tables[0], sql
                )
            finally:
                reference_bytes += meter.bytes

        results = [
            check_answer(c, case.question, answer, elapsed, reference, judge) for c in case.checks
        ]
        return EvaluationAnswer(
            status=answer.status,
            engine=answer.engine,
            message=answer.message or answer.reason_shown,
            sql=answer.sql,
            columns=answer.columns,
            rows=answer.rows[:20],
            total_rows=len(answer.rows),
            elapsed_ms=elapsed,
            billed_bytes=billed.bytes,
            reference_bytes=reference_bytes,
            checks=results,
            verdict=overall(results),
            turns=turns,
        )
    except Exception as error:
        return EvaluationAnswer(
            status="failed",
            billed_bytes=billed.bytes,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            error=f"{type(error).__name__}: {error}"[:500],
            turns=turns,
        )


def execute(
    store: EvaluationRepository,
    runner: QuestionRunner,
    project_id: str,
    run_id: str,
    judge: Judge | None = None,
    continuation: Callable[[str, str], None] | None = None,
) -> None:
    if not store.claim_run(project_id, run_id):
        return
    run = store.get_run(project_id, run_id)
    if run is None:
        return
    deadline = time.monotonic() + RUN_SECONDS
    more = False
    processed = 0
    try:
        # No evaluation learns into conversations, pending changes, or verified examples.
        private = replace(
            runner,
            questions=InMemoryQuestionRepository(),
            changes=InMemoryChangeRepository(),
            verified=EvaluationExamples(runner.verified, run),
            version=run.base_version,
        )
        if run.model_id not in private.choices or run.candidate_model_id not in private.choices:
            raise ValueError("평가에 선택한 모델이 더 이상 허용되지 않습니다.")
        before = private.snapshot(project_id)
        after = apply_changes(before, run.changes)
        baseline = private.with_model(run.model_id)
        candidate = private.with_model(run.candidate_model_id)
        completed = {(r.case_id, r.revision) for r in run.results}
        for case in run.cases:
            if (case.id, case.revision) in completed:
                continue
            if not runner.project_open(project_id):
                return
            if continuation is not None and (processed >= 4 or time.monotonic() > deadline - 120):
                run.status = "queued"
                more = True
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("실행 시간 안에 남은 기준 질문을 확인하지 못했습니다.")
            old = answer_case(baseline, run, case, before, deadline, judge)
            new = answer_case(candidate, run, case, after, deadline, judge) if run.compare else None
            change: ChangeOutcome = "unverified"
            if new and old.verdict != "unverified" and new.verdict != "unverified":
                change = (
                    "improved"
                    if old.verdict == "failed" and new.verdict == "passed"
                    else "regressed"
                    if old.verdict == "passed" and new.verdict == "failed"
                    else "unchanged"
                )
            run.results.append(
                ReferenceResult(
                    case_id=case.id,
                    revision=case.revision,
                    title=case.title,
                    before=old,
                    after=new,
                    change=change,
                )
            )
            store.save_run(run)
            processed += 1
        if not more:
            run.status = "completed"
    except Exception as error:
        run.status = "failed"
        run.error = f"{type(error).__name__}: {error}"[:500]
    finally:
        run.finished_at = None if more else datetime.now(UTC)
        if runner.project_open(project_id):
            store.save_run(run)
    # No writes after scheduling: the next invocation may already have claimed the run.
    if more and continuation is not None and runner.project_open(project_id):
        try:
            continuation(project_id, run_id)
        except Exception as error:
            store.fail_queued(
                project_id, run_id, f"다음 평가를 시작하지 못했습니다: {type(error).__name__}"
            )
