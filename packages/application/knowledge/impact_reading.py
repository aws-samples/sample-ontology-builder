"""The questions people asked, read again on knowledge a change would make, and the
results of those whose SQL differs run and compared. One reading for every way
knowledge becomes active: a change applied from the screen (knoria_api/knowledge_impact),
a candidate version applied (by an editor or an operator), a registry decision applied.

A question held is one an editor confirmed, or one a reference case keeps
(verified_reference): its answer is known to be right. Knowledge that breaks one, or
gives it another result, is held back until a person says it is meant (held_back).
"""

import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, wait

from pydantic import BaseModel

from application.knowledge.evaluation_models import ReferenceCase
from application.questions.question_store import QuestionRepository
from core.analysis.athena import QueryResult
from core.knowledge.edit import Change
from core.knowledge.impact import Asked, Reread, reread
from core.knowledge.model import KnowledgeSnapshot
from core.query.evaluate import same_result
from core.query.row_policy import certified_sql

log = logging.getLogger(__name__)

QUESTIONS = 300  # the newest asked, read again
COMPARED = 6  # differing questions whose results are run and compared
BUDGET_S = 20.0  # within the API's time
SHOWN_ROWS = 5
NOT_IN_TIME = "시간 안에 세지 못했습니다."

# Runs a SQL on a table of the project, as the knowledge it was compiled on reads it.
SqlRunner = Callable[[str, str], QueryResult]


class Compared(BaseModel):
    columns: list[str] = []
    before: list[list[str | None]] = []
    after: list[list[str | None]] = []
    same: bool | None = None
    error: str = ""


class RereadResult(Reread):
    compared: Compared | None = None


def asked_questions(
    questions: QuestionRepository, project_id: str, referenced: frozenset[str] = frozenset()
) -> list[Asked]:
    """The newest question of each wording that was answered with a QuerySpec; marked
    `referenced` where a reference case was saved from one of its askings."""
    found: dict[str, Asked] = {}
    for q in questions.list(project_id, QUESTIONS):
        spec = q.answer.spec if q.answer else None
        if spec is None or q.answer is None or q.answer.status != "answered":
            continue
        key = " ".join(q.question.split())
        if key in found:
            found[key].confirmed = found[key].confirmed or bool(q.verified_id)
            found[key].referenced = found[key].referenced or q.id in referenced
            continue
        # Remembering an assumption teaches a word; only verifying confirms the answer.
        found[key] = Asked(
            q.id, q.question, spec, confirmed=bool(q.verified_id), referenced=q.id in referenced
        )
    return list(found.values())


def referenced_questions(cases: Iterable[ReferenceCase]) -> frozenset[str]:
    """The questions kept reference cases were saved from (their origin_question)."""
    return frozenset(c.origin_question for c in cases if c.origin_question and not c.archived)


def held(reading: Reread) -> bool:
    return reading.confirmed or reading.referenced


def to_compare(
    differing: list[RereadResult], most: int = COMPARED, *, first: str = ""
) -> list[RereadResult]:
    """The questions whose SQL differs whose results are run: the question `first` (the
    one a fix is made from), then confirmed ones, then those a reference case was saved
    from, then the newest (their reading order)."""
    changes = [r for r in differing if r.how == "changes"]
    return sorted(
        changes, key=lambda r: (r.question_id != first, not r.confirmed, not r.referenced)
    )[:most]


def result_groups(differing: list[RereadResult]) -> dict[str, int]:
    """The differing questions by what their results say: the same, different, not
    counted (not run, or not in time: kept apart, never dropped from the total), or no
    longer answered."""
    groups = {"same": 0, "differs": 0, "unchecked": 0, "breaks": 0}
    for r in differing:
        if r.how == "breaks":
            groups["breaks"] += 1
        elif r.how != "changes":
            continue
        elif r.compared is None or r.compared.same is None:
            groups["unchecked"] += 1
        else:
            groups["same" if r.compared.same else "differs"] += 1
    return groups


def _compare(
    run_before: SqlRunner,
    run_after: SqlRunner,
    reading: Reread,
    before_snapshot: KnowledgeSnapshot,
    after_snapshot: KnowledgeSnapshot,
) -> Compared:
    try:
        before_table = reading.before_table or reading.table
        after_table = reading.after_table or reading.table
        before = run_before(
            before_table, certified_sql(before_snapshot, reading.before_sql, before_table)
        )
        after = run_after(
            after_table, certified_sql(after_snapshot, reading.after_sql, after_table)
        )
    except Exception as error:
        log.exception("_compare failed")
        return Compared(error=f"{type(error).__name__}: {error}"[:300])
    return Compared(
        columns=after.columns,
        before=[list(r) for r in before.rows[:SHOWN_ROWS]],
        after=[list(r) for r in after.rows[:SHOWN_ROWS]],
        same=same_result(before, QueryResult(after.columns, after.rows, 0)),
    )


def compare_results(
    to_run: list[RereadResult],
    run_before: SqlRunner,
    run_after: SqlRunner,
    before: KnowledgeSnapshot,
    after: KnowledgeSnapshot,
    budget_s: float = BUDGET_S,
) -> None:
    """Each of `to_run` given its results compared, in parallel within `budget_s`; one not
    counted in time says so."""
    if not to_run:
        return
    pool = ThreadPoolExecutor(max_workers=COMPARED)
    futures = {pool.submit(_compare, run_before, run_after, r, before, after): r for r in to_run}
    done, _ = wait(futures, timeout=budget_s)
    for future, r in futures.items():
        r.compared = future.result() if future in done else Compared(error=NOT_IN_TIME)
    pool.shutdown(wait=False, cancel_futures=True)


def held_regressions(differing: list[RereadResult]) -> list[RereadResult]:
    """The held questions the knowledge breaks, or whose result is not known to stay the
    same (different, not run, not counted)."""
    return [
        r
        for r in differing
        if held(r)
        and (
            r.how == "breaks"
            or (r.how == "changes" and (r.compared is None or r.compared.same is not True))
        )
    ]


def held_back(
    before: KnowledgeSnapshot,
    after: KnowledgeSnapshot,
    asked: list[Asked],
    runner: Callable[[KnowledgeSnapshot], SqlRunner],
) -> list[RereadResult]:
    """The held questions `after` would break or answer differently, read as the impact
    review reads them: every held question compiled again, and the results of those
    whose SQL differs compared (held ones are the first compared). Empty: applying it
    keeps every known answer."""
    kept = [q for q in asked if q.confirmed or q.referenced]
    differing = [RereadResult(**r.model_dump()) for r in reread(before, after, kept)]
    differing = [r for r in differing if r.how in {"breaks", "changes"}]
    to_run = to_compare(differing)
    if to_run:
        compare_results(to_run, runner(before), runner(after), before, after)
    return held_regressions(differing)


def held_message(found: list[RereadResult]) -> str:
    """What a refusal says of `found` (held_back): how many, and the first few by name."""
    named = ", ".join(f"'{r.question}'" for r in found[:3])
    more = f" 외 {len(found) - 3}개" if len(found) > 3 else ""
    return (
        f"확인된 질문 {len(found)}개({named}{more})의 답이 바뀌거나 답하지 못하게 됩니다. "
        "영향을 검토하고 의도한 변경이면 동의한 뒤 적용하세요."
    )


def impact_token(
    project_id: str,
    version: int,
    changes: Iterable[Change],
    applies: Iterable[str] = (),
    *,
    source_revision: int = 0,
    candidate: int | None = None,
) -> str:
    """The token of the impact of `changes` (with the waiting sets `applies`), or of the
    candidate version `candidate`, on `version` of `project_id`: the same inputs give the
    same token, any other change or version another. A staleness check ("you saw the
    impact of exactly this draft on exactly this version"), not an authorization: a
    client can compute it without asking for the impact. It stops a blind apply from the
    screen, nothing more."""
    canonical = json.dumps(
        {
            "project_id": project_id,
            "version": version,
            "changes": [c.model_dump(mode="json") for c in changes],
            "applies": sorted(set(applies)),
            **({"source_revision": source_revision} if source_revision else {}),
            **({"candidate": candidate} if candidate is not None else {}),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
