"""Execution accuracy over a set of questions with gold SQL.

Each question goes through the same path as a user's (active knowledge, model,
compiler, Athena); its gold query runs where the gold query's tables live.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from pydantic import BaseModel

from knoria_api.questions import QuestionRunner
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.evaluate import NotReadOnly, read_only_tables, same_result
from knoria_core.query.path import PathAnswer

SAMPLE_ROWS = 5


class EvalCase(BaseModel):
    id: str
    question: str
    gold_sql: str
    tags: list[str] = []


class EngineResult(BaseModel):
    """How the Ontop path did on the same case."""

    status: str  # answered | not_answerable | failed
    match: bool = False
    sparql: str = ""
    sql: str = ""
    message: str = ""
    answer_rows: int = 0
    answer_sample: list[list[str | None]] = []


# A path after the QuerySpec, scored on its own: (question, snapshot) -> its answer.
Engine = Callable[[str, KnowledgeSnapshot], PathAnswer]


class CaseResult(BaseModel):
    id: str
    question: str
    tags: list[str]
    status: str  # the answer's status, or "gold_failed"
    match: bool
    sql: str = ""
    message: str = ""
    gold_rows: int = 0
    answer_rows: int = 0
    gold_sample: list[list[str | None]] = []
    answer_sample: list[list[str | None]] = []
    elapsed_ms: dict[str, int] = {}
    ontop: EngineResult | None = None


class EvaluationReport(BaseModel):
    project_id: str
    knowledge_version: int
    started_at: datetime
    cases: list[CaseResult]

    @property
    def matched(self) -> int:
        return sum(c.match for c in self.cases)

    @property
    def ontop_matched(self) -> int:
        return sum(bool(c.ontop and c.ontop.match) for c in self.cases)


def evaluate(
    runner: QuestionRunner,
    project_id: str,
    cases: list[EvalCase],
    *,
    workers: int = 4,
    ontop: Engine | None = None,
) -> EvaluationReport:
    snapshot = runner.snapshot(project_id)
    started = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda c: _case(runner, project_id, snapshot, c, ontop), cases))
    return EvaluationReport(
        project_id=project_id,
        knowledge_version=snapshot.version,
        started_at=started,
        cases=results,
    )


def _case(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    case: EvalCase,
    ontop: Engine | None,
) -> CaseResult:
    result = CaseResult(
        id=case.id, question=case.question, tags=case.tags, status="failed", match=False
    )
    run = runner.sql_runner(project_id, snapshot)
    try:
        tables = read_only_tables(case.gold_sql)
        gold = run(next(iter(sorted(tables))), case.gold_sql)
    except (NotReadOnly, QueryFailed, StopIteration, LookupError) as error:
        return result.model_copy(update={"status": "gold_failed", "message": str(error)[:500]})
    try:
        answer = runner.ask(project_id, case.question, snapshot)
    except Exception as error:  # a throttled model call fails this case, not the run
        return result.model_copy(update={"message": f"{type(error).__name__}: {error}"[:500]})
    rows = answer.rows if answer.status == "answered" else []
    if ontop is not None:
        result.ontop = _ontop_case(ontop, case, snapshot, gold)
    return result.model_copy(
        update={
            "status": answer.status,
            "match": answer.status == "answered"
            and same_result(gold, QueryResult(answer.columns, rows, 0)),
            "sql": answer.sql,
            "message": answer.message,
            "gold_rows": len(gold.rows),
            "answer_rows": len(rows),
            "gold_sample": gold.rows[:SAMPLE_ROWS],
            "answer_sample": rows[:SAMPLE_ROWS],
            "elapsed_ms": answer.elapsed_ms,
        }
    )


def _ontop_case(
    engine: Engine, case: EvalCase, snapshot: KnowledgeSnapshot, gold: QueryResult
) -> EngineResult:
    try:
        got = engine(case.question, snapshot)
    except Exception as error:
        return EngineResult(status="failed", message=f"{type(error).__name__}: {error}"[:500])
    answered = got.status == "answered"
    return EngineResult(
        status=got.status,
        match=answered and same_result(gold, QueryResult(got.columns, got.rows, 0)),
        sparql=got.source,
        sql=got.sql,
        message=got.message[:500],
        answer_rows=len(got.rows),
        answer_sample=got.rows[:SAMPLE_ROWS],
    )
