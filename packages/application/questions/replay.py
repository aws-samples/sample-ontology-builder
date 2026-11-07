"""Spec replay: the QuerySpecs an evaluation kept, compiled again by this release and
run, each compared with what the report recorded of it.

The model is not asked again: a spec is given as it was (ReplayEngine), and read on the
data clock the report kept with it (Pins: the day, each table's newest data), so the
SQL it compiles to depends on the compiler alone. A pinned case whose spec hash is the
report's but whose SQL or result is not is a change of this release's code (a result
alone differing over the same SQL: the rows under it changed). A report kept before
pins is read on today's clock, and says so. Queries read only, each within the question
scan limit of the runner.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime

from pydantic import BaseModel, Field

from application.questions.evaluation import GoldFailed, ReportedColumns, _judge, run_gold
from application.questions.pins import Pins, tables_read
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.query.column_schema import read_schema
from core.query.engines import ReplayEngine
from core.query.evaluate import normalize, result_digest
from core.query.spec import QuerySpec, spec_hash


class ReplayCase(ReportedColumns):
    """A case as a report kept it (an evaluation's case, or a probe's shape)."""

    id: str
    question: str
    spec: QuerySpec | None = None
    spec_hash: str = ""
    sql: str = ""
    status: str = ""
    answer_rows: int = 0
    answer_sample: list[list[str | None]] = Field(default_factory=list)
    answer_digest: str = ""
    gold_sql: str = ""
    as_of: date | None = None
    pins: Pins | None = None


class ReplayResult(ReportedColumns):
    id: str
    question: str
    spec_hash: str = ""
    # The hash the report kept is the spec's now: None when the report kept none.
    same_spec: bool | None = None
    status: str  # the answer's status now, or "no_spec"
    # Read on the report's data clock; False: the report kept none, read on today's.
    pinned: bool = False
    # Tables the SQL now reads that the report's pins do not hold (read as the knowledge
    # holds them): a compiler reading another table than it did.
    unpinned: list[str] = Field(default_factory=list)
    sql: str = ""
    same_sql: bool | None = None
    # The result now against the one recorded: by digest, or by its rows' count and
    # sample for a report that kept no digest ("sample"). None: nothing to compare.
    same_result: bool | None = None
    compared_by: str = ""
    # Compared separately from values and SQL. None: one side did not record roles.
    same_column_schema: bool | None = None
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
    def regressions(self) -> int:
        """Pinned cases with the report's spec whose SQL or result differs: the code."""
        return sum(
            c.pinned
            and c.same_spec is not False
            and (c.same_sql is False or c.same_result is False)
            for c in self.cases
        )

    @property
    def unpinned_cases(self) -> int:
        return sum(not c.pinned and c.status != "no_spec" for c in self.cases)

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
            project_id,
            case.question,
            snapshot,
            today=case.as_of,
            engine=ReplayEngine(case.spec),
            pins=case.pins,
        )
    except Exception as error:  # one case fails, not the replay
        return result.model_copy(
            update={"status": "failed", "message": f"{type(error).__name__}: {error}"[:500]}
        )
    rows = found.rows if found.status == "answered" else []
    schema = read_schema(found.columns, found.column_schema) if found.status == "answered" else None
    before_schema = read_schema(case.answer_columns, case.column_schema)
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
            "answer_columns": found.columns if found.status == "answered" else [],
            "column_schema": schema,
            "same_column_schema": (
                schema == before_schema
                if schema is not None and before_schema is not None
                else None
            ),
            "answer_scanned_bytes": found.scanned_bytes,
            "pinned": case.pins is not None,
            "unpinned": sorted(
                tables_read(found.sql, snapshot, found.read)
                - {snapshot.table_aliases.get(table, table) for table in case.pins.tables}
            )
            if case.pins
            else [],
            "message": (
                found.message
                if case.pins
                else f"고정값 없는 보고서: 오늘과 지금의 최신 데이터로 읽었습니다. {found.message}"
            ).strip()[:500],
        }
    )
    if not case.gold_sql.strip():
        return result
    try:
        gold = run_gold(runner, project_id, snapshot, case.gold_sql)
    except GoldFailed as error:
        return result.model_copy(update={"message": f"gold: {error}"[:500]})
    # "Matches gold" means what it means in an evaluation: the typed comparison (match_v2).
    got = QueryResult(found.columns, rows, 0, types=tuple(found.column_types))
    judge = _judge(runner, project_id, snapshot, case.gold_sql, gold)
    matched = found.status == "answered" and judge(got).match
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
                {**item, "gold_sql": item.get("gold_sql") or (gold or {}).get(item["id"], "")},
                context=STORED,
            )
        )
    for shape in report.get("shapes") or []:
        if shape.get("question"):
            answered = shape.get("outcome") == "held"
            found.append(
                ReplayCase.model_validate(
                    {
                        "id": shape["shape"],
                        "question": shape["question"],
                        "spec": shape.get("spec"),
                        "spec_hash": shape.get("spec_hash", ""),
                        "sql": shape.get("sql", ""),
                        "status": "answered" if answered else "",
                        "answer_rows": shape.get("rows", 0),
                        "pins": shape.get("pins"),
                    },
                    context=STORED,
                )
            )
    return found
