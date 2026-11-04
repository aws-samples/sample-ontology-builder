"""Proof that a published analysis has replaced an entirely automatic review case."""

import json
from dataclasses import dataclass
from functools import cached_property

from application.knowledge.expansion_models import Support
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.knowledge_store import TRANSLATION_ORIGIN, KnowledgeRepository
from application.knowledge.metric_readings import MetricReadings
from core.knowledge.computation import definition_key
from core.knowledge.edit import MetricAdd
from core.knowledge.merge import reading_key
from core.knowledge.model import STORED, KnowledgeSnapshot, MetricComputation
from core.knowledge.proposal_identity import fingerprint


@dataclass
class AnalysisReviews:
    registry: ExpansionRegistry
    knowledge: KnowledgeRepository
    # The knowledge as reviewed: its identifiers canonical (expansion_basis).
    snapshot: KnowledgeSnapshot
    # The same version as stored, whose identifiers the analysis readings were keyed
    # with; None: `snapshot` is it.
    stored: KnowledgeSnapshot | None = None

    @cached_property
    def metrics(self):
        return {(metric.table, metric.name): metric for metric in self.snapshot.metrics}

    @cached_property
    def tables(self):
        return {table.id: table for table in self.snapshot.tables}

    @cached_property
    def by_id(self):
        return {metric.id: metric for metric in self.snapshot.metrics}

    @cached_property
    def lineage(self):
        """Only the current snapshot's published ancestry can provide evidence.

        Status alone is insufficient: a writer can claim a "published" version and
        stop before activation. Older deployments have no activation receipts; the
        current version's base chain still proves which versions it was built over.
        """
        versions = {v.version: v for v in self.knowledge.list(self.snapshot.project_id)}
        ancestors = set()
        number = self.snapshot.version
        while number in versions and number not in ancestors:
            ancestors.add(number)
            number = versions[number].base_version
        return {number: versions[number] for number in ancestors}

    @cached_property
    def versions(self):
        runs = set(self.snapshot.analysis_runs)
        return sorted(
            (
                version
                for version in self.lineage.values()
                if version.status == "published" and version.origin in runs
            ),
            key=lambda version: version.version,
            reverse=True,
        )

    def proof(self, case):
        """The outcome and support epoch to guard, or None for any uncertain/manual case.

        Individual alternatives stay immutable. A case sharing any source or explicit
        decision with a person remains theirs to review, even if analysis also supports
        it. A proposal still in the snapshot remains the single visible decision.
        """
        if case.kind != "metric.add" or case.current_decision:
            return None
        table_id = self.snapshot.table_aliases.get(case.scope.get("table"), case.scope.get("table"))
        metric = self.metrics.get((table_id, case.target))
        table = self.tables.get(table_id)
        if metric is None or table is None:
            return None
        if metric.proposed is not None:
            options = {"table": metric.table, "metrics": self.by_id, "tables": self.tables}
            proposed = definition_key(metric.proposed, **options)
            if proposed != definition_key(metric, **options) and all(
                proposed
                != definition_key(
                    metric.model_copy(
                        update={
                            field: getattr(declined, field)
                            for field in MetricComputation.model_fields
                        }
                    ),
                    **options,
                )
                for declined in metric.declined
            ):
                return None
        outcome = self._outcome(metric, table.source_id)
        if outcome is None:
            return None
        # Every observe transaction advances this row, including another source's
        # support for an exact existing candidate (which need not change the case).
        epoch_key = "SUPPORT_EPOCH#" + case.id
        epoch = self.registry.records.get(case.project_id, epoch_key)
        candidate_count = 0
        cursor = ""
        while True:
            members, following = self.registry.records.page(
                case.project_id, "MEMBER#" + case.id + "#", 100, cursor
            )
            candidates = [
                self.registry.candidate(case.project_id, member.data["id"]) for member in members
            ]
            for candidate in candidates:
                candidate_count += 1
                if candidate.decision_id or candidate.status != "open":
                    return None
                support_count = 0
                support_cursor = ""
                while True:
                    support_rows, more = self.registry.records.page(
                        case.project_id,
                        "SUPPORT#" + candidate.id + "#",
                        100,
                        support_cursor,
                    )
                    supports = [
                        Support.model_validate(row.data)
                        for row in support_rows
                        if row.data["revision"] <= candidate.support_revision
                    ]
                    if any(
                        row.data["revision"] >= candidate.support_revision for row in support_rows
                    ):
                        more = None
                    for support in supports:
                        support_count += 1
                        if (
                            support.source_kind != "analysis"
                            or support.source_id != table.source_id
                            or not support.content_version.isdecimal()
                            or int(support.content_version) > outcome["analysis_version"]
                        ):
                            return None
                    if more is None:
                        break
                    support_cursor = more
                if not support_count or support_count != candidate.support_revision:
                    return None
            if following is None:
                break
            cursor = following
        if not candidate_count or candidate_count != case.candidates:
            return None
        return outcome, {epoch_key: epoch.revision if epoch else None}

    @cached_property
    def basis(self):
        """Each metric's computation as the readings name it, by its physical locator."""
        stored = self.stored or self.snapshot
        tables = {table.id: table for table in stored.tables}
        usable = {metric.id: metric for metric in stored.metrics if metric.status != "invalid"}
        return {
            (table.database, table.name, metric.name): reading_key(
                metric, metrics=usable, tables=tables
            )
            for metric in stored.metrics
            if (table := tables.get(metric.table)) is not None
        }

    def _outcome(self, metric, source_id):
        table = self.tables[metric.table]
        locator = (table.database, table.name, metric.name)
        kept = MetricReadings(self.registry.records).of_metric(
            self.snapshot.project_id, source_id, locator
        )
        if kept is not None:
            key, readings = kept
            published = {n for n, v in self.lineage.items() if v.status == "published"}
            reading = next((r for r in readings if r.knowledge_version in published), None)
            if (
                reading is None
                # Read against another definition than the one now held: a person's
                # edit since, which the analysis has not read yet.
                or reading.basis_key != self.basis.get(locator)
                # It proposed what the knowledge no longer holds: a newer reading still
                # to be written, or a person's decision.
                or (reading.proposal_key and len(reading.confirmations) >= 2)
            ):
                return None
            return {
                "analysis_run": reading.run_id,
                "analysis_version": reading.knowledge_version,
                "evidence": key,
                "evidence_kind": "metric_reading",
                "references": ["metric:" + metric.id],
            }
        # Older analyses kept no reading of a metric. A persisted receipt is
        # positive evidence, unlike an absent candidate or an incomplete intake step.
        # The newest observation for this source/metric wins; an unfinished run cannot
        # make the previous differing observation appear to be a receipt.
        project = self.snapshot.project_id
        for version in self.versions:
            for extractor in ("structured-analysis", "structured-analysis:registration-v1"):
                key = "OBSERVATION#" + fingerprint(
                    [
                        project,
                        "analysis",
                        source_id,
                        str(version.version),
                        "metric:" + metric.id,
                        extractor,
                        version.origin,
                    ]
                )
                row = self.registry.records.get(project, key)
                if row is None:
                    continue
                decision = extractor == "structured-analysis"
                if decision and any(
                    later.version > version.version
                    and not later.origin.startswith(TRANSLATION_ORIGIN)
                    for later in self.lineage.values()
                ):
                    # A later person can accept/reject this definition and clear its
                    # marker. Only translation versions leave the source computation
                    # unchanged by contract, making equality now proof of equality in
                    # that analysis. All other intervening publications are uncertain.
                    return None
                value = row.data["observation"]
                payload = json.loads(self.registry.artifacts.get_json(value["payload_key"]))
                raw = payload if decision else payload.get("change")
                if raw is None:
                    return None
                change = MetricAdd.model_validate(raw, context=STORED)
                proposed = metric.model_copy(
                    update={
                        field: getattr(change.definition, field)
                        for field in MetricComputation.model_fields
                    }
                )
                options = {"table": metric.table, "metrics": self.by_id, "tables": self.tables}
                if (change.table, change.name) != (metric.table, metric.name) or definition_key(
                    proposed, **options
                ) != definition_key(metric, **options):
                    return None
                return {
                    "analysis_run": version.origin,
                    "analysis_version": version.version,
                    "evidence": key,
                    "evidence_kind": (
                        "unchanged_analysis_definition" if decision else "analysis_receipt"
                    ),
                    "references": ["metric:" + metric.id],
                }
        return None
