"""The same observation registry for documents, source analysis, conversations and assets."""

import json
import logging
from collections import OrderedDict
from functools import wraps
from threading import RLock

from application.documents.proposal_review import change_for
from application.knowledge.expansion_basis import matches_current, review_basis
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.identifier_store import IdentifierRepository
from application.knowledge.knowledge_store import KnowledgeRepository, load_snapshot
from core.documents.collection_knowledge import proposal_groups
from core.knowledge.edit import ConceptAdd, MetricAdd, MetricDefinition, RelationTypeAdd, TermAdd
from core.knowledge.identifier_references import remap_references
from core.knowledge.proposal_identity import fingerprint, source_family

log = logging.getLogger(__name__)


def observe_document(intake, document, analysis):
    try:
        return intake.document(document, analysis)
    except Exception as error:
        if getattr(intake, "mode", "observe") == "review":
            raise
        log.warning(
            "expansion.observe_pending",
            extra={
                "project": document.project_id,
                "document": document.id,
                "error_type": type(error).__name__,
            },
        )
        return []


def observing(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as error:
            if self.mode == "review":
                raise
            log.warning(
                "expansion.observe_pending",
                extra={
                    "entry": method.__name__,
                    "error_type": type(error).__name__,
                    "project": getattr(
                        args[0], "project_id", args[0] if isinstance(args[0], str) else ""
                    ),
                    "document": getattr(args[0], "id", ""),
                },
            )
            return []

    return run


class ExpansionIntake:
    @staticmethod
    def reviewable(changes) -> bool:
        return bool(changes) and all(
            isinstance(change, TermAdd | ConceptAdd | MetricAdd | RelationTypeAdd)
            for change in changes
        )

    def __init__(
        self,
        registry: ExpansionRegistry,
        mode: str = "observe",
        identifiers: IdentifierRepository | None = None,
        knowledge: KnowledgeRepository | None = None,
    ) -> None:
        self.registry, self.mode, self.identifiers = registry, mode, identifiers
        self.knowledge = knowledge
        self._inputs = OrderedDict()
        self._input_lock = RLock()

    def _input_scope(self, project, version):
        with self._input_lock:
            key = (project, version)
            if key not in self._inputs:
                self._inputs[key] = self._load_input(project, version)
                while len(self._inputs) > 16:
                    self._inputs.popitem(last=False)
            self._inputs.move_to_end(key)
            return self._inputs[key]

    def _load_input(self, project, version):
        assert self.knowledge is not None and self.identifiers is not None
        stored = self.knowledge.get(project, version)
        if stored is None:
            raise ValueError("The observation's input knowledge version is unavailable")
        snapshot = load_snapshot(self.registry.artifacts, stored)
        if snapshot.identifier_format != "legacy":
            return snapshot, {}
        mapping = {
            table.id: self.identifiers.table(
                project,
                table.source_id,
                table.database,
                table.name,
            ).id
            for table in snapshot.tables
        }
        return snapshot, mapping

    def _canonical(self, project, version, change):
        if not version or self.knowledge is None or self.identifiers is None:
            return change
        from core.knowledge.identifier_references import current_change, remap_references

        snapshot, mapping = self._input_scope(project, version)
        return remap_references(current_change(snapshot, change), mapping)

    def _current_snapshot(self, project):
        if self.knowledge is None or self.identifiers is None:
            return None
        active = self.knowledge.active(project)
        if active is None:
            return None
        snapshot, mapping = self._input_scope(project, active.version)
        return remap_references(snapshot, mapping)

    def _registered(self, candidate, change, current):
        if current is not None and not candidate.decision_id and matches_current(change, current):
            return self.registry.known(
                candidate.project_id,
                candidate.id,
                current.version,
                review_basis(change, current),
                self.knowledge.source_revision(candidate.project_id) if self.knowledge else 0,
            )
        return candidate

    def document(self, document, analysis):
        project = document.project_id
        version = document.file_version or document.sha256 or f"analysis:{analysis.version}"
        extractor = f"{analysis.model}:{analysis.prompt_version}"
        run = f"document:{document.id}:analysis:{analysis.version}"
        origin = f"document:{document.id}"
        context = {
            "source_kind": "document",
            "source_id": document.id,
            "content_version": version,
            "extractor": extractor,
            "run_id": run,
            "knowledge_version": analysis.knowledge_version or 0,
            "original_family": source_family(document.sha256),
        }
        current = self._current_snapshot(project)
        basis_version = current.version if current else 0
        receipt_key = f"DOCUMENT_REGISTERED#{document.id}#{analysis.version}"
        digest = fingerprint(
            [
                context,
                document.uploaded_by,
                analysis.created_at.isoformat(),
                analysis.model_dump(
                    mode="json",
                    include={
                        "statements",
                        "class_proposals",
                        "relation_proposals",
                        "entities",
                    },
                ),
            ]
        )
        receipt = self.registry.records.get(project, receipt_key)
        if receipt:
            if receipt.data["digest"] != digest:
                raise ValueError("The registered analysis version has different content")
            if receipt.data["knowledge_version"] == basis_version:
                return json.loads(self.registry.artifacts.get_json(receipt.data["candidates"]))
        candidate_ids = []
        for field in ("statements", "class_proposals", "relation_proposals"):
            for index, item in enumerate(getattr(analysis, field)):
                single = analysis.model_copy(
                    update={
                        "statements": [],
                        "class_proposals": [],
                        "relation_proposals": [],
                        field: [item],
                    }
                )
                locator = f"{field}:{getattr(item, 'id', index)}"
                groups = proposal_groups([(document, single)])
                if not groups:
                    evidence = getattr(item, "citations", []) or [getattr(item, "evidence", None)]
                    refs = [
                        f"document:{document.id}#analysis-{analysis.version}/segment-{entry.segment}"
                        for entry in evidence
                        if entry is not None
                    ]
                    self.registry.observe_raw(
                        project,
                        **context,
                        locator=locator,
                        kind=getattr(item, "kind", field),
                        target=getattr(item, "term", ""),
                        payload=item.model_dump(mode="json"),
                        references=refs,
                        created_at=analysis.created_at,
                    )
                    continue
                for group in groups:
                    for option in group["alternatives"]:
                        change, _ = change_for(
                            group["kind"],
                            option["value"],
                            None,
                            origin,
                            document.uploaded_by,
                            analysis.created_at,
                            option["evidence"],
                        )
                        if change is not None:
                            canonical = self._canonical(project, analysis.knowledge_version, change)
                            candidate = self.registry.observe(
                                project,
                                canonical,
                                **context,
                                locator=f"{locator}:{group['id']}:{option['id']}",
                                references=option["evidence"],
                                original=item.model_dump(mode="json"),
                                review_basis=review_basis(canonical, current)
                                if current is not None
                                else None,
                            )
                            candidate_ids.append(self._registered(candidate, canonical, current).id)
        for entity in analysis.entities:
            self.registry.observe_raw(
                project,
                **context,
                locator=f"entity:{entity.id}",
                kind="entity",
                target=entity.concept,
                payload=entity.model_dump(mode="json"),
                references=[
                    f"document:{document.id}#analysis-{analysis.version}/segment-{mention.segment}"
                    for mention in entity.mentions
                ],
                created_at=analysis.created_at,
            )
        result = list(dict.fromkeys(candidate_ids))
        pointer = self.registry.artifact(project, result)
        try:
            self.registry.records.transact(
                project,
                {receipt_key: receipt.revision if receipt else None},
                {
                    receipt_key: {
                        "digest": digest,
                        "knowledge_version": basis_version,
                        "candidates": pointer,
                    }
                },
            )
        except Exception:
            recorded = self.registry.records.get(project, receipt_key)
            if recorded is None or recorded.data["digest"] != digest:
                raise
        return result

    @observing
    def analysis(self, snapshot, run_id, source_id):
        current = self._current_snapshot(snapshot.project_id)
        if snapshot.identifier_format == "legacy" and self.identifiers is not None:
            from core.knowledge.identifier_references import remap_references

            mapping = {
                table.id: self.identifiers.table(
                    snapshot.project_id,
                    table.source_id,
                    table.database,
                    table.name,
                ).id
                for table in snapshot.tables
            }
            snapshot = remap_references(snapshot, mapping)
        changes = [
            (
                f"concept:{concept.name}",
                ConceptAdd(
                    name=concept.name,
                    label=concept.label,
                    description=concept.description,
                    synonyms=concept.synonyms,
                    source=f"analysis:{run_id}",
                ),
                {},
            )
            for concept in snapshot.concepts
            if not concept.source.startswith(("document:", "collection:", "asset:"))
            and any(
                snapshot.table(binding.table).source_id == source_id for binding in concept.bindings
            )
        ]
        for metric in snapshot.metrics:
            metric = metric.proposed or metric
            table = snapshot.table(metric.table)
            if table.source_id != source_id:
                continue
            changes.append(
                (
                    f"metric:{metric.id}",
                    MetricAdd(
                        table=metric.table,
                        name=metric.name,
                        definition=MetricDefinition.model_validate(
                            metric.model_dump(
                                include={
                                    "label",
                                    "description",
                                    "synonyms",
                                    "aggregation",
                                    "target_column",
                                    "filters",
                                    "time_column",
                                    "divide_by",
                                }
                            )
                        ),
                    ),
                    {"table": metric.table},
                )
            )
        registered = []
        for locator, change, scope in changes:
            candidate = self.registry.observe(
                snapshot.project_id,
                change,
                source_kind="analysis",
                source_id=source_id,
                content_version=str(snapshot.version),
                locator=locator,
                extractor="structured-analysis",
                run_id=run_id,
                knowledge_version=snapshot.version,
                scope=scope,
                original=change.model_dump(mode="json"),
                review_basis=review_basis(change, current) if current is not None else None,
            )
            registered.append(self._registered(candidate, change, current).id)
        return registered

    @observing
    def conversation(self, project, chat_id, proposal, version, user, event_id, *, legacy=False):
        if legacy or not self.reviewable(proposal):
            self.registry.observe_raw(
                project,
                source_kind="conversation",
                source_id=chat_id,
                content_version=str(version),
                locator="proposal",
                extractor="knowledge-chat",
                run_id=f"chat:{chat_id}:{event_id}",
                knowledge_version=version,
                kind="edit",
                target="proposal",
                payload={
                    "by": user,
                    "changes": [change.model_dump(mode="json") for change in proposal],
                },
                references=[],
            )
            return []
        current = self._current_snapshot(project)
        canonical = [self._canonical(project, version, change) for change in proposal]
        registered = []
        for index, change in enumerate(canonical):
            candidate = self.registry.observe(
                project,
                change,
                source_kind="conversation",
                source_id=chat_id,
                content_version=str(version),
                locator=f"change:{index}",
                extractor="knowledge-chat",
                run_id=f"chat:{chat_id}:{event_id}",
                knowledge_version=version,
                original={"by": user, "change": proposal[index].model_dump(mode="json")},
                review_basis=review_basis(change, current) if current is not None else None,
            )
            registered.append(self._registered(candidate, change, current).id)
        return registered
