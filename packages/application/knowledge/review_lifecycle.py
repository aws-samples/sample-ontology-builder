"""Retire obsolete pending work after publication without rewriting decision history."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Any
from uuid import uuid4

from application.artifacts import ArtifactStore
from application.knowledge.analysis_review import AnalysisReviews
from application.knowledge.change_store import (
    ChangeBusy,
    ChangeRepository,
    InMemoryChangeRepository,
)
from application.knowledge.expansion_basis import canonical_snapshot
from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry, body
from application.knowledge.expansion_store import ExpansionConflict, InMemoryExpansionRepository
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from application.knowledge.metric_readings import epoch as readings_epoch
from core.knowledge.edit import (
    DefinitionDecide,
    DefinitionUndecide,
    FormSet,
    MetricRemove,
    MetricUpdate,
    ProposalAccept,
    ProposalReject,
)
from core.knowledge.identifier_references import current_change
from core.knowledge.model import KnowledgeSnapshot

SUPERSEDED = "REVIEW_SUPERSESSION#"
JOBS = "REVIEW_RECONCILE#"
POLICY = "analysis-lifecycle-v1"
READ_CASE_LIMIT = 20
READ_BUDGET_S = 3.0


def _finished(row, epoch: int) -> bool:
    """A reconciliation finished under this policy, over the analysis readings as now
    kept: each run that writes readings advances the epoch (metric_readings), and a
    reconciliation of the release before, which read none, is one of epoch 0."""
    return (
        row is not None
        and row.data["state"] == "complete"
        and row.data.get("policy") == POLICY
        and row.data.get("readings_epoch", 0) == epoch
    )


def superseded_case(registry: ExpansionRegistry, case: ReviewCase) -> dict[str, Any] | None:
    """A later explicit reopen/new alternative has a different revision."""
    if case.state != "resolved":
        return None
    row = registry.records.get(case.project_id, SUPERSEDED + case.id)
    if row is None or row.data["case_revision"] != case.revision:
        return None
    return {key: value for key, value in row.data.items() if key != "previous_case"}


@dataclass
class ReviewLifecycle:
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    registry: ExpansionRegistry
    changes: ChangeRepository
    identifiers: Any = None
    _snapshots: dict[tuple[str, int], KnowledgeSnapshot] = field(default_factory=dict, init=False)

    def _snapshot(self, project: str, number: int) -> KnowledgeSnapshot:
        key = project, number
        if key not in self._snapshots:
            version = self.knowledge.get(project, number)
            if version is None:
                raise LookupError(f"Review basis version {number} is unavailable")
            self._snapshots[key] = load_snapshot(self.artifacts, version)
        return self._snapshots[key]

    def ensure_current(self, project: str) -> dict[str, Any]:
        """Retry the current version's unfinished reconciliation on a review read."""
        active = self.knowledge.active(project)
        if active is None:
            return {"state": "complete", "cases": 0, "changes": 0, "version": None}
        row = self.registry.records.get(project, JOBS + f"{active.version:012d}")
        if _finished(row, readings_epoch(self.registry.records, project)):
            return row.data
        after = self._snapshot(project, active.version)
        before = self._snapshot(project, active.base_version) if active.base_version else None
        return self.reconcile(
            before, after, case_limit=READ_CASE_LIMIT, time_budget_s=READ_BUDGET_S
        )

    def ensure_case_current(self, project: str, case_id: str) -> None:
        """A decision checks its own case even while the list's cleanup is incomplete."""
        active = self.knowledge.active(project)
        if active is None:
            return
        try:
            after = canonical_snapshot(self._snapshot(project, active.version), self.identifiers)
            before = (
                canonical_snapshot(self._snapshot(project, active.base_version), self.identifiers)
                if active.base_version
                else None
            )
            case = self.registry.review(project, case_id)
            context = self.registry.records.get(project, "DECISION_CONTEXT#" + case_id)
            self._case(
                case,
                before,
                after,
                context,
                AnalysisReviews(
                    self.registry,
                    self.knowledge,
                    after,
                    self._snapshot(project, active.version),
                ),
            )
        finally:
            self._snapshots.clear()

    def __call__(
        self, before: KnowledgeSnapshot | None, after: KnowledgeSnapshot
    ) -> dict[str, Any]:
        if before is not None and before.version == after.version:
            active = self.knowledge.active(after.project_id)
            before = (
                self._snapshot(after.project_id, active.base_version)
                if active is not None and active.base_version
                else None
            )
        return self.reconcile(before, after)

    def reconcile(
        self,
        before: KnowledgeSnapshot | None,
        after: KnowledgeSnapshot,
        *,
        case_limit: int | None = None,
        time_budget_s: float | None = None,
    ) -> dict[str, Any]:
        project = after.project_id
        if before is not None and before.project_id != project:
            raise ValueError("Review reconciliation belongs to one project")
        active = self.knowledge.active(project)
        if active is None or active.version != after.version:
            raise ExpansionConflict("Review reconciliation requires the current published version")
        job_key = JOBS + f"{after.version:012d}"
        old = self.registry.records.get(project, job_key)
        epoch = readings_epoch(self.registry.records, project)
        if _finished(old, epoch):
            return old.data
        # A reconciliation under older readings starts over: each case is read again.
        resuming = (
            old is not None
            and old.data.get("policy") == POLICY
            and old.data["state"] != "complete"
            and old.data.get("readings_epoch", 0) == epoch
        )
        report = {
            "state": "pending",
            "policy": POLICY,
            "readings_epoch": epoch,
            "attempt": uuid4().hex,
            "version": after.version,
            "previous_version": before.version if before else None,
            "cases": old.data.get("cases", 0) if resuming else 0,
            "case_cursor": old.data.get("case_cursor", "") if resuming else "",
            "cases_complete": old.data.get("cases_complete", False) if resuming else False,
            "changes": 0,
            "change_ids": list(old.data.get("change_ids", [])) if old else [],
        }
        self.registry.records.transact(
            project,
            {job_key: old.revision if old else None},
            {job_key: report},
            knowledge_version=after.version,
        )
        job_guard = {job_key: (old.revision if old else 0) + 1}
        try:
            started = monotonic()
            normalized = canonical_snapshot(after, self.identifiers)
            previous = canonical_snapshot(before, self.identifiers) if before else None
            analyses = AnalysisReviews(self.registry, self.knowledge, normalized, after)
            processed = 0
            while not report["cases_complete"]:
                cases, following = self.registry.cases(
                    project, report["case_cursor"], min(100, case_limit or 100)
                )
                for index, case in enumerate(cases):
                    receipt = (
                        self.registry.records.get(project, SUPERSEDED + case.id)
                        if case.state == "resolved"
                        else None
                    )
                    if (
                        case.state == "resolved"
                        and receipt is not None
                        and receipt.data["case_revision"] == case.revision
                        and receipt.data["knowledge_version"] == after.version
                    ) or self._case(
                        case,
                        previous,
                        normalized,
                        self.registry.records.get(project, "DECISION_CONTEXT#" + case.id),
                        analyses,
                        job_guard,
                    ):
                        report["cases"] += 1
                    report["case_cursor"] = "CASE#" + case.id
                    processed += 1
                    exhausted = (case_limit is not None and processed >= case_limit) or (
                        time_budget_s is not None and monotonic() - started >= time_budget_s
                    )
                    if exhausted and (index < len(cases) - 1 or following is not None):
                        # A case is atomic and may exceed this soft budget. Progress is
                        # saved between cases; a crash before this save re-counts the
                        # same supersession receipt without writing history twice.
                        self._report(project, job_key, report)
                        self._snapshots.clear()
                        return report
                if following is None:
                    report["cases_complete"] = True
            # The publishing operation writes its final ChangeSet journal after CAS.
            # It must not supersede its own still-pending journal in that interval.
            publishing = {
                part.removeprefix("change:")
                for part in active.origin.split(",")
                if part.startswith("change:")
            }
            planned = set(report["change_ids"])
            for change in self.changes.pending(project):
                if change.id in publishing:
                    continue
                basis = (
                    self._snapshot(project, change.base_version) if change.base_version else None
                )
                lost = self._lost_changes(change.changes, basis, after)
                if lost:
                    planned.add(change.id)
            # Save the intended IDs before changing their pending state, so a retry
            # can count and verify a write completed immediately before a crash.
            report["change_ids"] = sorted(planned)
            self._report(project, job_key, report)
            for id in report["change_ids"]:
                change = self.changes.get(project, id)
                if change is None:
                    raise ExpansionConflict("A planned review change is unavailable")
                if change.superseded and change.superseded["knowledge_version"] == after.version:
                    report["changes"] += 1
                elif change.status == "pending":
                    basis = (
                        self._snapshot(project, change.base_version)
                        if change.base_version
                        else None
                    )
                    lost = self._lost_changes(change.changes, basis, after)
                    if lost:
                        self._change(change, lost, after)
                        report["changes"] += 1
            current = self.knowledge.active(project)
            if current is None or current.version != after.version:
                raise ExpansionConflict("Knowledge changed during review reconciliation")
            report["state"] = "complete"
        except Exception as error:
            report["error"] = f"{type(error).__name__}: {error}"[:1000]
            self._report(project, job_key, report)
            raise
        self._report(project, job_key, report)
        self._snapshots.clear()
        return report

    def _report(self, project, key, report):
        row = self.registry.records.get(project, key)
        if row is None or row.data.get("attempt") != report["attempt"]:
            raise ExpansionConflict("Another worker resumed review reconciliation")
        if row is not None and row.data["state"] == "complete" and row.data.get("policy") == POLICY:
            return
        self.registry.records.transact(
            project,
            {key: row.revision},
            {key: report},
            knowledge_version=report["version"] if "error" not in report else None,
        )

    def _case(self, case, before, after, context=None, analyses=None, job_guard=None) -> bool:
        if case.state not in {"open", "prepared", "deferred"}:
            return False
        affected = (context.data.get("need") or {}).get("affected", []) if context else []
        ids = {metric.id for metric in after.metrics}
        targets = {(metric.table, metric.name) for metric in after.metrics}
        table = after.table_aliases.get(case.scope.get("table"), case.scope.get("table"))
        # A new metric has no previous target by design. Only an explicit former
        # target or a before/after transition establishes that a target disappeared.
        target_present = case.kind == "metric.add" and (table, case.target) in targets
        lost = [
            ref
            for ref in affected
            if not target_present
            and ref.startswith("metric:")
            and ref.removeprefix("metric:") not in ids
        ]
        pairs = {pair.metrics for pair in after.definition_pairs}
        lost.extend(
            ref
            for ref in affected
            if ref.startswith("definition_pair:")
            and tuple(ref.removeprefix("definition_pair:").split("|")) not in pairs
        )
        if case.kind in {"definition.decide", "definition.undecide"}:
            import json

            candidates, _ = self.registry.candidates(case.project_id, case.id, limit=100)
            for candidate in candidates:
                value = json.loads(self.artifacts.get_json(candidate.payload_key))
                pair = tuple(value.get("metrics", ()))
                if pair and pair not in pairs:
                    lost.append("definition_pair:" + "|".join(pair))
        if (
            case.kind == "metric.add"
            and before is not None
            and case.created_at <= after.created_at
            and (table, case.target) in {(metric.table, metric.name) for metric in before.metrics}
            and (table, case.target) not in targets
        ):
            lost.extend(
                "metric:" + metric.id
                for metric in before.metrics
                if (metric.table, metric.name) == (table, case.target)
            )
        if (
            before is not None
            and case.created_at <= after.created_at
            and table in {item.id for item in before.tables}
            and table not in {item.id for item in after.tables}
        ):
            lost.append("table:" + table)
        if not lost:
            proof = analyses.proof(case) if analyses is not None else None
            if proof:
                outcome, guards = proof
                self._supersede_case(
                    case,
                    outcome["references"],
                    before,
                    after,
                    context,
                    reason="analysis_replaced",
                    evidence=outcome,
                    guards={**(job_guard or {}), **guards},
                )
                return True
            return False
        self._supersede_case(case, sorted(set(lost)), before, after, context, guards=job_guard)
        return True

    def _supersede_case(
        self,
        case,
        lost,
        before,
        after,
        context,
        *,
        reason="target_removed",
        evidence=None,
        guards=None,
    ):
        project = case.project_id
        key = "CASE#" + case.id
        row = self.registry.records.get(project, key)
        if row is None or row.data != body(case):
            raise ExpansionConflict("The review changed during reconciliation")
        marker_key = SUPERSEDED + case.id
        marker = self.registry.records.get(project, marker_key)
        now = datetime.now(UTC)
        receipt = {
            "state": "superseded",
            "reason": reason,
            "references": lost,
            "knowledge_version": after.version,
            "previous_version": before.version if before else None,
            "case_revision": case.revision + 1,
            "at": now.isoformat(),
            "previous_case": body(case),
            **(evidence or {}),
        }
        history = f"REVIEW_SUPERSESSION_HISTORY#{case.id}#{case.revision + 1:012d}"
        epoch_key = "SEMANTIC#" + case.id
        epoch = self.registry.records.get(project, epoch_key)
        self.registry.records.transact(
            project,
            {
                key: row.revision,
                marker_key: marker.revision if marker else None,
                history: None,
                epoch_key: epoch.revision if epoch else None,
                "DECISION_CONTEXT#" + case.id: context.revision if context else None,
                **(guards or {}),
            },
            {
                key: body(
                    case.model_copy(
                        update={
                            "state": "resolved",
                            "revision": case.revision + 1,
                            "updated_at": now,
                        }
                    )
                ),
                marker_key: receipt,
                history: receipt,
                epoch_key: {"changed_at": now.isoformat()},
            },
            knowledge_version=after.version,
        )

    @staticmethod
    def _lost_changes(changes, before, after) -> list[str]:
        if before is None:
            return []
        before_ids = {metric.id for metric in before.metrics}
        after_ids = {metric.id for metric in after.metrics}
        before_tables = {table.id for table in before.tables}
        after_tables = {table.id for table in after.tables}
        before_pairs = {pair.metrics for pair in before.definition_pairs}
        after_pairs = {pair.metrics for pair in after.definition_pairs}
        lost = []
        for raw in changes:
            change = current_change(after, raw)
            if isinstance(change, MetricUpdate | MetricRemove | ProposalAccept | ProposalReject):
                if change.metric in before_ids - after_ids:
                    lost.append("metric:" + change.metric)
            elif isinstance(change, FormSet) and change.target == "metric":
                if change.id in before_ids - after_ids:
                    lost.append("metric:" + change.id)
            elif (
                isinstance(change, DefinitionDecide | DefinitionUndecide)
                and change.metrics in before_pairs - after_pairs
            ):
                lost.append("definition_pair:" + "|".join(change.metrics))
            table = getattr(change, "table", None)
            if isinstance(table, str) and table in before_tables - after_tables:
                lost.append("table:" + table)
            # MetricAdd deliberately has no existence requirement for its new target.
        return sorted(set(lost))

    def _change(self, change, lost, after):
        token = self.changes.claim(change.project_id, change.id)
        try:
            current = self.changes.get(change.project_id, change.id)
            if current is None or current.model_dump() != change.model_dump():
                raise ChangeBusy(change.id)
            now = datetime.now(UTC)
            receipt = {
                "state": "superseded",
                "reason": "premise_removed",
                "references": lost,
                "knowledge_version": after.version,
                "previous_version": change.base_version,
                "at": now.isoformat(),
            }
            self.changes.put(
                change.model_copy(
                    update={
                        "status": "discarded",
                        "decided_by": "system:publication",
                        "decided_at": now,
                        "superseded": receipt,
                    }
                ),
                claimed=token,
            )
        finally:
            self.changes.release(change.project_id, change.id, token)


def attach_review_lifecycle(
    knowledge, artifacts, registry, changes, identifiers=None
) -> ReviewLifecycle:
    service = ReviewLifecycle(knowledge, artifacts, registry, changes, identifiers)
    if isinstance(registry.records, InMemoryExpansionRepository):
        registry.records.knowledge_version = knowledge.pointer
        registry.records._lock = knowledge.source_epoch.lock
    if isinstance(changes, InMemoryChangeRepository):
        changes._knowledge = knowledge
    knowledge.after_activation = service
    registry.before_review = service.ensure_case_current
    return service
