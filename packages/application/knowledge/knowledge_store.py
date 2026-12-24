"""Knowledge versions of a project and the pointer to the active one.

Each version is immutable (a snapshot and its RDF in S3). Publishing first claims its
number, with a condition that no version holds it, then writes its files, then moves
the pointer with a condition on the version it replaces: two publishes at once cannot
write over each other's files, and neither moves the pointer from under the other.

A candidate is published without moving the pointer: questions keep the active version
while an operator evaluates it, then promotes it (the pointer moves to it) or discards
it. Promotion moves the pointer only between neighbours, a version and the one it was
made from: a candidate over the version it was made from (nothing published since is
missing from it), or back from a version to the one it was made from (a rollback).
"""

import builtins
import json
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from application.artifacts import ArtifactStore
from application.knowledge import evidence as provenance
from application.knowledge.graph_artifacts import GraphManifest, save_modules
from application.knowledge.graph_quality import QualitySummary
from application.knowledge.identifier_manifest import IdentifierManifest, empty_snapshot, migrated
from application.knowledge.identifier_verification import MigrationVerification
from application.knowledge.source_epoch import SourceEpoch
from core.knowledge.concepts import derive_concepts
from core.knowledge.forms import settled
from core.knowledge.identifiers import FIRST_VERSION_SCOPED, validate_read
from core.knowledge.model import SNAPSHOT_SCHEMA, STORED, WRITE_SNAPSHOT_SCHEMA, KnowledgeSnapshot
from core.knowledge.name_collisions import with_name_collisions
from core.knowledge.ontop import db_metadata
from core.knowledge.ontop_rows import MAPPING_FORMAT_FILE, mapping_format
from core.knowledge.publication import requires_review
from core.knowledge.rdf import mapping_graph, ontology_graph, validate_iri_names
from core.knowledge.references import (
    ReferenceNormalizationReport,
    annotate_missing_denominators,
    normalize_references,
    validate_references,
)
from core.knowledge.term_labels import with_term_labels
from core.outside_errors import answered, sdk_failed

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)


class NewerKnowledge(RuntimeError):
    """The active knowledge was written by a newer release; this one does not write over it."""


class VersionDecision(BaseModel):
    """An operator's promotion or discarding of a version: who, when, why, on what."""

    model_config = ConfigDict(extra="allow")

    action: str  # "promote" | "discard"
    by: str
    at: datetime
    reason: str
    # The evaluation and probe reports (S3 keys) of this version it was decided on.
    evaluations: list[str] = []
    # A promotion: the version that was active, the point to roll back to.
    replaced: int | None = None
    # A promotion over versions published since this one was made, dropping them.
    forced: bool = False
    # A discard for a defect of its measurements (its sizes or bounds were wrong): the scan
    # floor's samples measured under it are dropped from every pool (scan_floor.py).
    measurement_defect: bool = False
    # The active version's evaluation and this one's, scored under one condition
    # (application.questions.comparison): the condition, both scores, the cases that flipped.
    comparison: dict[str, Any] | None = None


class KnowledgeVersion(BaseModel):
    # A field a newer release added to the record is kept when this one writes it again.
    model_config = ConfigDict(extra="allow")

    project_id: str
    version: int
    created_at: datetime
    # How it came about: the analysis run that produced it, applied automatically or approved.
    origin: str
    applied: str  # "automatic" | "approved"
    snapshot_key: str
    ontology_key: str
    mapping_key: str
    tables: int
    joins: int
    metrics: int
    valid_metrics: int
    graph_loaded: bool = False
    graph_error: str = ""
    # Its graph checked against the quality shapes once loaded (graph_quality); None: not
    # checked (a release before, or the check failed). Additive: an older release reads
    # the record without it.
    graph_quality: QualitySummary | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The knowledge schema of the release that published it (SNAPSHOT_SCHEMA).
    schema_version: int = 1
    # "published": made active when published (or promoted since); "candidate": published
    # beside the active version, for an operator to evaluate; "discarded": never active.
    status: str = "published"
    # The active version it was made from; None: the first, or published before this was.
    base_version: int | None = None
    decisions: list[VersionDecision] = []
    source_revision: int | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence_key: str = Field(default="", exclude_if=lambda value: not value)
    graph_manifest_key: str = Field(default="", exclude_if=lambda value: not value)
    reference_normalization_key: str = Field(default="", exclude_if=lambda value: not value)
    registry_revision: int | None = Field(default=None, exclude=True)
    registry_guards: dict[str, int] = Field(default_factory=dict, exclude=True)
    evaluation_guards: dict[str, int] = Field(default_factory=dict, exclude=True)
    document_guards: dict[str, str] = Field(default_factory=dict, exclude=True)
    rejection_guards: list[tuple[str, str]] = Field(default_factory=list, exclude=True)


class VersionConflict(Exception):
    pass


class DecisionRefused(ValueError):
    """A promotion or discarding that would lose knowledge, or has nothing to act on."""


class StaleCandidate(DecisionRefused):
    """A promotion past versions published since the candidate was made: their changes
    (people's edits among them) are not in it. `base`: the version it was made from;
    `active`: the version active now."""

    def __init__(self, message: str, base: int | None, active: int) -> None:
        super().__init__(message)
        self.base, self.active = base, active


class KnowledgeRepository(Protocol):
    def source_revision(self, project_id: str) -> int: ...
    def active(self, project_id: str) -> KnowledgeVersion | None: ...
    def claim(self, version: KnowledgeVersion) -> None:
        """Record `version` if no version holds its number yet, or VersionConflict."""

    def release(self, version: KnowledgeVersion) -> None:
        """Forget a claimed version whose files could not be written."""

    def put_version(self, version: KnowledgeVersion) -> None:
        """Record what became of a version (loaded into the graph); its number is its own."""

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        """Point at `version` if the active version is still `replaces`."""

    def pointer(self, project_id: str) -> int | None:
        """The active version's number as last written (a strongly consistent read)."""

    def activated_versions(self, project_id: str) -> set[int]:
        """Versions proven active, even after a rollback; never unactivated claims."""
        ...

    def list(self, project_id: str) -> builtins.list[KnowledgeVersion]: ...

    def latest(self, project_id: str) -> KnowledgeVersion | None:
        """Highest claimed number, including candidate and discarded versions."""

    def get(self, project_id: str, number: int) -> KnowledgeVersion | None:
        """One version by its number, read by its key (not every version listed)."""


def version_prefix(project_id: str, version: int) -> str:
    return f"projects/{project_id}/knowledge/v{version:04d}"


def find_version(
    knowledge: KnowledgeRepository, project_id: str, number: int
) -> KnowledgeVersion | None:
    return knowledge.get(project_id, number)


def next_version(knowledge: KnowledgeRepository, project_id: str) -> int:
    """The number a new version takes: after every version, a candidate waiting above
    the active one or one discarded included."""
    latest = knowledge.latest(project_id)
    return latest.version + 1 if latest else 1


def load_snapshot(store: ArtifactStore, version: KnowledgeVersion) -> KnowledgeSnapshot:
    snapshot = KnowledgeSnapshot.model_validate_json(
        store.get_json(version.snapshot_key), context=STORED
    )
    if max(snapshot.schema_version, version.schema_version) > SNAPSHOT_SCHEMA:
        raise NewerKnowledge("이 지식 버전을 해석하려면 더 새로운 읽기 배포가 필요합니다.")
    validate_read(snapshot)
    unknown = sorted(set(_unknown(snapshot)))
    if unknown:
        log.warning(
            "knowledge v%s holds fields this release does not know, kept as they are: %s",
            version.version,
            ", ".join(unknown[:20]),
        )
    return annotate_missing_denominators(snapshot)


def _unknown(model: BaseModel, at: str = "") -> list[str]:
    found = [f"{at}{k}" for k in (model.model_extra or {})]
    for name in type(model).model_fields:
        value = getattr(model, name)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, BaseModel):
                found += _unknown(item, f"{at}{name}.")
    return found


class InMemoryKnowledgeRepository:
    def __init__(self) -> None:
        self.source_epoch = SourceEpoch()
        self._versions: dict[tuple[str, int], KnowledgeVersion] = {}
        self._active: dict[str, int] = {}
        self._activated: dict[str, set[int]] = {}
        self.registry_revision: Callable[[str], int] = lambda _project: 0
        self.document_guard: Callable[[str, str], str | None] = lambda _project, _id: None
        self.rejection_guard: Callable[[str, str, str], bool] = lambda _project, _scope, _key: False
        self.registry_guard: Callable[[str, str], int] = lambda _project, _key: 0
        self.evaluation_guard: Callable[[str, str], int] = lambda _project, _key: 0

    def active(self, project_id: str) -> KnowledgeVersion | None:
        number = self._active.get(project_id)
        return self._versions[(project_id, number)] if number else None

    def get(self, project_id: str, number: int) -> KnowledgeVersion | None:
        return self._versions.get((project_id, number))

    def claim(self, version: KnowledgeVersion) -> None:
        if (version.project_id, version.version) in self._versions:
            raise VersionConflict(version.project_id)
        self.put_version(version)

    def release(self, version: KnowledgeVersion) -> None:
        self._versions.pop((version.project_id, version.version), None)

    def put_version(self, version: KnowledgeVersion) -> None:
        self._versions[(version.project_id, version.version)] = version

    def activate(self, version: KnowledgeVersion, replaces: int | None) -> None:
        with self.source_epoch.lock:
            if (
                self._active.get(version.project_id) != replaces
                or (
                    version.source_revision is not None
                    and self.source_revision(version.project_id) != version.source_revision
                )
                or (
                    version.registry_revision is not None
                    and self.registry_revision(version.project_id) != version.registry_revision
                )
                or any(
                    self.registry_guard(version.project_id, key) != revision
                    for key, revision in version.registry_guards.items()
                )
                or any(
                    self.evaluation_guard(version.project_id, key) != revision
                    for key, revision in version.evaluation_guards.items()
                )
                or any(
                    self.document_guard(version.project_id, id) != body
                    for id, body in version.document_guards.items()
                )
                or any(
                    self.rejection_guard(version.project_id, scope, key)
                    for scope, key in version.rejection_guards
                )
            ):
                raise VersionConflict(version.project_id)
            self._active[version.project_id] = version.version
            history = self._activated.setdefault(version.project_id, set())
            history.add(version.version)
            if replaces is not None:
                history.add(replaces)

    def activated_versions(self, project_id: str) -> set[int]:
        with self.source_epoch.lock:
            return set(self._activated.get(project_id, set()))

    def source_revision(self, project_id: str) -> int:
        return self.source_epoch.read(project_id)

    def pointer(self, project_id: str) -> int | None:
        return self._active.get(project_id)

    def list(self, project_id: str) -> builtins.list[KnowledgeVersion]:
        return sorted(
            (v for (p, _), v in self._versions.items() if p == project_id),
            key=lambda v: v.version,
        )

    def latest(self, project_id: str) -> KnowledgeVersion | None:
        return max(
            (v for (p, _), v in self._versions.items() if p == project_id),
            key=lambda v: v.version,
            default=None,
        )


# The origin a translation round publishes its version with (knowledge/translation.py):
# the same knowledge, each item's words in other languages added.
TRANSLATION_ORIGIN = "translate:"
# Most translation versions walked back through: a chain publishes one each round.
TRANSLATIONS_WALKED = 64


def same_knowledge(
    knowledge: KnowledgeRepository,
    project_id: str,
    version: int | None,
    of: int | None = None,
) -> bool:
    """Whether the project's active knowledge is `version`, or reached from it by
    translation versions alone (each made from the one before, origin TRANSLATION_ORIGIN):
    the same definitions, in more languages. A turn or a run on `version` goes on
    over them (a translation chain publishing every ~9 minutes aborted agent turns with
    "지식 버전이 바뀌었습니다"). Any other version on the way is changed knowledge.
    `of`: that version instead of the active one (a result read from it: a graph read on
    a changed version is not accepted because the active one, rolled back since, is a
    translation)."""
    current = knowledge.active(project_id) if of is None else knowledge.get(project_id, of)
    for _ in range(TRANSLATIONS_WALKED):
        if current is None:
            return version is None
        if current.version == version:
            return True
        if not current.origin.startswith(TRANSLATION_ORIGIN) or current.base_version is None:
            return False
        current = knowledge.get(project_id, current.base_version)
    return False


def unchanged(a: KnowledgeSnapshot, b: KnowledgeSnapshot) -> bool:
    """The same knowledge, whenever and by whichever run it was made."""
    ignored = {"version", "created_at", "analysis_runs"}
    return a.model_dump(exclude=ignored) == b.model_dump(exclude=ignored)


def mapping_form(artifacts: ArtifactStore, version: KnowledgeVersion) -> int:
    """The form of the version's Ontop mapping, as published beside it; none: the first."""
    key = f"{version_prefix(version.project_id, version.version)}/{MAPPING_FORMAT_FILE}"
    try:
        return int(json.loads(artifacts.get_json(key))["format"])
    except KeyError:
        return 1


def require_migration_artifacts(artifacts: ArtifactStore, version: KnowledgeVersion) -> None:
    """Migration recovery requires explicit files, never the legacy format fallback."""
    prefix = version_prefix(version.project_id, version.version)
    try:
        snapshot = load_snapshot(artifacts, version)
        artifacts.get_json(version.ontology_key)
        artifacts.get_json(version.mapping_key)
        metadata = json.loads(artifacts.get_json(f"{prefix}/ontop-metadata.json"))
        form = json.loads(artifacts.get_json(f"{prefix}/{MAPPING_FORMAT_FILE}"))
        if metadata != db_metadata(snapshot) or form != {"format": mapping_format(snapshot)}:
            raise ValueError("Ontop artifacts do not match the candidate snapshot")
    except Exception as error:
        raise DecisionRefused(
            "식별자 이관 후보의 필수 파일을 복구한 뒤 다시 준비하세요."
        ) from error


def prepare_snapshot(
    snapshot: KnowledgeSnapshot, previous: KnowledgeSnapshot | None = None
) -> KnowledgeSnapshot:
    """The same derived asset and integrity checks for previews and final publication."""
    required_schema = max(
        snapshot.schema_version,
        2 if snapshot.source_context else 1,
        3 if snapshot.identifier_format == "scoped-v1" else 1,
    )
    snapshot, _ = normalize_references(snapshot)
    # The words naming several metrics defined apart follow from the metrics as they now
    # are, whoever changed them (an analysis, a person's synonym): asked back at question
    # time (query/metric_choice.py).
    # A code that is a project term's word is labelled by that term (term_labels.py).
    snapshot = with_name_collisions(
        settled(derive_concepts(with_term_labels(snapshot)))
    ).model_copy(update={"schema_version": required_schema})
    if snapshot.identifier_format == "scoped-v1":
        tables = {table.id for table in snapshot.tables}
        snapshot = snapshot.model_copy(
            update={
                "table_aliases": {
                    old: new for old, new in snapshot.table_aliases.items() if new in tables
                },
            }
        )
        validate_read(snapshot)
    snapshot = validate_references(snapshot, previous)
    validate_iri_names(snapshot)
    return snapshot


def first_version_open(
    artifacts: ArtifactStore, knowledge: KnowledgeRepository, project_id: str
) -> bool:
    """Whether a project with no active knowledge may write its first version scoped,
    with no migration: no version it holds could still be made active in the legacy form.

    A new project is one with no version, or only versions that are discarded or scoped.
    A discarded version is never made active again (promote_version refuses it), so one
    left by an earlier attempt, of either form, has nothing to migrate. A scoped candidate
    (a first version with a table not read waits as one) is of the same form. A legacy
    candidate waiting could still be promoted under scoped knowledge: it is discarded or
    migrated first.
    """
    return all(
        version.status == "discarded"
        or load_snapshot(artifacts, version).identifier_format == "scoped-v1"
        for version in knowledge.list(project_id)
    )


def publish_version(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    snapshot: KnowledgeSnapshot,
    *,
    origin: str,
    applied: str,
    replaces: int | None,
    candidate: bool = False,
    evidence: provenance.EvidenceLedger | None = None,
    source_revision: int | None = None,
) -> KnowledgeVersion:
    """Write `snapshot` as a new version (JSON, RDF, Ontop metadata) and make it active.

    Every change goes this way, an analysis or a word a user defined, so each version
    is complete and the pointer moves only from the version the change started from.
    A change that leaves the knowledge as it is makes no version: the active one is
    returned, so versions count changes, not publishes.

    `candidate`: written the same way, made from `replaces`, but not made active.
    """
    if any(join.verification is not None for join in snapshot.joins) or any(
        table.proposed_row_identities or any(column.value_decisions for column in table.columns)
        for table in snapshot.tables
    ):
        snapshot = snapshot.model_copy(update={"schema_version": max(4, snapshot.schema_version)})
    if snapshot.schema_version > WRITE_SNAPSHOT_SCHEMA:
        raise NewerKnowledge("새 식별자 형식은 읽기만 지원합니다. 이관 쓰기 배포가 필요합니다.")
    revision = knowledge.source_revision(snapshot.project_id)
    if source_revision is not None and revision != source_revision:
        raise VersionConflict(snapshot.project_id)
    active = knowledge.active(snapshot.project_id)
    if (active.version if active else None) != replaces:
        # Classifying stale output as a candidate must not bypass callers' rebase retry.
        raise VersionConflict(snapshot.project_id)
    if active is not None and active.schema_version > WRITE_SNAPSHOT_SCHEMA:
        raise NewerKnowledge(
            f"지식 v{active.version}은(는) 더 새로운 배포가 쓴 것이라 이 배포는 덮어쓰지 않습니다. "
            "새 배포로 돌아간 뒤에 바꿔 주세요."
        )
    # What concepts are, where they appear and how they relate follows from the rest; each
    # item's words in other languages, from its own as they now are (forms.settled).
    previous = load_snapshot(artifacts, active) if active is not None else None
    if previous is not None and previous.schema_version > WRITE_SNAPSHOT_SCHEMA:
        raise NewerKnowledge("이 지식 버전을 변경하려면 이관 쓰기 배포가 필요합니다.")
    if (
        previous
        and previous.identifier_format == "scoped-v1"
        and snapshot.identifier_format != "scoped-v1"
    ):
        raise NewerKnowledge("새 식별자를 사용하는 지식을 옛 형식으로 덮어쓸 수 없습니다.")
    if snapshot.identifier_format == "scoped-v1" and (
        previous is None or previous.identifier_format != "scoped-v1"
    ):
        first = snapshot.identifier_manifest == FIRST_VERSION_SCOPED
        if first and previous is None:
            # A new project's first knowledge, scoped from the start: nothing to migrate.
            if not first_version_open(artifacts, knowledge, snapshot.project_id):
                raise NewerKnowledge(
                    "옛 식별자 형식의 후보 버전이 남아 있어 새 형식으로 처음 쓸 수 없습니다. "
                    "그 후보를 폐기하거나 이관한 뒤 다시 하세요."
                )
        elif first or not candidate:
            raise NewerKnowledge("식별자 전환은 대응표를 가진 후보 버전으로 먼저 준비하세요.")
        else:
            manifest = IdentifierManifest.model_validate_json(
                artifacts.get_json(snapshot.identifier_manifest)
            )
            if (
                snapshot.identifier_manifest != manifest.key
                or origin != f"identifier-migration:{manifest.id}"
            ):
                raise NewerKnowledge("식별자 후보의 대응표와 발행 작업이 다릅니다.")
            expected = migrated(previous or empty_snapshot(snapshot.project_id), manifest)
            excluded = {"version", "created_at"}
            if expected.model_dump(mode="json", exclude=excluded) != snapshot.model_dump(
                mode="json", exclude=excluded
            ):
                raise NewerKnowledge("식별자 대응표 밖의 변경은 이관 후보에 포함할 수 없습니다.")
    snapshot = prepare_snapshot(snapshot, previous)
    required_schema = snapshot.schema_version
    if applied == "automatic" and previous is not None:
        candidate = candidate or requires_review(previous, snapshot)
    if (
        active is not None
        and previous is not None
        and active.version == replaces
        and unchanged(previous, snapshot)
        and evidence is None
        and snapshot._reference_normalization is None
        # The same knowledge in a mapping of an older form is published again, in this
        # release's: its Ontop path reads the form it writes.
        and mapping_form(artifacts, active) == mapping_format(snapshot)
    ):
        if not candidate:
            after_activation(knowledge, previous, previous)
        return active
    prefix = version_prefix(snapshot.project_id, snapshot.version)
    version = KnowledgeVersion(
        project_id=snapshot.project_id,
        version=snapshot.version,
        created_at=snapshot.created_at,
        origin=origin,
        applied=applied,
        snapshot_key=f"{prefix}/snapshot.json",
        ontology_key=f"{prefix}/ontology.ttl",
        mapping_key=f"{prefix}/mapping.ttl",
        tables=len(snapshot.tables),
        joins=len(snapshot.joins),
        metrics=len(snapshot.metrics),
        valid_metrics=sum(m.status == "valid" for m in snapshot.metrics),
        schema_version=required_schema,
        status="candidate" if candidate else "published",
        base_version=replaces,
        source_revision=revision,
        evidence_key=provenance.key(snapshot.project_id, snapshot.version),
        graph_manifest_key=f"{prefix}/graph-modules.json",
        reference_normalization_key=(
            f"{prefix}/reference-normalization.json" if snapshot._reference_normalization else ""
        ),
    )
    # The number first: another publish of the same number stops here, before any file.
    knowledge.claim(version)
    try:
        if version.reference_normalization_key:
            normalized = ReferenceNormalizationReport.model_validate(
                snapshot._reference_normalization, context=STORED
            )
            artifacts.put_json(version.reference_normalization_key, normalized.model_dump_json())
        inherited = (
            provenance.read(artifacts, snapshot.project_id, replaces)
            if evidence is None and replaces is not None
            else evidence
        )
        manifest = provenance.carry(inherited, snapshot, previous, made=evidence is None)
        if inherited is None and replaces is not None:
            # The old version has no manifest. A reader must reconstruct its decision
            # chain; an automatic publish cannot erase that lineage by caching "empty".
            manifest.complete = False
        elif inherited is None:
            manifest.words = {}  # the first: no document has put a word in it
        artifacts.put_json(
            provenance.key(snapshot.project_id, snapshot.version), manifest.model_dump_json()
        )
        artifacts.put_json(version.snapshot_key, snapshot.model_dump_json())
        graphs = {"ontology": ontology_graph(snapshot), "mapping": mapping_graph(snapshot)}
        artifacts.put_json(version.ontology_key, graphs["ontology"].serialize(format="turtle"))
        artifacts.put_json(version.mapping_key, graphs["mapping"].serialize(format="turtle"))
        previous_graphs = (
            GraphManifest.model_validate_json(artifacts.get_json(active.graph_manifest_key))
            if active is not None and active.graph_manifest_key
            else None
        )
        modules = save_modules(
            artifacts, snapshot.project_id, snapshot.version, graphs, previous_graphs
        )
        artifacts.put_json(version.graph_manifest_key, modules.model_dump_json())
        # Beside the mapping: what Ontop needs to translate without reading the database.
        artifacts.put_json(
            f"{prefix}/ontop-metadata.json", json.dumps(db_metadata(snapshot), ensure_ascii=False)
        )
        # The mapping's form: what a release rolled back to must read (rollback-to checks).
        artifacts.put_json(
            f"{prefix}/{MAPPING_FORMAT_FILE}", json.dumps({"format": mapping_format(snapshot)})
        )
    except Exception:
        # Nothing made active: the number is free again for the next publish.
        knowledge.release(version)
        raise
    if candidate:
        if knowledge.pointer(snapshot.project_id) != replaces:
            # Its immutable files are complete. Keep the record: an operator may have
            # promoted it concurrently, and deleting it could strand an active pointer.
            raise VersionConflict(snapshot.project_id)
    else:
        try:
            knowledge.activate(version, replaces)
        except Exception as error:
            if not (isinstance(error, VersionConflict) or answered(error) or sdk_failed(error)):
                raise
            _settle_activate(knowledge, version, error)
        after_activation(knowledge, previous, snapshot)
    return version


def after_activation(
    knowledge: KnowledgeRepository,
    before: KnowledgeSnapshot | None,
    after: KnowledgeSnapshot,
) -> None:
    """Optional, retryable registry reconciliation after the pointer has committed, or
    after an analysis's metric readings over the active version are written (analysis
    ._after_publish: `before` and `after` that version).

    The callback owns durable retry receipts and checks the current version. A
    failure cannot make a successful knowledge activation look uncommitted.
    """
    reconcile = getattr(knowledge, "after_activation", None)
    if callable(reconcile):
        try:
            reconcile(before, after)
        except Exception:
            log.exception(
                "knowledge.after_activation_failed project=%s version=%s",
                after.project_id,
                after.version,
            )


def _settle_activate(
    knowledge: KnowledgeRepository, version: KnowledgeVersion, error: Exception
) -> None:
    """An activation that answered with an error may have been made all the same (a
    read timed out after the write; a retry refused because the first attempt had
    moved the pointer). The pointer, read again, says: pointing at `version`, it was
    made, and the version is kept (the call succeeds); at another, it was not, and the
    number is released. Unreadable, nothing is released: a version record nothing
    points at is harmless, an active one deleted is the project's knowledge gone."""
    try:
        now = knowledge.pointer(version.project_id)
    except Exception:
        log.exception("knowledge.activate_unsettled: pointer unreadable, version kept")
        raise error from None
    if now == version.version:
        log.warning(
            "knowledge.activate_ambiguous_committed %s",
            json.dumps({"project": version.project_id, "version": version.version}),
        )
        return
    if version.version in knowledge.activated_versions(version.project_id):
        # An operator may already have rolled back a committed activation. Preserve
        # its receipt and version; a retry must not undo that newer decision.
        raise error
    knowledge.release(version)
    raise error


def promote_version(
    artifacts: ArtifactStore,
    knowledge: KnowledgeRepository,
    project_id: str,
    number: int,
    *,
    by: str,
    reason: str,
    evaluations: Sequence[str] = (),
    force: bool = False,
    comparison: dict[str, Any] | None = None,
    identifier_verification: str | None = None,
) -> KnowledgeVersion:
    """Make version `number` active, recorded; the version it replaces stays as it is,
    the point to roll back to (by promoting it again).

    The pointer moves only between a version and the one it was made from, so nothing
    published in between is lost: people's edits applied while a candidate waited are
    in the active version, not in the candidate. The candidate is then republished from
    the active version (knoria_ops.py republish), which replays them over its analysis.
    `force` moves the pointer anyway, dropping those versions' changes, and says so.
    `comparison`: the evaluations it was decided on, of the version it replaces and of
    this one (application.questions.comparison), kept with the decision.
    """
    if not reason.strip():
        raise DecisionRefused("이유를 적어 주세요.")
    target = find_version(knowledge, project_id, number)
    if target is None:
        raise DecisionRefused(f"지식 v{number}이(가) 없습니다.")
    if target.schema_version > WRITE_SNAPSHOT_SCHEMA:
        raise DecisionRefused("이 형식의 승격은 이관 쓰기 배포 이후에 가능합니다.")
    if target.status == "discarded":
        raise DecisionRefused(f"v{number}은(는) 폐기된 버전입니다.")
    active = knowledge.active(project_id)
    if active is not None and active.version == number:
        raise DecisionRefused(f"v{number}은(는) 이미 적용된 버전입니다.")
    activation_revision = knowledge.source_revision(project_id)
    # A legacy target needing derived cleanup is republished below, after the same
    # promotion guards as its original version. Never activate its invalid references
    # or rewrite its immutable files. Executable defects remain a hard refusal.
    target_snapshot = load_snapshot(artifacts, target)
    normalized, normalization = normalize_references(target_snapshot)
    validate_references(normalized)
    previous_snapshot = load_snapshot(artifacts, active) if active else None
    if target.schema_version >= 3:
        # A new project's first version, scoped from the start (publish_version): no
        # manifest, nothing migrated to verify.
        first = (
            previous_snapshot is None
            and target_snapshot.identifier_manifest == FIRST_VERSION_SCOPED
            and not target.origin.startswith("identifier-migration:")
        )
        if first and not first_version_open(artifacts, knowledge, project_id):
            raise DecisionRefused(
                "옛 식별자 형식의 후보 버전이 남아 있습니다. 그 후보를 폐기하거나 이관하세요."
            )
        if not first and (
            target.origin.startswith("identifier-migration:")
            or (
                target_snapshot.identifier_format == "scoped-v1"
                and (
                    previous_snapshot is None or previous_snapshot.identifier_format != "scoped-v1"
                )
            )
        ):
            if identifier_verification is None:
                raise DecisionRefused(
                    "식별자 이관 후보는 대응표와 비교 결과를 확인한 경로로 승격하세요."
                )
            require_migration_artifacts(artifacts, target)
            manifest = IdentifierManifest.model_validate_json(
                artifacts.get_json(target_snapshot.identifier_manifest)
            )
            try:
                manifest.require_current_reference_policy()
            except ValueError as error:
                raise DecisionRefused(
                    "참조 개체 범위 정책을 검증한 새 이관 후보를 준비하세요."
                ) from error
            report = MigrationVerification.model_validate_json(
                artifacts.get_json(identifier_verification),
                context=STORED,
            )
            if (
                report.key != identifier_verification
                or manifest.key != target_snapshot.identifier_manifest
                or not report.passed
                or report.expires_at <= datetime.now(UTC)
                or (
                    report.project_id,
                    report.manifest_id,
                    report.candidate_version,
                    report.base_version,
                    report.source_revision,
                    report.inventory_digest,
                )
                != (
                    project_id,
                    manifest.id,
                    number,
                    active.version if active else 0,
                    activation_revision,
                    manifest.inventory_digest,
                )
            ):
                raise DecisionRefused("식별자 이관 비교 결과의 범위나 기준이 바뀌었습니다.")
            activation_revision = report.source_revision
    for key in evaluations:
        try:
            report = json.loads(artifacts.get_json(key))
        except Exception as error:  # a key mistyped: said, not raised past the operator
            raise DecisionRefused(f"평가 {key}을(를) 읽지 못했습니다: {error}") from error
        if report.get("project_id") != project_id or report.get("knowledge_version") != number:
            raise DecisionRefused(
                f"{key}은(는) v{number}의 평가가 아닙니다 (v{report.get('knowledge_version')})."
            )
    if comparison is not None:
        compared = (comparison["active"]["version"], comparison["candidate"]["version"])
        if compared != (active.version if active else None, number):
            raise DecisionRefused(
                f"비교한 평가는 v{compared[0]}과 v{compared[1]}의 것입니다. "
                f"지금 버전 v{active.version if active else '-'}과 v{number}을(를) 비교해 주세요."
            )
    # A candidate over the version it was made from, or back to the one the active
    # version was made from.
    neighbours = (
        active is None or number == active.base_version or (target.base_version == active.version)
    )
    if not neighbours and not force:
        assert active is not None
        made = f"v{target.base_version}에서" if target.base_version else "기준을 알 수 없이"
        raise StaleCandidate(
            f"v{number}은(는) {made} 만들어졌고 지금은 v{active.version}이 적용되어 있습니다. "
            f"그 사이에 적용된 변경(사람의 수정 포함)이 v{number}에 없습니다. 후보의 분석을 "
            "지금 버전 위에 다시 게시한 뒤(knoria_ops.py republish) 승격하거나, 그 변경을 "
            "버리려면 force로 승격하세요.",
            target.base_version,
            active.version,
        )
    if normalization.changed:
        restored = normalized.model_copy(
            update={
                "version": next_version(knowledge, project_id),
                "created_at": datetime.now(UTC),
            }
        )
        # Carry the requested version's provenance, not the version being replaced.
        # A missing old ledger must remain explicitly incomplete. Supplying it also
        # keeps a restore as a new version when only its derived records differ.
        prior_evidence = provenance.read(artifacts, project_id, number)
        restored_evidence = provenance.carry(prior_evidence, restored)
        if prior_evidence is None:
            restored_evidence.complete = False
        target = publish_version(
            artifacts,
            knowledge,
            restored,
            origin=f"restore:{number}",
            applied="approved",
            replaces=active.version if active else None,
            evidence=restored_evidence,
            source_revision=activation_revision,
        )
    else:
        knowledge.activate(
            target.model_copy(update={"source_revision": activation_revision}),
            active.version if active else None,
        )
    decision = VersionDecision(
        action="promote",
        by=by,
        at=datetime.now(UTC),
        reason=reason,
        evaluations=list(evaluations),
        replaced=active.version if active else None,
        forced=not neighbours,
        comparison=comparison,
        **(
            {
                "requested_version": number,
                "reference_normalization": {
                    "key": target.reference_normalization_key,
                    "counts": {
                        "removed_definition_pairs": len(normalization.removed_definition_pairs),
                        "changed_name_collisions": len(normalization.changed_name_collisions),
                        "archived_metric_proposals": len(normalization.archived_metric_proposals),
                        "archived_declined_definitions": len(
                            normalization.archived_declined_definitions
                        ),
                    },
                },
            }
            if normalization.changed
            else {}
        ),
    )
    # Read again: the graph loader may have written the record since it was listed.
    current = find_version(knowledge, project_id, target.version) or target
    promoted = current.model_copy(
        update={"status": "published", "decisions": [*current.decisions, decision]}
    )
    knowledge.put_version(promoted)
    if not normalization.changed:
        after_activation(knowledge, previous_snapshot, target_snapshot)
    return promoted


def discard_version(
    knowledge: KnowledgeRepository,
    project_id: str,
    number: int,
    *,
    by: str,
    reason: str,
    evaluations: Sequence[str] = (),
    measurement_defect: bool = False,
) -> KnowledgeVersion:
    """Mark candidate `number` discarded, recorded; its files stay, to be looked at.
    `measurement_defect`: discarded because its measurements were wrong, not its answers."""
    if not reason.strip():
        raise DecisionRefused("이유를 적어 주세요.")
    target = find_version(knowledge, project_id, number)
    if target is None:
        raise DecisionRefused(f"지식 v{number}이(가) 없습니다.")
    if target.status != "candidate":
        raise DecisionRefused(f"v{number}은(는) 후보가 아닙니다 ({target.status}).")
    decision = VersionDecision(
        action="discard",
        by=by,
        at=datetime.now(UTC),
        reason=reason,
        evaluations=list(evaluations),
        measurement_defect=measurement_defect,
    )
    discarded = target.model_copy(
        update={"status": "discarded", "decisions": [*target.decisions, decision]}
    )
    knowledge.put_version(discarded)
    return discarded


def version_status(version: KnowledgeVersion, active: KnowledgeVersion | None) -> str:
    """How an operator reads a version: active, candidate, discarded, or published (an
    earlier one, to roll back to)."""
    return "active" if active is not None and active.version == version.version else version.status
