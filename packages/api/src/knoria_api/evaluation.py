"""Execution accuracy over a set of questions with gold SQL.

Each question goes through the same path as a user's (active knowledge, model,
compiler, Athena); its gold query runs where the gold query's tables live.
"""

import logging
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime

from pydantic import BaseModel

from knoria_api.questions import Pins, QuestionRunner, tables_read
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.answer import goes_on
from knoria_core.query.evaluate import (
    NotReadOnly,
    Verdict,
    compare_results,
    read_only_tables,
    result_digest,
    same_result,
    tie_query,
)
from knoria_core.query.path import Fallthrough, PathAnswer
from knoria_core.query.spec import QuerySpec, spec_hash

SAMPLE_ROWS = 5


class EvalCase(BaseModel):
    id: str
    question: str
    # Empty: a question whose gold is still to be written (scripts/knoria_ops.py gold-sheet).
    gold_sql: str = ""
    # Who wrote the gold: the customer's data team, or whoever built the system. EX over
    # gold the builder wrote is not independent; the report says whose gold it is.
    gold_by: str = ""
    # The day the question is asked on, so "어제" means what the gold means; None: today.
    as_of: date | None = None
    tags: list[str] = []
    notes: str = ""


log = logging.getLogger(__name__)


class EngineResult(BaseModel):
    """How a path after the QuerySpec (Ontop, SQL the model writes) did on the same case,
    taken on its own."""

    status: str  # answered | not_answerable | failed
    match: bool = False
    # The same answer by the comparison by type (evaluate.compare_results), beside the
    # six-digit one for a release: None when it was not read so.
    match_v2: bool | None = None
    sparql: str = ""
    sql: str = ""
    message: str = ""
    answer_rows: int = 0
    answer_sample: list[list[str | None]] = []
    scanned_bytes: int = 0
    # What decided match_v2, as the QuerySpec's verdict_v2 says it.
    verdict_v2: str = ""


# A path after the QuerySpec, scored on its own: (question, snapshot) -> its answer.
Engine = Callable[[str, KnowledgeSnapshot], PathAnswer]


class CaseResult(BaseModel):
    id: str
    question: str
    tags: list[str]
    gold_by: str = ""
    status: str  # the answer's status, or "gold_failed" / "no_gold"
    match: bool
    # By the comparison by type, beside `match` for a release (finding 5): the verdict,
    # and what decided it (the first difference, order compared, types inferred or
    # mixed). None: not read so.
    match_v2: bool | None = None
    verdict_v2: str = ""
    sql: str = ""
    # The QuerySpec the question was read as, and its identity (spec_hash): a later
    # release compiles it again (knoria_ops.py replay), and two reports' cases with one
    # hash asked the compiler one thing.
    spec: QuerySpec | None = None
    spec_hash: str = ""
    gold_sql: str = ""
    # The whole results, hashed (result_digest): the sample is five rows of them.
    answer_digest: str = ""
    gold_digest: str = ""
    # The data clock the answer was read on (the day, each table it read's newest data):
    # a replay compiles the spec with exactly these. None: kept before they were.
    pins: Pins | None = None
    message: str = ""
    # Why the first reading was sent back, when the answer is a second one (the
    # compiler's refusal, a date picked among no row): what each refusal costs a release.
    retried: str = ""
    gold_rows: int = 0
    answer_rows: int = 0
    gold_sample: list[list[str | None]] = []
    answer_sample: list[list[str | None]] = []
    # What Athena scanned for the answer's query and for the gold's, each on its own: a
    # release's cost compared case by case with the one before.
    answer_scanned_bytes: int = 0
    gold_scanned_bytes: int = 0
    elapsed_ms: dict[str, int] = {}
    ontop: EngineResult | None = None
    direct: EngineResult | None = None
    # Why the QuerySpec passed the question on, when it did.
    fallthrough: list[Fallthrough] = []
    # The paths in turn, as a question is answered: the one that answered, and whether
    # its result is the gold one.
    cascade_engine: str = ""
    cascade_match: bool = False
    # Whether that path answered (a refusal is the QuerySpec's last word, not an answer).
    cascade_answered: bool = False


class EvaluationReport(BaseModel):
    project_id: str
    knowledge_version: int
    started_at: datetime
    cases: list[CaseResult]
    # The paths it ran ("queryspec", then "ontop", "direct" as given): what its cascade is
    # the cascade of. Empty: kept before this was.
    paths: list[str] = []

    @property
    def scored(self) -> int:
        """The cases with gold to compare with."""
        return sum(c.status != "no_gold" for c in self.cases)

    @property
    def gold_by(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for case in self.cases:
            if case.status != "no_gold":
                found[case.gold_by or "unknown"] = found.get(case.gold_by or "unknown", 0) + 1
        return found

    @property
    def matched(self) -> int:
        return sum(c.match for c in self.cases)

    @property
    def ontop_matched(self) -> int:
        return sum(bool(c.ontop and c.ontop.match) for c in self.cases)

    @property
    def direct_matched(self) -> int:
        return sum(bool(c.direct and c.direct.match) for c in self.cases)

    @property
    def matched_v2(self) -> int:
        """By the comparison by type (finding 5): beside `matched` for a release."""
        return sum(bool(c.match_v2) for c in self.cases)

    @property
    def ontop_matched_v2(self) -> int:
        return sum(bool(c.ontop and c.ontop.match_v2) for c in self.cases)

    @property
    def direct_matched_v2(self) -> int:
        return sum(bool(c.direct and c.direct.match_v2) for c in self.cases)

    @property
    def flipped_v2(self) -> list[dict[str, str]]:
        """Each case whose verdict the comparison by type turns, on each path, with what
        decided it: the re-score of this run."""
        flips = []
        for c in self.cases:
            if c.match_v2 is not None and c.match != c.match_v2 and c.status != "no_gold":
                flips.append(
                    {"id": c.id, "path": "queryspec", "v1": str(c.match), "why": c.verdict_v2}
                )
            for path, found in (("ontop", c.ontop), ("direct", c.direct)):
                if found and found.match_v2 is not None and found.match != found.match_v2:
                    flips.append(
                        {"id": c.id, "path": path, "v1": str(found.match), "why": found.verdict_v2}
                    )
        return flips

    @property
    def cascade_matched(self) -> int:
        return sum(c.cascade_match for c in self.cases)

    @property
    def cascade_v2(self) -> dict[str, bool | None]:
        """Each case's cascade verdict by the comparison by type, worked out again from
        what it kept (cascade_by_type); None for a case none of whose answers was read so."""
        return {
            c.id: cascade_by_type(c)[1]
            if any(r is not None and r.match_v2 is not None for r in (c, c.ontop, c.direct))
            else None
            for c in self.cases
        }

    @property
    def cascade_matched_v2(self) -> int:
        """The cascade's EX by the comparison by type: beside `cascade_matched`."""
        return sum(bool(matched) for matched in self.cascade_v2.values())

    @property
    def scanned_bytes(self) -> dict[str, int]:
        """What the run scanned in all: the answers' queries and the gold queries."""
        return {
            "answer": sum(c.answer_scanned_bytes for c in self.cases),
            "gold": sum(c.gold_scanned_bytes for c in self.cases),
        }

    @property
    def by_path(self) -> dict[str, dict[str, int]]:
        """The cascade taken apart: for each path, the cases it answered and matched.
        An accuracy is only the compiler's when the QuerySpec gave the answers."""
        paths: dict[str, dict[str, int]] = {}
        for case in self.cases:
            if case.status == "no_gold":
                continue
            path = paths.setdefault(case.cascade_engine or "none", {"answered": 0, "matched": 0})
            path["answered"] += case.cascade_answered
            path["matched"] += case.cascade_match
        return paths


def evaluate(
    runner: QuestionRunner,
    project_id: str,
    cases: list[EvalCase],
    *,
    workers: int = 4,
    ontop: Engine | None = None,
    direct: Engine | None = None,
) -> EvaluationReport:
    """Each path scored on its own, and the cascade from them: the QuerySpec's answer,
    or when it passed the question on, the first later path that answered."""
    snapshot = runner.snapshot(project_id)
    started = datetime.now(UTC)
    later = [p for p in (("ontop", ontop), ("direct", direct)) if p[1] is not None]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda c: _case(runner, project_id, snapshot, c, later), cases))
    return EvaluationReport(
        project_id=project_id,
        knowledge_version=snapshot.version,
        started_at=started,
        cases=results,
        paths=["queryspec", *(name for name, _ in later)],
    )


class GoldFailed(Exception):
    """A gold query that is not one read-only SELECT, or did not run."""


def run_gold(
    runner: QuestionRunner, project_id: str, snapshot: KnowledgeSnapshot, sql: str
) -> QueryResult:
    """A gold query, run where its tables live, if it only reads them."""
    try:
        tables = read_only_tables(sql)
        return runner.sql_runner(project_id, snapshot)(next(iter(sorted(tables))), sql)
    except (NotReadOnly, QueryFailed, StopIteration, LookupError) as error:
        raise GoldFailed(str(error)) from error


def _case(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    case: EvalCase,
    later: list[tuple[str, Engine]],
) -> CaseResult:
    result = CaseResult(
        id=case.id,
        question=case.question,
        tags=case.tags,
        gold_by=case.gold_by,
        status="failed",
        match=False,
    )
    if not case.gold_sql.strip():
        return result.model_copy(update={"status": "no_gold"})
    result.gold_sql = case.gold_sql
    try:
        gold = run_gold(runner, project_id, snapshot, case.gold_sql)
    except GoldFailed as error:
        return result.model_copy(update={"status": "gold_failed", "message": str(error)[:500]})
    try:
        # Measured once, then read: what the report keeps is what the answer read.
        pins = runner.pin(project_id, snapshot, case.as_of)
        answer = runner.ask(project_id, case.question, snapshot, pins=pins)
    except Exception as error:  # a throttled model call fails this case, not the run
        return result.model_copy(update={"message": f"{type(error).__name__}: {error}"[:500]})
    result.pins = pins.only(tables_read(answer.sql))
    rows = answer.rows if answer.status == "answered" else []
    # The answer with the engine's types for its columns: compared by them, not guessed.
    got = QueryResult(answer.columns, rows, 0, types=tuple(answer.column_types))
    matched = answer.status == "answered" and same_result(gold, got)
    judge = _judge(runner, project_id, snapshot, case.gold_sql, gold)
    verdict = judge(got) if answer.status == "answered" else None
    engines = {name: _engine_case(engine, case, snapshot, gold, judge) for name, engine in later}
    cascade_engine, cascade_match, cascade_answered = cascade(
        answer.status, matched, answer.fallthrough, engines
    )
    return result.model_copy(
        update={
            "ontop": engines.get("ontop"),
            "direct": engines.get("direct"),
            "fallthrough": answer.fallthrough,
            "cascade_engine": cascade_engine,
            "cascade_match": cascade_match,
            "cascade_answered": cascade_answered,
            "status": answer.status,
            "match": matched,
            "match_v2": verdict.match if verdict else False,
            "verdict_v2": _said(verdict) if verdict else "",
            "sql": answer.sql,
            "spec": answer.spec,
            "spec_hash": spec_hash(answer.spec) if answer.spec else "",
            "answer_digest": result_digest(rows) if answer.status == "answered" else "",
            "gold_digest": result_digest(gold.rows),
            "message": answer.message,
            "retried": next(
                (str(n.params["reason"]) for n in answer.notes if n.code == "answer.retried"), ""
            ),
            "gold_rows": len(gold.rows),
            "answer_rows": len(rows),
            "gold_sample": gold.rows[:SAMPLE_ROWS],
            "answer_sample": rows[:SAMPLE_ROWS],
            "answer_scanned_bytes": answer.scanned_bytes,
            "gold_scanned_bytes": gold.scanned_bytes,
            "elapsed_ms": answer.elapsed_ms,
        }
    )


def verdict(result: CaseResult | EngineResult | None) -> bool:
    """A case's or an engine's verdict by the comparison by type (match_v2), or the
    six-digit one when it was not read so: a report kept before v2 stays comparable."""
    if result is None:
        return False
    return result.match if result.match_v2 is None else result.match_v2


def _v1(engine: EngineResult) -> bool:
    return engine.match


def cascade(
    status: str,
    matched: bool,
    fallthrough: list[Fallthrough],
    engines: dict[str, EngineResult],
    *,
    judged: Callable[[EngineResult], bool] = _v1,
) -> tuple[str, bool, bool]:
    """(the path that answered, whether it matched, whether it answered): the QuerySpec's
    answer, or when it passed the question on, the first of `engines` (in order) that
    answered with rows. `matched` is the QuerySpec answer's verdict and `judged` an
    engine's: the six-digit one (match) by default, `verdict` for the comparison by type."""
    if fallthrough and goes_on(fallthrough[0]):
        answered = [(n, e) for n, e in engines.items() if e.status == "answered" and e.answer_rows]
        if answered:
            return answered[0][0], judged(answered[0][1]), True
        if status != "answered":
            return "", False, False
        # else: a doubted QuerySpec answer stands when no later path answers.
    return "queryspec", matched, status == "answered"


def cascade_by_type(
    case: CaseResult, paths: Sequence[str] = ("ontop", "direct")
) -> tuple[str, bool, bool]:
    """The cascade worked out again from what `case` kept, over those of `paths` it ran,
    each answer judged by `verdict` (by type where it was read so)."""
    ran = {"ontop": case.ontop, "direct": case.direct}
    engines = {p: e for p in paths if (e := ran.get(p)) is not None}
    return cascade(case.status, verdict(case), case.fallthrough, engines, judged=verdict)


def _judge(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    gold_sql: str,
    gold: QueryResult,
) -> Callable[[QueryResult], Verdict]:
    """How an answer is compared with this case's gold by type: in order for a gold that
    ends in ORDER BY and LIMIT, with its ranked rows when its last places can tie (one
    more gold query, run once for every path)."""
    ranked = tie_query(gold_sql)
    ties = None
    if ranked is not None:
        try:
            ties = run_gold(runner, project_id, snapshot, ranked)
        except GoldFailed as error:
            log.warning("tie query of the gold failed: %s", error)
    ordered = ranked is not None
    return lambda answer: compare_results(gold, answer, ordered=ordered, ties=ties)


def _said(verdict: Verdict) -> str:
    """What decided a verdict, in one line for the report."""
    parts = [verdict.reason] if verdict.reason else []
    parts += ["ordered"] if verdict.ordered else []
    parts += [f"inferred {list(verdict.inferred)}"] if verdict.inferred else []
    parts += [f"mixed {list(verdict.mixed)}"] if verdict.mixed else []
    return "; ".join(parts)


def _engine_case(
    engine: Engine,
    case: EvalCase,
    snapshot: KnowledgeSnapshot,
    gold: QueryResult,
    judge: Callable[[QueryResult], Verdict] | None = None,
) -> EngineResult:
    try:
        got = engine(case.question, snapshot)
    except Exception as error:
        return EngineResult(status="failed", message=f"{type(error).__name__}: {error}"[:500])
    answered = got.status == "answered"
    typed = QueryResult(got.columns, got.rows, 0, types=tuple(got.column_types))
    verdict = judge(typed) if judge and answered else None
    return EngineResult(
        status=got.status,
        match=answered and same_result(gold, typed),
        match_v2=(verdict.match if verdict else False) if judge else None,
        verdict_v2=_said(verdict) if verdict else "",
        sparql=got.source,
        sql=got.sql,
        message=got.message[:500],
        answer_rows=len(got.rows),
        answer_sample=got.rows[:SAMPLE_ROWS],
        scanned_bytes=got.scanned_bytes,
    )
