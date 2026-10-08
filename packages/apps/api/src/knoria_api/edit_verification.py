"""A person's edit meets the engine before it is applied: each metric it adds or
redefines is verified as an analysis's are (verify.verify_edited: a value its conditions
name that the column is not seen to hold counted again, its SQL planned), in the
person's scope, within a budget a request can hold. Every apply goes through it
(knowledge_changes.apply_sets: the editor's, the review's, the steward's).

Refused, nothing is applied and the change sets stay waiting: a metric that does not
compute is said with its problems (422 knowledge.edit_invalid); a verification the
engine turned away for now, or did not end in time, is to be tried again (503
knowledge.verify_retry), never taken for a wrong definition. Each verification is logged
with how long it took and how it ended (edit.verified): applies refused for time are
what an asynchronous apply would be for.
"""

import json
import logging
import time
from collections.abc import Callable

from knoria_api.errors import coded
from knoria_api.question_runner import QuestionRunner
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from knoria_core.knowledge.verify import edited_metrics, verify_edited
from knoria_core.query.firewall import DataScope, Refused

log = logging.getLogger(__name__)

# What verifying may take of a request (API Gateway ends one at about 29 s): the publish
# and its checks after it fit in what is left. The engine's queries, measured over a
# week: p50 1.3 s, p95 4.2 s, p99 10.3 s, at most 30.6 s; six run at once.
BUDGET_S = 20.0
AT_ONCE = 6
# The metrics one apply verifies: more are applied in parts.
MOST = 12

Verify = Callable[[KnowledgeSnapshot, KnowledgeSnapshot], KnowledgeSnapshot]


def verifying(
    runner: QuestionRunner, project_id: str, scope: DataScope, budget_s: float | None = None
) -> Verify:
    """`verify(before, after)`: `after` with the metrics the edit added or redefined
    verified, or the coded refusal."""

    def verify(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> KnowledgeSnapshot:
        edited = edited_metrics(before, after)
        if not edited:
            return after
        if len(edited) > MOST:
            raise coded(
                422,
                "knowledge.verify_too_many",
                f"한 번에 확인할 수 있는 지표는 {MOST}개입니다({len(edited)}개). "
                "나눠서 적용해 주세요.",
                metrics=len(edited),
                most=MOST,
            )
        run = runner.sql_runner(project_id, after, scope)

        def query_for(metric: MetricKnowledge) -> Callable[[str], QueryResult]:
            def query(sql: str) -> QueryResult:
                try:
                    return run(metric.table, sql, plan=True)
                except Refused as error:
                    # What the person may not read is not theirs to define a metric over.
                    raise QueryFailed(f"[firewall] {error}", transient=False) from error

            return query

        started = time.monotonic()
        verdict = verify_edited(
            before, after, query_for, budget_s=budget_s or BUDGET_S, workers=AT_ONCE
        )
        outcome = (
            "invalid"
            if verdict.invalid
            else "unfinished"
            if verdict.unfinished
            else "unverified"
            if verdict.unverified
            else "verified"
        )
        log.info(
            "edit.verified %s",
            json.dumps(
                {
                    "project": project_id,
                    "metrics": len(edited),
                    "ms": round((time.monotonic() - started) * 1000),
                    "outcome": outcome,
                }
            ),
        )
        if verdict.invalid:
            said = "; ".join(f"{i}: {', '.join(p)}" for i, p in sorted(verdict.invalid.items()))
            raise coded(
                422,
                "knowledge.edit_invalid",
                f"원천에서 확인되지 않는 지표가 있어 적용하지 않았습니다. {said}",
                metrics=verdict.invalid,
            )
        if verdict.unverified or verdict.unfinished:
            raise coded(
                503,
                "knowledge.verify_retry",
                "원천이 지금 확인에 답하지 못해 적용하지 않았습니다. 잠시 뒤 다시 적용해 주세요.",
                unverified=verdict.unverified,
                unfinished=verdict.unfinished,
            )
        return verdict.snapshot

    return verify


def proposals_verified(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """For an apply with no source to ask (an operator's accept-proposal): only what an
    analysis verified as it proposed it (a metric's proposal, valid) is applied; anything
    else the edit adds or redefines is refused, never applied unverified."""
    proposed = {m.id: m.proposed for m in before.metrics if m.proposed is not None}
    for metric in edited_metrics(before, after):
        verified = proposed.get(metric.id)
        if verified is None or verified.status != "valid":
            raise coded(
                422,
                "knowledge.edit_unverified",
                f"{metric.id}: 분석이 확인한 제안이 아니라, 원천에서 확인하지 않고는 "
                "적용하지 않습니다.",
            )
    return after
