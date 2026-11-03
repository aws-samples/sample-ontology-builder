"""Idempotent observations and reusable cases, separate from operational publication."""

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from application.artifacts import ArtifactStore
from application.documents.proposal_review import meaning
from application.knowledge.expansion_models import (
    Candidate,
    DecisionRecord,
    Observation,
    ReviewCase,
    ReviewedCandidate,
    Support,
)
from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from application.knowledge.expansion_suggestions import business_text
from core.knowledge.edit import Change
from core.knowledge.proposal_identity import NORMALIZATION, fingerprint, word


def target_of(payload: dict[str, Any]) -> str:
    target = payload.get(
        "term", payload.get("name", payload.get("metric", payload.get("table", "")))
    )
    if isinstance(target, dict):
        target = target.get("term", "")
    return str(target)


def body(model) -> dict:
    return model.model_dump(mode="json")


@dataclass
class ExpansionRegistry:
    records: ExpansionRepository
    artifacts: ArtifactStore
    before_review: Callable[[str, str], None] | None = None

    @staticmethod
    def content_key(project: str, content: Any) -> str:
        return f"projects/{project}/expansion/content/{fingerprint(content)}.json"

    def artifact(self, project: str, content: Any) -> str:
        key = self.content_key(project, content)
        self.artifacts.put_json(key, json.dumps(content, ensure_ascii=False, sort_keys=True))
        return key

    def observe_raw(
        self,
        project: str,
        *,
        source_kind: str,
        source_id: str,
        content_version: str,
        locator: str,
        extractor: str,
        run_id: str,
        knowledge_version: int,
        kind: str,
        target: str,
        payload: Any,
        references: list[str],
        scope: dict[str, str] | None = None,
        original_family: str = "",
        created_at=None,
        expected_knowledge_version: int | None = None,
    ) -> Observation:
        id = fingerprint(
            [project, source_kind, source_id, content_version, locator, extractor, run_id]
        )
        key = "OBSERVATION#" + id
        source_key = f"SOURCE#{fingerprint([source_kind, source_id])}#{id}"
        payload_key = self.content_key(project, payload)
        refs_key = self.content_key(project, references)
        digest = fingerprint([payload_key, refs_key, kind, target, scope or {}, knowledge_version])
        found = self.records.get(project, key)
        if found:
            if found.data["observation"]["payload_digest"] != digest:
                raise ExpansionConflict("Repeated observation has different original content")
            self._check_version(project, found, expected_knowledge_version)
            return Observation.model_validate(found.data["observation"])
        self.artifact(project, payload)
        self.artifact(project, references)
        observation = Observation(
            id=id,
            project_id=project,
            source_kind=source_kind,
            source_id=source_id,
            content_version=content_version,
            locator=locator,
            extractor=extractor,
            run_id=run_id,
            knowledge_version=knowledge_version,
            original_family=original_family,
            scope=scope or {},
            kind=kind,
            target=target,
            canonical_key=fingerprint([kind, target, scope, payload]),
            payload_key=payload_key,
            payload_digest=digest,
            original_key=payload_key,
            references_key=refs_key,
            created_at=created_at or datetime.now(UTC),
        )
        try:
            self.records.transact(
                project,
                {key: None, source_key: None},
                {
                    key: {"observation": body(observation), "candidate_id": ""},
                    source_key: {"observation_id": id, "candidate_id": ""},
                },
                knowledge_version=expected_knowledge_version,
            )
        except ExpansionConflict:
            found = self.records.get(project, key)
            if found is None or found.data["observation"]["payload_digest"] != digest:
                raise
            self._check_version(project, found, expected_knowledge_version)
            return Observation.model_validate(found.data["observation"])
        return observation

    def _check_version(self, project, row, number):
        if number is not None:
            self.records.transact(project, {row.key: row.revision}, {}, knowledge_version=number)

    def observe(
        self,
        project: str,
        change: Change,
        *,
        source_kind: str,
        source_id: str,
        content_version: str,
        locator: str,
        extractor: str,
        run_id: str,
        knowledge_version: int,
        scope: dict[str, str] | None = None,
        references: list[str] | None = None,
        original: Any = None,
        original_family: str = "",
        polarity: str = "supports",
        review_basis: str | None = None,
        expected_knowledge_version: int | None = None,
    ) -> Candidate:
        table = getattr(change, "table", None)
        implied = {"table": table} if isinstance(table, str) else {}
        if implied and scope and scope.get("table", table) != table:
            raise ValueError("Candidate scope disagrees with its table reference")
        scope = {**implied, **(scope or {})}
        payload = meaning(change)
        kind, target = str(payload.get("kind", change.kind)), target_of(payload)
        if kind == "term":
            target = word(target)
        canonical = fingerprint([NORMALIZATION, kind, target, scope, payload])
        target_key = fingerprint([kind, target, scope])
        observation_id = fingerprint(
            [
                project,
                source_kind,
                source_id,
                content_version,
                locator,
                extractor,
                run_id,
            ]
        )
        contents = change.model_dump(mode="json")
        refs = list(dict.fromkeys(references or []))
        original = original if original is not None else contents
        payload_key = self.content_key(project, contents)
        refs_key = self.content_key(project, refs)
        original_key = self.content_key(project, original)
        digest = fingerprint(
            [payload_key, refs_key, original_key, scope, polarity, knowledge_version]
        )
        observed_key = "OBSERVATION#" + observation_id
        observed = self.records.get(project, observed_key)
        if observed:
            if observed.data["observation"]["payload_digest"] != digest:
                raise ExpansionConflict("The same observation identity has different content")
            return self.refresh_basis(
                project, observed.data["candidate_id"], review_basis, expected_knowledge_version
            )
        self.artifact(project, contents)
        self.artifact(project, refs)
        self.artifact(project, original)
        now = datetime.now(UTC)
        observation = Observation(
            id=observation_id,
            project_id=project,
            source_kind=source_kind,
            source_id=source_id,
            content_version=content_version,
            locator=locator,
            extractor=extractor,
            run_id=run_id,
            knowledge_version=knowledge_version,
            original_family=original_family,
            scope=scope,
            kind=kind,
            target=target,
            canonical_key=canonical,
            payload_key=payload_key,
            payload_digest=digest,
            original_key=original_key,
            references_key=refs_key,
            created_at=now,
            polarity=polarity,
        )
        observed_key = "OBSERVATION#" + observation_id
        exact_key, case_key = "EXACT#" + canonical, "TARGET#" + target_key
        for attempt in range(12):
            observed = self.records.get(project, observed_key)
            if observed:
                if observed.data["observation"]["payload_digest"] != digest:
                    raise ExpansionConflict("The same observation identity has different content")
                return self.refresh_basis(
                    project, observed.data["candidate_id"], review_basis, expected_knowledge_version
                )
            exact, grouped = (
                self.records.get(project, exact_key),
                self.records.get(project, case_key),
            )
            candidate_id = exact.data["id"] if exact else "candidate-" + uuid.uuid4().hex
            case_id = grouped.data["id"] if grouped else "review-" + uuid.uuid4().hex
            candidate_key, review_key = "CANDIDATE#" + candidate_id, "CASE#" + case_id
            old_candidate = self.records.get(project, candidate_key) if exact else None
            old_case = self.records.get(project, review_key) if grouped else None
            candidate = (
                Candidate.model_validate(old_candidate.data)
                if old_candidate
                else Candidate(
                    id=candidate_id,
                    project_id=project,
                    case_id=case_id,
                    kind=kind,
                    target=target,
                    scope=scope,
                    canonical_key=canonical,
                    payload_key=payload_key,
                    label=target,
                    created_at=now,
                    updated_at=now,
                )
            )
            review = (
                ReviewCase.model_validate(old_case.data)
                if old_case
                else ReviewCase(
                    id=case_id,
                    project_id=project,
                    target_key=target_key,
                    kind=kind,
                    target=target,
                    scope=scope,
                    question=f"{target}: 어떤 정의와 적용 범위를 사용할까요?",
                    created_at=now,
                    updated_at=now,
                )
            )
            if candidate.case_id != case_id:
                raise ExpansionConflict("Candidate and target index disagree")
            moved_basis = bool(
                review_basis is not None
                and candidate.review_basis
                and review_basis != candidate.review_basis
            )
            supersession_key = "REVIEW_SUPERSESSION#" + case_id
            supersession = self.records.get(project, supersession_key)
            reappeared = bool(
                review.state == "resolved"
                and supersession
                and supersession.data["case_revision"] == review.revision
                and (
                    source_kind != "analysis"
                    or knowledge_version > supersession.data["knowledge_version"]
                )
            )
            changed_meaning = (
                old_candidate is None or polarity == "contradicts" or moved_basis or reappeared
            )
            candidate = candidate.model_copy(
                update={
                    "support_revision": candidate.support_revision + 1,
                    "supports": candidate.supports + (polarity == "supports"),
                    "contradictions": candidate.contradictions + (polarity == "contradicts"),
                    "semantic_revision": candidate.semantic_revision
                    + (polarity == "contradicts" or reappeared),
                    "status": "open"
                    if polarity == "contradicts" or moved_basis or reappeared
                    else candidate.status,
                    "review_basis": review_basis
                    if review_basis is not None
                    else candidate.review_basis,
                    "search_text": candidate.search_text or business_text(payload)[:1600],
                    "updated_at": now,
                }
            )
            review = review.model_copy(
                update={
                    "revision": review.revision + bool(old_case and changed_meaning),
                    "candidates": review.candidates + (old_candidate is None),
                    "state": "open" if changed_meaning else review.state,
                    "updated_at": now,
                }
            )
            support = Support(
                project_id=project,
                candidate_id=candidate_id,
                observation_id=observation_id,
                revision=candidate.support_revision,
                source_kind=source_kind,
                source_id=source_id,
                content_version=content_version,
                original_family=original_family,
                references_key=refs_key,
                polarity=polarity,
            )
            support_key = f"SUPPORT#{candidate_id}#{support.revision:012d}#{observation_id}"
            source_key = f"SOURCE#{fingerprint([source_kind, source_id])}#{observation_id}"
            support_epoch_key = "SUPPORT_EPOCH#" + case_id
            support_epoch = self.records.get(project, support_epoch_key)
            expected = {
                observed_key: None,
                support_key: None,
                source_key: None,
                candidate_key: old_candidate.revision if old_candidate else None,
                review_key: old_case.revision if old_case else None,
                exact_key: exact.revision if exact else None,
                case_key: grouped.revision if grouped else None,
                supersession_key: supersession.revision if supersession else None,
                support_epoch_key: support_epoch.revision if support_epoch else None,
            }
            puts = {
                observed_key: {"observation": body(observation), "candidate_id": candidate_id},
                support_key: body(support),
                source_key: {"candidate_id": candidate_id, "observation_id": observation_id},
                candidate_key: body(candidate),
                review_key: body(review),
                support_epoch_key: {"observation_id": observation_id},
            }
            if exact is None:
                puts[exact_key] = {"id": candidate_id}
                member_key = f"MEMBER#{case_id}#{candidate_id}"
                expected[member_key] = None
                puts[member_key] = {"id": candidate_id}
            if grouped is None:
                puts[case_key] = {"id": case_id}
            if source_kind != "document":
                policy_key = "REGISTRATION_CLASS#" + case_id
                policy = self.records.get(project, policy_key)
                expected[policy_key] = policy.revision if policy else None
                puts[policy_key] = {
                    "disposition": "decision",
                    "reason": "decision.explicit_request",
                    "policy": "source-knowledge-v1",
                }
            if changed_meaning:
                epoch_key = "SEMANTIC#" + case_id
                epoch = self.records.get(project, epoch_key)
                expected[epoch_key] = epoch.revision if epoch else None
                puts[epoch_key] = {"changed_at": now.isoformat()}
            if not changed_meaning:
                puts.pop(review_key)
                expected.pop(review_key)
            try:
                self.records.transact(
                    project, expected, puts, knowledge_version=expected_knowledge_version
                )
                return candidate
            except ExpansionConflict:
                time.sleep(min(0.001 * 2**attempt, 0.05))
        raise ExpansionConflict("Observation registration is busy; retry the same operation")

    def refresh_basis(
        self,
        project: str,
        id: str,
        basis: str | None,
        expected_knowledge_version: int | None = None,
    ) -> Candidate:
        for _ in range(8):
            row = self.records.get(project, "CANDIDATE#" + id)
            if row is None:
                raise LookupError("Candidate not found")
            candidate = Candidate.model_validate(row.data)
            if candidate.project_id != project:
                raise ExpansionConflict("Candidate belongs to another project")
            if basis is None or candidate.review_basis == basis:
                self._check_version(project, row, expected_knowledge_version)
                return candidate
            case = self.records.get(project, "CASE#" + candidate.case_id)
            assert case is not None
            review = ReviewCase.model_validate(case.data)
            epoch_key = "SEMANTIC#" + candidate.case_id
            epoch = self.records.get(project, epoch_key)
            now = datetime.now(UTC)
            candidate = candidate.model_copy(
                update={
                    "review_basis": basis,
                    "status": "open",
                    "updated_at": now,
                }
            )
            try:
                self.records.transact(
                    project,
                    {
                        row.key: row.revision,
                        case.key: case.revision,
                        epoch_key: epoch.revision if epoch else None,
                    },
                    {
                        row.key: body(candidate),
                        case.key: body(
                            review.model_copy(
                                update={
                                    "state": "open",
                                    "revision": review.revision + 1,
                                    "updated_at": now,
                                }
                            )
                        ),
                        epoch_key: {"changed_at": now.isoformat()},
                    },
                    knowledge_version=expected_knowledge_version,
                )
                return candidate
            except ExpansionConflict:
                continue
        raise ExpansionConflict("The decision premises are changing; retry")

    def candidate(self, project: str, id: str) -> Candidate:
        row = self.records.get(project, "CANDIDATE#" + id)
        if row is None:
            raise LookupError("Candidate not found")
        candidate = Candidate.model_validate(row.data)
        if candidate.project_id != project:
            raise ExpansionConflict("Candidate belongs to another project")
        return candidate

    def known(
        self, project: str, id: str, version: int, basis: str, source_revision: int = 0
    ) -> Candidate:
        """Record an already published definition; no new approval or knowledge write."""
        for _ in range(8):
            row = self.records.get(project, "CANDIDATE#" + id)
            assert row is not None
            candidate = Candidate.model_validate(row.data)
            case_row = self.records.get(project, "CASE#" + candidate.case_id)
            assert case_row is not None
            case = ReviewCase.model_validate(case_row.data)
            if candidate.decision_id or candidate.status != "open" or case.state == "prepared":
                return candidate
            now = datetime.now(UTC)
            decision = DecisionRecord(
                id=f"known-{id}-v{version}",
                project_id=project,
                case_id=case.id,
                case_revision=case.revision,
                action="adopt",
                reason=f"기존 지식 v{version}의 동일 정의입니다.",
                by="published-knowledge",
                selected=[
                    ReviewedCandidate(
                        id=id,
                        semantic_revision=candidate.semantic_revision,
                        support_revision=0,
                        case_revision=case.revision,
                    )
                ],
                scope=case.scope,
                base_version=version,
                source_revision=source_revision,
                premise_digest=basis,
                operation_id=f"known-{id}-v{version}",
                created_at=now,
                state="applied",
                knowledge_version=version,
                prepared_key=self.artifact(project, []),
            )
            decision_key = "DECISION#" + decision.id
            history_key = f"CASE_DECISION#{case.id}#{now.isoformat()}#{decision.id}"
            candidate = candidate.model_copy(
                update={
                    "status": "adopted",
                    "decision_id": decision.id,
                    "review_basis": basis,
                }
            )
            updated = case.model_copy(
                update={
                    "state": "resolved" if case.candidates == 1 else case.state,
                    "current_decision": case.current_decision or decision.id,
                    "updated_at": now,
                }
            )
            try:
                self.records.transact(
                    project,
                    {
                        row.key: row.revision,
                        case_row.key: case_row.revision,
                        decision_key: None,
                        history_key: None,
                    },
                    {
                        row.key: body(candidate),
                        case_row.key: body(updated),
                        decision_key: body(decision),
                        history_key: {"id": decision.id},
                    },
                )
                return candidate
            except ExpansionConflict:
                continue
        raise ExpansionConflict("The published definition is being registered; retry")

    def review(self, project: str, id: str) -> ReviewCase:
        row = self.records.get(project, "CASE#" + id)
        if row is None:
            raise LookupError("Review case not found")
        review = ReviewCase.model_validate(row.data)
        if review.project_id != project:
            raise ExpansionConflict("Review belongs to another project")
        return review

    def candidates(self, project: str, case_id: str, after: str = "", limit: int = 50):
        self.review(project, case_id)
        rows, following = self.records.page(project, f"MEMBER#{case_id}#", limit, after)
        return [self.candidate(project, row.data["id"]) for row in rows], following

    def supports(
        self,
        project: str,
        candidate_id: str,
        after: str = "",
        limit: int = 50,
        at: int | None = None,
    ):
        candidate = self.candidate(project, candidate_id)
        maximum = candidate.support_revision if at is None else at
        if maximum < 0 or maximum > candidate.support_revision:
            raise ValueError("The requested source revision does not exist")
        rows, following = self.records.page(project, f"SUPPORT#{candidate_id}#", limit, after)
        if any(row.data["revision"] >= maximum for row in rows):
            following = None
        return [
            Support.model_validate(row.data) for row in rows if row.data["revision"] <= maximum
        ], following

    def cases(self, project: str, after: str = "", limit: int = 50):
        rows, following = self.records.page(project, "CASE#", limit, after)
        return [ReviewCase.model_validate(row.data) for row in rows], following
