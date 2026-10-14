"""Reopen one affected judgment when its last document support becomes unavailable."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from application.knowledge.evidence_review import EvidenceReview
from application.knowledge.expansion_models import ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry, body
from core.knowledge.proposal_identity import fingerprint


@dataclass
class ExpansionEvidence:
    registry: ExpansionRegistry
    evidence_review: EvidenceReview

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
            supported = False
            cursor = ""
            while True:
                supports, following = self.registry.supports(project, id, cursor, 100)
                for support in supports:
                    if support.polarity != "supports":
                        continue
                    if support.source_kind != "document":
                        supported = True
                        break
                    refs = json.loads(self.registry.artifacts.get_json(support.references_key))
                    if any(
                        source.state == "available"
                        for source in self.evidence_review.sources(project, refs)
                    ):
                        supported = True
                        break
                if supported or following is None:
                    break
                cursor = following
            if supported:
                continue
            key = "CASE#" + candidate.case_id
            row = self.registry.records.get(project, key)
            if row is None:
                continue
            case = ReviewCase.model_validate(row.data)
            if case.state == "open":
                continue
            if case.current_decision:
                decision = self.registry.records.get(project, "DECISION#" + case.current_decision)
                if decision and decision.data["action"] == "retain":
                    continue
            epoch = self.registry.records.get(project, "SEMANTIC")
            now = datetime.now(UTC)
            self.registry.records.transact(
                project,
                {
                    key: row.revision,
                    "SEMANTIC": epoch.revision if epoch else None,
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
                    "SEMANTIC": {"changed_at": now.isoformat()},
                },
            )
            opened += 1
        return opened
