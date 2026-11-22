"""Registration is distinct from approval of a project rule or execution policy."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricComputation


class Said(BaseModel):
    """A decision's question and reason as code says them: a code and its words, which
    the screen says in the reader's language (review decisionText); `question` and
    `reason` are the same in Korean."""

    code: Literal["metric_change", "default_filter_spread"]
    params: dict[str, str | int] = Field(default_factory=dict)


class DecisionNeed(BaseModel):
    question: str
    reason: str
    said: Said | None = Field(default=None, exclude_if=lambda value: value is None)
    alternatives: list[str] = Field(min_length=2)
    affected: list[str] = Field(min_length=1)
    convention: str = ""
    members: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    impact: Literal["measured", "unknown"] = "unknown"


class Registration(BaseModel):
    disposition: Literal["source", "observation", "decision", "quality"]
    reason: str
    need: DecisionNeed | None = None


def classify(
    *,
    grounded: bool,
    executable: bool = False,
    observed: bool = False,
    need: DecisionNeed | None = None,
) -> Registration:
    """Unknown meaning and a new name are not business decisions.

    Execution changes always wait outside the automatic source graph. An executable
    proposal without a concrete question/affected use is analysis information, not
    an implicitly approved policy or an invented zero-impact result.
    """
    if not grounded:
        return Registration(disposition="quality", reason="source.evidence_unavailable")
    if need is not None:
        return Registration(disposition="decision", reason="use.requires_choice", need=need)
    if executable or observed:
        return Registration(disposition="observation", reason="observation.no_execution_change")
    return Registration(disposition="source", reason="source.grounded_claim")


def snapshot_decisions(snapshot: KnowledgeSnapshot) -> list[dict[str, Any]]:
    """Only proposals that change a computation; grouping needs an explicit convention."""
    from core.knowledge.computation import definition_key
    from core.knowledge.edit import computation
    from core.knowledge.proposal_identity import fingerprint
    from core.knowledge.sql import rule_scope
    from core.knowledge.value_semantics import annotated

    snapshot = annotated(snapshot)
    metrics = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    decisions = {}

    def add(key, title, reason, members, kind, priority=2, premise=None):
        entry = decisions.setdefault(
            key,
            {
                "id": key,
                "title": title,
                "reason": reason,
                "members": [],
                "kind": kind,
                "priority": priority,
                "impact": "unknown",
                "version": snapshot.version,
                "_premises": [],
            },
        )
        entry["members"] = sorted(set(entry["members"]) | set(members))
        entry["_premises"].append(fingerprint(premise))

    for metric in snapshot.metrics:
        if metric.proposed is None:
            continue
        proposed = definition_key(
            metric.proposed, table=metric.table, metrics=metrics, tables=tables
        )
        settled = [
            metric,
            *(
                metric.model_copy(
                    update={
                        field: getattr(declined, field) for field in MetricComputation.model_fields
                    }
                )
                for declined in metric.declined
            ),
        ]
        if all(
            proposed != definition_key(value, table=metric.table, metrics=metrics, tables=tables)
            for value in settled
        ):
            add(
                "metric:" + metric.id,
                f"{metric.label or metric.name}: 계산 기준",
                "기존 지표와 제안된 계산 정의가 다릅니다.",
                [metric.table],
                "proposals",
                premise=[
                    computation(metric).model_dump(mode="json"),
                    computation(metric.proposed).model_dump(mode="json"),
                    [(c.name, c.type) for c in snapshot.table(metric.table).columns],
                ],
            )
    for table in snapshot.tables:
        for column in table.columns:
            member = f"{table.id}.{column.name}"
            if column.proposed_exclusion is not None:
                add(
                    "exclusion:" + member,
                    f"{column.label or column.name}: 집계에서 제외할 값",
                    "값의 관측과 행 제외는 다릅니다. 제외하면 계산 대상이 바뀝니다.",
                    [member],
                    "proposals",
                    premise=[
                        column.type,
                        column.source_description,
                        column.excludes_rows_when,
                        column.proposed_exclusion,
                        rule_scope(table, column),
                        column.proposed_exclusion_scope,
                    ],
                )
            if (
                column.excludes_rows_when is not None
                and column.proposed_exclusion_scope is not None
                and column.proposed_exclusion_scope != rule_scope(table, column)
            ):
                add(
                    "exclusion_scope:" + member,
                    f"{column.label or column.name}: 제외할 범위",
                    "현재 행만 제외할지 연결된 개체의 자료도 제외할지에 따라 계산이 달라집니다.",
                    [member],
                    "proposals",
                    premise=[
                        column.type,
                        column.excludes_rows_when,
                        rule_scope(table, column),
                        column.proposed_exclusion_scope,
                    ],
                )
            if column.value_review_required and any(
                r.state == "conflict" and (r.row_policy != "preserve" or r.substitute_identifier)
                for r in column.value_resolutions
            ):
                convention = next(
                    (
                        d
                        for d in column.value_decisions
                        if d.project_id == snapshot.project_id and d.rule_id and member in d.members
                    ),
                    None,
                )
                key = (
                    "value:"
                    + fingerprint(
                        [
                            snapshot.project_id,
                            table.source_id,
                            convention.rule_id if convention else member,
                            convention.members if convention else [member],
                            convention.meaning if convention else "",
                        ]
                    )[:24]
                )
                add(
                    key,
                    "적용 중인 값 처리 규약 확인",
                    "실행 중인 정책의 근거가 원천 설명과 충돌합니다.",
                    [member],
                    "proposals",
                    priority=1,
                    premise=[
                        column.type,
                        column.source_description,
                        [d.model_dump(mode="json") for d in column.value_decisions],
                        column.excludes_rows_when,
                        [i.model_dump(mode="json") for i in table.row_identities],
                    ],
                )
        for identity in table.proposed_row_identities:
            identity_key = f"identity:{table.id}:{identity.column}"
            add(
                identity_key,
                f"{identity.column}: 대체 식별자",
                "다른 컬럼으로 식별하면 고유 개체 수가 달라질 수 있습니다.",
                [f"{table.id}.{identity.column}", f"{table.id}.{identity.instead}"],
                "proposals",
                premise=[
                    identity.model_dump(mode="json"),
                    [i.model_dump(mode="json") for i in table.row_identities],
                ],
            )
            decisions[identity_key]["changes"] = [
                {
                    "kind": "row_identity.add",
                    "table": table.id,
                    "column": identity.column,
                    "marker": identity.marker,
                    "instead": identity.instead,
                }
            ]
    for pair in snapshot.definition_pairs:
        if pair.agree is False and pair.decided is None:
            add(
                "definition_pair:" + "|".join(pair.metrics),
                "같은 지표의 다른 계산",
                "같은 기준에서 비교한 두 계산 결과가 다릅니다.",
                list(pair.metrics),
                "proposals",
                priority=1,
                premise=[
                    (metric.id, computation(metric).model_dump(mode="json"))
                    for metric in snapshot.metrics
                    if metric.id in pair.metrics
                ],
            )
    for entry in decisions.values():
        entry["aliases"] = (
            ["no_value:" + member for member in entry["members"]]
            if entry["id"].startswith("value:")
            else [entry["id"]]
        )
        entry["basis"] = fingerprint(
            [
                snapshot.project_id,
                entry["id"],
                entry["members"],
                sorted(entry.pop("_premises")),
            ]
        )
    return sorted(decisions.values(), key=lambda item: (item["priority"], item["id"]))
