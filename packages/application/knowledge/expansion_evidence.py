"""Reopen one affected judgment when its last document support becomes unavailable."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import TypeAdapter

from application.knowledge import evidence
from application.knowledge.evidence_review import EvidenceReview
from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry, body
from application.knowledge.knowledge_store import load_snapshot
from core.knowledge.edit import Change
from core.knowledge.model import STORED
from core.knowledge.proposal_identity import fingerprint


@dataclass
class ExpansionEvidence:
    registry: ExpansionRegistry
    evidence_review: EvidenceReview
    _current: dict = field(default_factory=dict, init=False)

    def current(self, project):
        if project not in self._current:
            active = self.evidence_review.knowledge.active(project)
            snapshot = load_snapshot(self.evidence_review.artifacts, active) if active else None
            self._current[project] = (
                (snapshot, self.evidence_review.ledger(active, snapshot))
                if active
                else (None, None)
            )
        return self._current[project]

    def view(self, project: str, case: ReviewCase) -> ReviewCase:
        if case.state != "open" or not case.current_decision:
            return case
        marker = self.registry.records.get(project, "SOURCE_REVIEW#" + case.id)
        if marker is None or marker.data["revision"] != case.revision:
            return case
        _, ledger = self.current(project)
        support = ledger.definitions.get(marker.data["target"]) if ledger else None
        # F8 already records the person's confirmation. Do not ask it a second time;
        # a later alternative changes the case revision and remains a new question.
        if support is None or support.ownership == "person":
            return case.model_copy(update={"state": "resolved"})
        return case

    def refresh_document(self, project: str, document: str) -> int:
        affected = set()
        after = ""
        while True:
            rows, following = self.registry.records.page(
                project,
                f"SOURCE#{fingerprint(['document', document])}#",
                100,
                after,
            )
            affected.update(
                row.data["candidate_id"] for row in rows if row.data.get("candidate_id")
            )
            if following is None:
                break
            after = following
        opened = 0
        for id in affected:
            candidate = self.registry.candidate(project, id)
            if candidate.status != "adopted":
                continue
            snapshot, ledger = self.current(project)
            if snapshot is None or ledger is None:
                continue
            change = TypeAdapter(Change).validate_json(
                self.registry.artifacts.get_json(candidate.payload_key),
                context=STORED,
            )
            target = evidence.target_of(change)
            accepted = ledger.definitions.get(target) if target else None
            if (
                accepted is None
                or accepted.ownership == "person"
                or not evidence.declares(change, snapshot)
            ):
                continue
            if any(
                source.state == "available"
                for source in self.evidence_review.sources(project, accepted.references)
            ):
                continue
            key = "CASE#" + candidate.case_id
            row = self.registry.records.get(project, key)
            if row is None:
                continue
            case = ReviewCase.model_validate(row.data)
            from application.knowledge.review_lifecycle import superseded_case

            if superseded_case(self.registry, case):
                continue
            if case.state == "open":
                continue
            if case.current_decision:
                decision = self.registry.records.get(project, "DECISION#" + case.current_decision)
                if decision and decision.data["action"] == "retain":
                    continue
            marker_key = "SOURCE_REVIEW#" + case.id
            marker = self.registry.records.get(project, marker_key)
            epoch_key = "SEMANTIC#" + case.id
            epoch = self.registry.records.get(project, epoch_key)
            now = datetime.now(UTC)
            self.registry.records.transact(
                project,
                {
                    key: row.revision,
                    marker_key: marker.revision if marker else None,
                    epoch_key: epoch.revision if epoch else None,
                },
                {
                    key: body(
                        case.model_copy(
                            update={
                                "state": "open",
                                "revision": case.revision + 1,
                                "updated_at": now,
                                "question": (
                                    f"{case.target}: 사용할 수 있는 근거가 없습니다. "
                                    "정의를 다시 확인할까요?"
                                ),
                            }
                        )
                    ),
                    epoch_key: {"changed_at": now.isoformat()},
                    marker_key: {"target": target, "revision": case.revision + 1},
                },
            )
            opened += 1
        return opened
