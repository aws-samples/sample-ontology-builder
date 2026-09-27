"""Spec replay: the QuerySpecs an evaluation kept, compiled again by this release and
run, each compared with what the report recorded of it.

The model is not asked again: a spec is given as it was (ReplayEngine), so what differs
is this release's compiler, or the data. A case whose spec hash is the report's but
whose result is not ("same spec, different result") is what a release after the report
changed, or what its data did (the SQL says which: the same SQL over other rows is the
data). Queries read only, each within the question scan limit of the runner.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime

from pydantic import BaseModel

from knoria_api.evaluation import GoldFailed, run_gold
from knoria_api.questions import QuestionRunner
from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.engines import ReplayEngine
from knoria_core.query.evaluate import normalize, result_digest, same_result
from knoria_core.query.spec import QuerySpec, spec_hash


class ReplayCase(BaseModel):
    """A case as a report kept it (an evaluation's case, or a probe's shape)."""

    id: str
    question: str
    spec: QuerySpec | None = None
    spec_hash: str = ""
    sql: str = ""
    status: str = ""
    answer_rows: int = 0
    answer_sample: list[list[str | None]] = []
    answer_digest: str = ""
    gold_sql: str = ""
    as_of: date | None = None


class ReplayResult(BaseModel):
    id: str
    question: str
    spec_hash: str = ""
    # The hash the report kept is the spec's now: None when the report kept none.
    same_spec: bool | None = None
    status: str  # the answer's status now, or "no_spec"
    sql: str = ""
    same_sql: bool | None = None
    # The result now against the one recorded: by digest, or by its rows' count and
    # sample for a report that kept no digest ("sample"). None: nothing to compare.
    same_result: bool | None = None
    compared_by: str = ""
    # The result now against the gold query run now. None: no gold.
    match: bool | None = None
    answer_digest: str = ""
    answer_rows: int = 0
    answer_scanned_bytes: int = 0
    gold_scanned_bytes: int = 0
    message: str = ""


class ReplayReport(BaseModel):
    project_id: str
    knowledge_version: int
    started_at: datetime
    # The report replayed (its S3 key or file), as the operator named it.
    replayed: str = ""
    cases: list[ReplayResult]

    @property
    def same_spec_different_result(self) -> int:
        return sum(c.same_spec is not False and c.same_result is False for c in self.cases)

    @property
    def scanned_bytes(self) -> dict[str, int]:
        return {
            "answer": sum(c.answer_scanned_bytes for c in self.cases),
            "gold": sum(c.gold_scanned_bytes for c in self.cases),
        }


def _same_as_recorded(case: ReplayCase, rows: list[list[str | None]]) -> tuple[bool | None, str]:
    if case.answer_digest:
        return result_digest(rows) == case.answer_digest, "digest"
    if case.status != "answered":
        return None, ""
    sample = [[normalize(v) for v in row] for row in rows[: len(case.answer_sample)]]
    kept = [[normalize(v) for v in row] for row in case.answer_sample]
    return len(rows) == case.answer_rows and sample == kept, "sample"


def _one(
    runner: QuestionRunner, project_id: str, snapshot: KnowledgeSnapshot, case: ReplayCase
) -> ReplayResult:
    result = ReplayResult(id=case.id, question=case.question, status="no_spec")
    if case.spec is None:
        return result
    result.spec_hash = spec_hash(case.spec)
    result.same_spec = result.spec_hash == case.spec_hash if case.spec_hash else None
    try:
        found = runner.ask(
            project_id, case.question, snapshot, today=case.as_of, engine=ReplayEngine(case.spec)
        )
    except Exception as error:  # one case fails, not the replay
        return result.model_copy(
            update={"status": "failed", "message": f"{type(error).__name__}: {error}"[:500]}
        )
    rows = found.rows if found.status == "answered" else []
    same, compared_by = _same_as_recorded(case, rows)
    result = result.model_copy(
        update={
            "status": found.status,
            "sql": found.sql,
            "same_sql": found.sql == case.sql if case.sql else None,
            "same_result": same,
            "compared_by": compared_by,
            "answer_digest": result_digest(rows) if found.status == "answered" else "",
            "answer_rows": len(rows),
            "answer_scanned_bytes": found.scanned_bytes,
            "message": found.message[:500],
        }
    )
    if not case.gold_sql.strip():
        return result
    try:
        gold = run_gold(runner, project_id, snapshot, case.gold_sql)
    except GoldFailed as error:
        return result.model_copy(update={"message": f"gold: {error}"[:500]})
    matched = found.status == "answered" and same_result(gold, QueryResult(found.columns, rows, 0))
    return result.model_copy(update={"match": matched, "gold_scanned_bytes": gold.scanned_bytes})


def replay(
    runner: QuestionRunner,
    project_id: str,
    cases: list[ReplayCase],
    *,
    replayed: str = "",
    workers: int = 4,
) -> ReplayReport:
    """Each case's spec compiled and run over the runner's knowledge, as it was given:
    no model reads it again."""
    runner = replace(runner, review=False)
    snapshot = runner.snapshot(project_id)
    started = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda c: _one(runner, project_id, snapshot, c), cases))
    return ReplayReport(
        project_id=project_id,
        knowledge_version=snapshot.version,
        started_at=started,
        replayed=replayed,
        cases=results,
    )


def cases_of(report: dict, gold: dict[str, str] | None = None) -> list[ReplayCase]:
    """The cases of a stored evaluation or probe report; `gold` (case id -> gold SQL) for
    a report that kept none."""
    found = []
    for item in report.get("cases") or []:
        found.append(
            ReplayCase.model_validate(
                {**item, "gold_sql": item.get("gold_sql") or (gold or {}).get(item["id"], "")}
            )
        )
    for shape in report.get("shapes") or []:
        if shape.get("question"):
            answered = shape.get("outcome") == "held"
            found.append(
                ReplayCase(
                    id=shape["shape"],
                    question=shape["question"],
                    spec=shape.get("spec"),
                    spec_hash=shape.get("spec_hash", ""),
                    sql=shape.get("sql", ""),
                    status="answered" if answered else "",
                    answer_rows=shape.get("rows", 0),
                )
            )
    return found
