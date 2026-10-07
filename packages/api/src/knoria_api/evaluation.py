"""Execution accuracy over a set of questions with gold SQL.

Each question goes through the same path as a user's (active knowledge, model,
compiler, Athena); its gold query runs where the gold query's tables live.
"""

import hashlib
import json
import logging
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, computed_field

from knoria_api.local_time import today_here
from knoria_api.pins import Pins, tables_read
from knoria_api.question_runner import QuestionRunner
from knoria_api.scoped_sql import Billed
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.answer import Refusal, failure_of, goes_on
from knoria_core.query.evaluate import (
    NotReadOnly,
    Verdict,
    compare_results,
    fixed_days,
    read_only_tables,
    result_digest,
    same_result,
    tie_query,
)
from knoria_core.query.path import Fallthrough, PathAnswer, PathRun, StatedPeriod
from knoria_core.query.sparql import construct_refusal
from knoria_core.query.spec import QuerySpec, spec_hash

SAMPLE_ROWS = 5


class StoredResult(BaseModel):
    """A gold's result as it was run once: compared with in place of running the gold
    again, while the gold's SQL and day are the ones it was run for (gold_key)."""

    columns: list[str]
    types: list[str] = []
    rows: list[list[str | None]]


def gold_key(sql: str, as_of: date | None) -> str:
    """What a stored gold result was run for: its SQL and the day it was asked on."""
    day = as_of.isoformat() if as_of else ""
    return hashlib.sha256(f"{sql.strip()}\n{day}".encode()).hexdigest()


class EvalPart(BaseModel):
    """One computation of a compound question: its gold, and the gold's keys."""

    gold_sql: str
    key_alternatives: list[list[str]] = []
    gold_result: StoredResult | None = None
    gold_result_for: str = ""
    # What the reviewer said of it (a part bound to another part's answer).
    note: str = ""


class EvalAlternative(BaseModel):
    """Another answer the gold's reviewer allows (another window, another reading of a
    word): matching it is a match, and the report says which one."""

    gold_sql: str
    gold_result: StoredResult | None = None
    gold_result_for: str = ""
    note: str = ""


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
    # Gold columns that key one entity, by name: its code first, then its names. An
    # answer holds one of each (a name only where it is one to one with the code).
    key_alternatives: list[list[str]] = []
    # A compound question (independent computations): a gold for each. Its answer is
    # its split, each part answered as the question it is; it matches when it is split
    # in as many parts as there are golds and each gold is one part's answer.
    parts: list[EvalPart] = []
    # The gold's result as run once, and what it was run for (gold_key of the gold's SQL
    # and as_of): read in place of running the gold while they are the same.
    gold_result: StoredResult | None = None
    gold_result_for: str = ""
    # Tables the question may rightly be asked back between (one per game, the question
    # naming none): an answer asking between these, or those of them its words narrow
    # to, is right, counted apart from the answers that are.
    clarify_acceptable: list[str] = []
    # The table a person would pick when it is asked back (the gold's own): the answer
    # after that pick is scored too, as the person would get it (answered_after_pick).
    clarify_answer: str = ""
    alternatives: list[EvalAlternative] = []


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
    # Every query this path ran, even one that failed; None: not metered.
    billed_bytes: int | None = None
    # What decided match_v2, as the QuerySpec's verdict_v2 says it.
    verdict_v2: str = ""


# A path after the QuerySpec, scored on its own: (question, snapshot) -> its answer.
Engine = PathRun


class BilledPathAnswer(PathAnswer):
    """An evaluation path's answer with every query it ran billed, even if it failed."""

    billed_bytes: int


def metered_engine(build: Callable[[Billed], Engine]) -> Engine:
    """A separate meter per invocation, never shared by the cases evaluated in parallel."""

    def run(
        text: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
    ) -> PathAnswer:
        billed = Billed()
        try:
            found = build(billed)(text, snapshot, periods)
        except Exception as error:
            found = PathAnswer(status="failed", message=f"{type(error).__name__}: {error}"[:500])
        return BilledPathAnswer(**found.model_dump(), billed_bytes=billed.bytes)

    return run


def billing_summary(cases: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The answer paths' billed bytes: every independent evaluation run, not a simulated
    cascade's cost. QuerySpec includes its split parts and its answer after a pick. Gold
    and pin measurements are separate from answers and are not included. A missing meter
    is unknown, never zero; only complete case totals can rank among the costliest."""
    paths: dict[str, list[int | None]] = {p: [] for p in ("queryspec", "ontop", "direct")}
    complete = []
    incomplete = 0
    for case in cases:
        amounts = [case.get("billed_bytes")]
        paths["queryspec"].append(amounts[0])
        for path in ("ontop", "direct"):
            found = case.get(path)
            if found is not None:
                amount = found.get("billed_bytes")
                paths[path].append(amount)
                amounts.append(amount)
        if any(n is None for n in amounts):
            incomplete += 1
        else:
            complete.append({"id": case["id"], "billed_bytes": sum(amounts)})

    def total(amounts: Sequence[int | None]) -> dict[str, int | None]:
        known = sum(n for n in amounts if n is not None)
        unknown = sum(n is None for n in amounts)
        return {
            "billed_bytes": None if unknown else known,
            "known_bytes": known,
            "unknown_runs": unknown,
        }

    return {
        "total": total([n for amounts in paths.values() for n in amounts]),
        "by_path": {path: total(amounts) for path, amounts in paths.items()},
        "costliest": sorted(complete, key=lambda c: (-c["billed_bytes"], c["id"]))[:3],
        "incomplete_cases": incomplete,
    }


class PartResult(BaseModel):
    """One part a question was split in, as it was answered: what a part that missed
    is read from."""

    question: str
    status: str
    sql: str = ""
    message: str = ""
    answer_rows: int = 0
    answer_digest: str = ""
    answer_sample: list[list[str | None]] = []
    # The gold part (its index in the case's parts) this answer was, by the comparison
    # by type; None: none.
    matched_part: int | None = None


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
    # Why the first reading was sent back, when the answer is a second one, as its kind
    # (unreadable, compile, run, picked_none, empty, doubted): what each costs a release.
    # Its words are in the server log (answer.retried), never in an answer.
    retried: str = ""
    gold_rows: int = 0
    # A compound case: the parts its question was split in, and how many golds were one
    # part's answer (each part once).
    parts_asked: list[str] = []
    parts_matched: int | None = None
    # Each part as it was answered, in the order asked.
    parts: list[PartResult] = []
    # Split, its gold one question: wrong, and counted apart (the split path's false
    # splits on real questions), not as a miss.
    false_split: bool = False
    answer_rows: int = 0
    gold_sample: list[list[str | None]] = []
    answer_sample: list[list[str | None]] = []
    # What Athena scanned for the answer's query and for the gold's, each on its own: a
    # release's cost compared case by case with the one before.
    answer_scanned_bytes: int = 0
    # Every query the QuerySpec evaluation ran, including parts and a pick's answer.
    # Later paths are evaluated independently and keep their own meters below.
    # None: an old report, or an answer lost before its meter was returned.
    billed_bytes: int | None = None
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
    # A compiler's or the reviewer's refusal when it is the answer: its code and values
    # (Answer.refusal).
    refusal: Refusal | None = None
    # Whether the gold was run (no stored result for its SQL and day), not read.
    gold_rerun: bool = False
    # An answer asking back: the tables its options name. None: not asked back, or kept
    # before options were.
    clarify_tables: list[str] | None = None
    # Asked back between tables the case allows (clarify_acceptable): right, never an
    # answer; counted apart.
    clarify_correct: bool = False
    # Asked back offering the case's clarify_answer, then asked with it picked (as the
    # person does: conversation_state.chosen_of): that answer's status and whether it matched.
    after_pick_status: str = ""
    after_pick_match: bool = False
    # The reviewer's other answer the answer matched, by its note ("" the gold itself).
    matched_alternative: str = ""

    # `status` is the QuerySpec path's (a doubted answer refused there, then answered by a
    # later path, is not_answerable); these are how the cascade the person sees ended.
    @computed_field  # type: ignore[prop-decorator]
    @property
    def final_status(self) -> str:
        return "answered" if self.cascade_answered else self.status

    @computed_field  # type: ignore[prop-decorator]
    @property
    def final_engine(self) -> str:
        """The path whose answer the person sees; "" when none answered."""
        return self.cascade_engine if self.cascade_answered else ""


class EvaluationReport(BaseModel):
    project_id: str
    knowledge_version: int
    started_at: datetime
    # The day the run's cases were asked on (each case's own as_of before it); None: a
    # report kept before the day was said.
    today: date | None = None
    cases: list[CaseResult]
    # The paths it ran ("queryspec", then "ontop", "direct" as given): what its cascade is
    # the cascade of. Empty: kept before this was.
    paths: list[str] = []
    # Whether its compound questions were split in parts: the deployed setting, or the
    # operator's for this run (knoria_ops evaluate --split). None: kept before this was.
    split_questions: bool | None = None
    # The build it ran on (Settings.commit, KNORIA_COMMIT): a run another build makes may
    # answer otherwise, so two compare only as runs of one (compare_reports). "": kept
    # before this was, or a build deployed without one.
    commit: str = ""
    # The model its questions were asked with (QuestionRunner.model_id); "": kept before
    # this was said.
    model_id: str = ""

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
    def split(self) -> int:
        """The cases whose question was split in parts: no fall-through, no refusal."""
        return sum(c.status == "split" for c in self.cases)

    @property
    def false_splits(self) -> int:
        """The cases split whose gold is one question."""
        return sum(c.false_split for c in self.cases)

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
    def clarify_matched(self) -> int:
        """Cases asked back between tables the case allows: right, and not answers."""
        return sum(c.clarify_correct for c in self.cases)

    @property
    def answered_after_pick(self) -> int:
        """Cases asked back and, the gold's table picked, answered right: what the person
        gets after the ask-back (beside clarify_matched, the ask-backs offered right)."""
        return sum(c.after_pick_match for c in self.cases)

    @property
    def clarify_unverified(self) -> int:
        """Cases asked back where they may be, in a report kept before the options were:
        likely right, its options not there to check."""
        return sum(
            c.status == "needs_clarification" and c.clarify_tables is None and c.clarify_correct
            for c in self.cases
        )

    @property
    def gold_reruns(self) -> int:
        """Golds run rather than read from their stored result: each one said."""
        return sum(c.gold_rerun for c in self.cases)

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

    @computed_field  # type: ignore[prop-decorator]
    @property
    def billing(self) -> dict[str, Any]:
        """The costs kept with the report, recomputed from its cases when it is read."""
        return billing_summary([c.model_dump() for c in self.cases])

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
    today: date | None = None,
    later_at: Callable[[date], dict[str, Engine]] | None = None,
    commit: str = "",
) -> EvaluationReport:
    """Each path scored on its own, and the cascade from them: the QuerySpec's answer,
    or when it passed the question on, the first later path that answered.

    `today`: the day every case is asked on unless it names its own (as_of); None: the
    run's first day, where the users are. One day for the whole run, and said in the
    report, so two runs compare only when they were asked on the same day.

    `later_at(day)`: the later paths (by name) as they are asked on `day`; each case's are
    of its own day (`as_of`, else the run's), as its QuerySpec is (2026-10-05: a case of
    07-29 told the later paths the run's day as today). Without it, `ontop` and `direct`
    are asked as they are, whatever the case's day."""
    snapshot = runner.snapshot(project_id)
    started = datetime.now(UTC)
    day = today or today_here()
    fixed = {name: e for name, e in (("ontop", ontop), ("direct", direct)) if e is not None}
    built: dict[date, dict[str, Engine]] = {}
    lock = threading.Lock()

    def at(asked: date) -> list[tuple[str, Engine]]:
        if later_at is None:
            return list(fixed.items())
        with lock:
            if asked not in built:
                built[asked] = later_at(asked)
            return list(built[asked].items())

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(
                lambda c: _case(runner, project_id, snapshot, c, at(c.as_of or day), day), cases
            )
        )
    return EvaluationReport(
        project_id=project_id,
        knowledge_version=snapshot.version,
        started_at=started,
        cases=results,
        paths=["queryspec", *(name for name, _ in at(day))],
        split_questions=runner.split_questions,
        today=day,
        commit=commit,
        model_id=runner.model_id,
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


def gold_of(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    sql: str,
    stored: StoredResult | None,
    stored_for: str,
    as_of: date | None,
) -> tuple[QueryResult, bool]:
    """A gold's result: its stored one while it was run for this SQL and day, else the
    gold run again (and whether it was)."""
    if stored is not None and stored_for and stored_for == gold_key(sql, as_of):
        return QueryResult(stored.columns, stored.rows, 0, types=tuple(stored.types)), False
    return run_gold(runner, project_id, snapshot, sql), True


def clarified(case: EvalCase, tables: list[str] | None) -> bool:
    """Asked back between tables the case allows: all of them, or those its words
    narrowed to, and none other."""
    return (
        bool(case.clarify_acceptable)
        and bool(tables)
        and set(tables or []) <= set(case.clarify_acceptable)
    )


def clarify_rescored(report: EvaluationReport, cases: Sequence[EvalCase]) -> EvaluationReport:
    """A stored report with its asked-back cases scored by `cases` (their
    clarify_acceptable), nothing else touched: an ask-back whose options it kept is
    right as `clarified` says; one from a report kept before options were is taken as
    right where the case allows asking back, and counted apart (clarify_unverified)."""
    allowed = {c.id: c for c in cases}
    scored = []
    for result in report.cases:
        case = allowed.get(result.id)
        if case is None or result.status != "needs_clarification":
            scored.append(result)
            continue
        right = (
            clarified(case, result.clarify_tables)
            if result.clarify_tables is not None
            else bool(case.clarify_acceptable)
        )
        scored.append(result.model_copy(update={"clarify_correct": right}))
    return report.model_copy(update={"cases": scored})


def _case(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    case: EvalCase,
    later: list[tuple[str, Engine]],
    today: date | None = None,
) -> CaseResult:
    result = CaseResult(
        id=case.id,
        question=case.question,
        tags=case.tags,
        gold_by=case.gold_by,
        status="failed",
        match=False,
        billed_bytes=0,  # no answer run yet (no gold or a failed gold)
    )
    if case.parts:
        return _compound(runner, project_id, snapshot, case, result, today)
    if not case.gold_sql.strip():
        return result.model_copy(update={"status": "no_gold"})
    result.gold_sql = case.gold_sql
    try:
        gold, rerun = gold_of(
            runner,
            project_id,
            snapshot,
            case.gold_sql,
            case.gold_result,
            case.gold_result_for,
            case.as_of,
        )
        others = [
            (
                alt.note or f"alternative {i + 1}",
                alt.gold_sql,
                *gold_of(
                    runner,
                    project_id,
                    snapshot,
                    alt.gold_sql,
                    alt.gold_result,
                    alt.gold_result_for,
                    case.as_of,
                ),
            )
            for i, alt in enumerate(case.alternatives)
        ]
    except GoldFailed as error:
        return result.model_copy(update={"status": "gold_failed", "message": str(error)[:500]})
    rerun = rerun or any(r for *_, r in others)
    result.billed_bytes = None  # a lost answer has no returned meter
    try:
        # Measured once, then read: what the report keeps is what the answer read.
        pins = runner.pin(project_id, snapshot, case.as_of or today)
        answer = runner.ask(project_id, case.question, snapshot, pins=pins)
    except Exception as error:  # a throttled model call fails this case, not the run
        # Where it failed, kept to read again (its type and frames, never its message).
        log.warning("evaluation.case_failed %s", json.dumps({"case": case.id, **failure_of(error)}))
        return result.model_copy(update={"message": f"{type(error).__name__}: {error}"[:500]})
    result.pins = pins.only(tables_read(answer.sql))
    rows = answer.rows if answer.status == "answered" else []
    # The answer with the engine's types for its columns: compared by them, not guessed.
    got = QueryResult(answer.columns, rows, 0, types=tuple(answer.column_types))
    matched = answer.status == "answered" and same_result(gold, got)
    judge = _judge(runner, project_id, snapshot, case.gold_sql, gold, case.key_alternatives)
    verdict = judge(got) if answer.status == "answered" else None
    allowed = [
        (note, alt, _judge(runner, project_id, snapshot, sql, alt, case.key_alternatives))
        for note, sql, alt, _ in others
    ]
    which = ""
    if answer.status == "answered" and not (matched or (verdict and verdict.match)):
        for note, alt, alt_judge in allowed:
            if same_result(alt, got) or alt_judge(got).match:
                which, matched, verdict = note, same_result(alt, got), alt_judge(got)
                break
    asked = (
        sorted({r.table for o in answer.clarification.options for r in o.refers if r.table})
        if answer.status == "needs_clarification" and answer.clarification
        else None
    )
    picked = _after_pick(runner, project_id, snapshot, case, asked, pins, gold, judge)
    engines = {
        name: _engine_case(
            engine, case, snapshot, gold, judge, answer.spec, allowed, answer._periods
        )
        for name, engine in later
    }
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
            "refusal": answer.refusal,
            # Why the first reading was sent back: its kind (answer.retried_<kind>).
            "retried": next(
                (
                    n.code.removeprefix("answer.retried_")
                    for n in answer.notes
                    if n.code.startswith("answer.retried_")
                ),
                "",
            ),
            "gold_rows": len(gold.rows),
            "answer_rows": len(rows),
            "gold_sample": gold.rows[:SAMPLE_ROWS],
            "answer_sample": rows[:SAMPLE_ROWS],
            "answer_scanned_bytes": answer.scanned_bytes,
            "billed_bytes": answer.billed_bytes + picked[2] if picked[2] is not None else None,
            "gold_scanned_bytes": gold.scanned_bytes,
            "elapsed_ms": answer.elapsed_ms,
            "gold_rerun": rerun,
            "clarify_tables": asked,
            "clarify_correct": clarified(case, asked),
            "after_pick_status": picked[0],
            "after_pick_match": picked[1],
            "matched_alternative": which,
            "parts_asked": answer.parts if answer.status == "split" else [],
            "false_split": answer.status == "split",
        }
    )


def _after_pick(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    case: EvalCase,
    asked: list[str] | None,
    pins: Pins,
    gold: QueryResult,
    judge: Callable[[QueryResult], Verdict],
) -> tuple[str, bool, int | None]:
    """Asked back offering the case's clarify_answer: the question asked again with it
    picked, as the conversation passes a pick on (chosen), and whether that answer is the
    gold's, and its billed bytes. ("", False, 0) where it was not asked back so.
    A lost answer has an unknown meter, not zero."""
    if not case.clarify_answer or not asked or case.clarify_answer not in asked:
        return "", False, 0
    try:
        after = runner.ask(
            project_id, case.question, snapshot, pins=pins, chosen=[case.clarify_answer]
        )
    except Exception as error:  # a throttled model call fails this pick, not the case
        log.warning("eval.after_pick_failed %s", type(error).__name__)
        return "failed", False, None
    if after.status != "answered":
        return after.status, False, after.billed_bytes
    got = QueryResult(after.columns, after.rows, 0, types=tuple(after.column_types))
    found = judge(got)
    return "answered", same_result(gold, got) or found.match, after.billed_bytes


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


def _compound(
    runner: QuestionRunner,
    project_id: str,
    snapshot: KnowledgeSnapshot,
    case: EvalCase,
    result: CaseResult,
    today: date | None = None,
) -> CaseResult:
    """A compound case: its question asked; split, each part asked as the question it is
    (the same pins, not split again) and each gold read against the parts' answers, each
    part used once. Not split: not matched, as whatever it was answered as."""
    try:
        read = [
            gold_of(
                runner,
                project_id,
                snapshot,
                p.gold_sql,
                p.gold_result,
                p.gold_result_for,
                case.as_of,
            )
            for p in case.parts
        ]
        golds = [g for g, _ in read]
        result.gold_rerun = any(rerun for _, rerun in read)
    except GoldFailed as error:
        return result.model_copy(update={"status": "gold_failed", "message": str(error)[:500]})
    result.billed_bytes = None
    try:
        pins = runner.pin(project_id, snapshot, case.as_of or today)
        answer = runner.ask(
            project_id, case.question, snapshot, pins=pins, split=runner.split_questions
        )
        if answer.status != "split":
            return result.model_copy(
                update={
                    "status": answer.status,
                    "message": answer.message,
                    "billed_bytes": answer.billed_bytes,
                    "answer_scanned_bytes": answer.scanned_bytes,
                }
            )
        asked = [
            runner.ask(project_id, text, snapshot, pins=pins, split=False, part=True)
            for text in answer.parts
        ]
    except Exception as error:  # a throttled model call fails this case, not the run
        return result.model_copy(update={"message": f"{type(error).__name__}: {error}"[:500]})
    got = {
        i: QueryResult(a.columns, a.rows, 0, types=tuple(a.column_types))
        for i, a in enumerate(asked)
        if a.status == "answered"
    }
    left, matched_v1, which = list(got), 0, {}
    for n, (part, gold) in enumerate(zip(case.parts, golds, strict=True)):
        judge = _judge(runner, project_id, snapshot, part.gold_sql, gold, part.key_alternatives)
        at = next((i for i in left if judge(got[i]).match), None)
        if at is not None:
            left.remove(at)
            which[at] = n
        matched_v1 += any(same_result(gold, g) for g in got.values())
    matched_v2 = len(which)
    parts = [
        PartResult(
            question=text,
            status=a.status,
            sql=a.sql,
            message=a.message,
            answer_rows=len(a.rows) if a.status == "answered" else 0,
            answer_digest=result_digest(a.rows) if a.status == "answered" else "",
            answer_sample=a.rows[:SAMPLE_ROWS] if a.status == "answered" else [],
            matched_part=which.get(i),
        )
        for i, (text, a) in enumerate(zip(answer.parts, asked, strict=True))
    ]
    whole = len(answer.parts) == len(case.parts)
    return result.model_copy(
        update={
            "status": "split",
            "gold_sql": " ;\n".join(p.gold_sql for p in case.parts),
            "match": whole and matched_v1 == len(case.parts),
            "match_v2": whole and matched_v2 == len(case.parts),
            "parts_asked": answer.parts,
            "parts_matched": matched_v2,
            "billed_bytes": answer.billed_bytes + sum(a.billed_bytes for a in asked),
            "answer_scanned_bytes": answer.scanned_bytes + sum(a.scanned_bytes for a in asked),
            "gold_scanned_bytes": sum(g.scanned_bytes for g in golds),
            "parts": parts,
            "message": answer.message,
        }
    )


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
    keys: list[list[str]] | None = None,
) -> Callable[[QueryResult], Verdict]:
    """How an answer is compared with this case's gold by type: in order for a gold that
    ends in ORDER BY and LIMIT, with its ranked rows when its last places can tie (one
    more gold query, run once for every path), and a gold column of the one day its own
    conditions fix left to the answer (fixed_days)."""
    ranked = tie_query(gold_sql)
    ties = None
    if ranked is not None:
        try:
            ties = run_gold(runner, project_id, snapshot, ranked)
        except GoldFailed as error:
            log.warning("tie query of the gold failed: %s", error)
    ordered = ranked is not None
    at = {name: i for i, name in enumerate(gold.columns)}
    alternatives = [[at[n] for n in group if n in at] for group in keys or []]
    alternatives = [group for group in alternatives if len(group) > 1]
    days = fixed_days(gold_sql)
    return lambda answer: compare_results(
        gold, answer, ordered=ordered, ties=ties, alternatives=alternatives or None, days=days
    )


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
    asked: QuerySpec | None = None,
    allowed: Sequence[tuple[str, QueryResult, Callable[[QueryResult], Verdict]]] = (),
    periods: tuple[StatedPeriod, ...] = (),
) -> EngineResult:
    """`asked`: the question as the QuerySpec read it. A later path's SPARQL that cannot
    compute a figure it asks is passed on, as in the cascade (construct_refusal).
    `periods`: the relative periods the QuerySpec found the days of, as the cascade says
    them to the path."""
    try:
        got = engine(case.question, snapshot, periods)
    except Exception as error:
        return EngineResult(status="failed", message=f"{type(error).__name__}: {error}"[:500])
    billed = got.billed_bytes if isinstance(got, BilledPathAnswer) else None
    missed = construct_refusal(asked, got.source) if got.source else ""
    if got.status == "answered" and missed:
        return EngineResult(
            status="not_answerable",
            message=missed[:500],
            sparql=got.source,
            sql=got.sql,
            scanned_bytes=got.scanned_bytes,
            billed_bytes=billed,
        )
    answered = got.status == "answered"
    typed = QueryResult(got.columns, got.rows, 0, types=tuple(got.column_types))
    verdict = judge(typed) if judge and answered else None
    same = answered and same_result(gold, typed)
    if answered and not (same or (verdict and verdict.match)):
        for _, alt, alt_judge in allowed:  # the reviewer's other answers, as for the QuerySpec
            if same_result(alt, typed) or alt_judge(typed).match:
                same, verdict = same_result(alt, typed), alt_judge(typed)
                break
    return EngineResult(
        status=got.status,
        match=same,
        match_v2=(verdict.match if verdict else False) if judge else None,
        verdict_v2=_said(verdict) if verdict else "",
        sparql=got.source,
        sql=got.sql,
        message=got.message[:500],
        answer_rows=len(got.rows),
        answer_sample=got.rows[:SAMPLE_ROWS],
        scanned_bytes=got.scanned_bytes,
        billed_bytes=billed,
    )
