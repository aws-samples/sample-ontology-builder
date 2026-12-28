"""Preview a derived-reference repair, then publish and review an ordinary candidate.

Only one explicitly named project is handled. The preview binds preparation to the
exact active snapshot; promotion repeats the carried checks against the still-active
basis. Nothing is repaired in place, and executable defects are never guessed away.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from application.artifacts import ArtifactStore
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    VersionConflict,
    load_snapshot,
    next_version,
    prepare_snapshot,
    promote_version,
    publish_version,
    version_prefix,
)
from core.knowledge.edit import lost_edits
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.references import ReferenceNormalizationReport, normalize_references
from core.knowledge.stability import blocking_drops, concept_regressions, dropped_bindings

ORIGIN = "reference-repair:"
# What a publish derives from the rest of the knowledge, anew for every version.
DERIVED = {"definition_pairs", "name_collisions"}
_VERSION = {"version", "created_at"}


class CarriedCheck(BaseModel):
    lost_edits: list[str] = Field(default_factory=list)
    unsettled_concepts: list[str] = Field(default_factory=list)
    dropped_bindings: list[str] = Field(default_factory=list)
    blocking_drops: list[str] = Field(default_factory=list)


class ReferenceRepairPreview(BaseModel):
    project_id: str
    base_version: int
    digest: str
    normalization: ReferenceNormalizationReport
    metrics: int
    edits: int
    definition_pairs_before: int
    definition_pairs_after: int
    priority_pairs_before: int
    priority_pairs_after: int
    carried: CarriedCheck
    unexpected_changes: list[str]

    @property
    def safe(self) -> bool:
        return not (
            self.unexpected_changes
            or self.carried.lost_edits
            or self.carried.unsettled_concepts
            or self.carried.blocking_drops
        )


def preview_snapshot(
    before: KnowledgeSnapshot,
) -> tuple[ReferenceRepairPreview, KnowledgeSnapshot]:
    normalized, report = normalize_references(before)
    after = prepare_snapshot(normalized, before)
    was, now = before.model_dump(mode="json"), after.model_dump(mode="json")
    unexpected = sorted(
        key
        for key in was.keys() | now.keys()
        if key not in DERIVED | _VERSION and was.get(key) != now.get(key)
    )
    preview = ReferenceRepairPreview(
        project_id=before.project_id,
        base_version=before.version,
        digest=fingerprint(was),
        normalization=report,
        metrics=len(before.metrics),
        edits=len(before.edits),
        definition_pairs_before=len(before.definition_pairs),
        definition_pairs_after=len(after.definition_pairs),
        priority_pairs_before=sum(
            pair.agree is False and pair.decided is None for pair in before.definition_pairs
        ),
        priority_pairs_after=sum(
            pair.agree is False and pair.decided is None for pair in after.definition_pairs
        ),
        carried=CarriedCheck(
            lost_edits=lost_edits(before, after),
            unsettled_concepts=concept_regressions(before, after),
            dropped_bindings=dropped_bindings(before, after),
            blocking_drops=blocking_drops(before, after),
        ),
        unexpected_changes=unexpected,
    )
    return preview, after


@dataclass
class ReferenceRepairs:
    artifacts: ArtifactStore
    knowledge: KnowledgeRepository

    def _active(self, project_id: str) -> KnowledgeSnapshot:
        active = self.knowledge.active(project_id)
        if active is None:
            raise DecisionRefused("The project has no active knowledge version.")
        return load_snapshot(self.artifacts, active)

    def preview(self, project_id: str) -> ReferenceRepairPreview:
        return preview_snapshot(self._active(project_id))[0]

    def prepare(
        self, project_id: str, *, expected_version: int, expected_digest: str
    ) -> tuple[ReferenceRepairPreview, KnowledgeVersion]:
        revision = self.knowledge.source_revision(project_id)
        preview, snapshot = preview_snapshot(self._active(project_id))
        if (preview.base_version, preview.digest) != (expected_version, expected_digest):
            raise VersionConflict("The active knowledge changed; review a fresh preview.")
        self._require_safe(preview)
        if not preview.normalization.changed:
            raise DecisionRefused("There are no derived references to repair.")
        # Retry reuses an unchanged candidate instead of leaving duplicate candidates.
        for version in self.knowledge.list(project_id):
            if (
                version.status == "candidate"
                and version.base_version == expected_version
                and version.origin == ORIGIN + preview.digest
                and version.source_revision == revision
            ):
                self._require_candidate(snapshot, version)
                return preview, version
        snapshot = snapshot.model_copy(
            update={
                "version": next_version(self.knowledge, project_id),
                "created_at": datetime.now(UTC),
            }
        )
        candidate = publish_version(
            self.artifacts,
            self.knowledge,
            snapshot,
            origin=ORIGIN + preview.digest,
            applied="approved",
            replaces=expected_version,
            source_revision=revision,
            candidate=True,
        )
        self._require_candidate(snapshot, candidate)
        return preview, candidate

    def promote(self, project_id: str, version: int, *, by: str, reason: str) -> KnowledgeVersion:
        if not reason.strip():
            raise DecisionRefused("Give the reason for applying this repair.")
        candidate = self.knowledge.get(project_id, version)
        if candidate is None or candidate.status not in {"candidate", "published"}:
            raise DecisionRefused("Choose the prepared reference-repair candidate.")
        before = self._active(project_id)
        already_active = before.version == version and candidate.status == "published"
        if already_active:
            # Retry graph/review follow-up after a committed activation whose caller
            # failed. Only this exact active repair can be resumed.
            basis = (
                self.knowledge.get(project_id, candidate.base_version)
                if candidate.base_version is not None
                else None
            )
            if basis is None:
                raise DecisionRefused("The repair basis is unavailable.")
            before = load_snapshot(self.artifacts, basis)
        elif candidate.status != "candidate":
            raise DecisionRefused("This repair is no longer the active version.")
        if candidate.base_version != before.version:
            raise VersionConflict("The repair basis changed; review a fresh preview.")
        preview, expected = preview_snapshot(before)
        if candidate.origin != ORIGIN + preview.digest or (
            not already_active
            and candidate.source_revision != self.knowledge.source_revision(project_id)
        ):
            raise VersionConflict("The repair basis changed; review a fresh preview.")
        self._require_safe(preview)
        self._require_candidate(expected, candidate)
        if already_active:
            return candidate
        return promote_version(
            self.artifacts, self.knowledge, project_id, version, by=by, reason=reason
        )

    @staticmethod
    def _require_safe(preview: ReferenceRepairPreview) -> None:
        if not preview.safe:
            raise DecisionRefused(
                "The repair changes more than derived references or loses carried knowledge."
            )

    def _require_candidate(self, expected: KnowledgeSnapshot, candidate: KnowledgeVersion) -> None:
        stored = load_snapshot(self.artifacts, candidate)
        if stored.model_dump(mode="json", exclude=_VERSION) != expected.model_dump(
            mode="json", exclude=_VERSION
        ):
            raise DecisionRefused("The candidate differs from the reviewed reference repair.")
        prefix = version_prefix(candidate.project_id, candidate.version)
        archive_key = f"{prefix}/reference-normalization.json"
        if candidate.reference_normalization_key != archive_key:
            raise DecisionRefused("The candidate has no reference-normalization archive.")
        try:
            archive = ReferenceNormalizationReport.model_validate_json(
                self.artifacts.get_json(archive_key), context=STORED
            )
        except Exception as error:
            raise DecisionRefused(
                "The reference-normalization archive cannot be verified."
            ) from error
        if archive.model_dump(mode="json") != expected._reference_normalization:
            raise DecisionRefused("The archive differs from the reviewed reference repair.")
