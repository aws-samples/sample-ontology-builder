"""The same observation registry for documents, source analysis, conversations and assets."""

from application.documents.proposal_review import change_for
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.identifier_store import IdentifierRepository
from core.documents.collection_knowledge import proposal_groups
from core.knowledge.edit import ConceptAdd, MetricAdd, MetricDefinition
from core.knowledge.proposal_identity import source_family


class ExpansionIntake:
    def __init__(
        self,
        registry: ExpansionRegistry,
        mode: str = "observe",
        identifiers: IdentifierRepository | None = None,
    ) -> None:
        self.registry, self.mode, self.identifiers = registry, mode, identifiers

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
                            candidate = self.registry.observe(
                                project,
                                change,
                                **context,
                                locator=f"{locator}:{group['id']}:{option['id']}",
                                references=option["evidence"],
                                original=item.model_dump(mode="json"),
                            )
                            candidate_ids.append(candidate.id)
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
        return list(dict.fromkeys(candidate_ids))

    def analysis(self, snapshot, run_id, source_id):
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
        ]
        for metric in snapshot.metrics:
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
        return [
            self.registry.observe(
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
            ).id
            for locator, change, scope in changes
        ]

    def conversation(self, project, chat_id, proposal, version, user, event_id):
        return [
            self.registry.observe(
                project,
                change,
                source_kind="conversation",
                source_id=chat_id,
                content_version=str(version),
                locator=f"change:{index}",
                extractor="knowledge-chat",
                run_id=f"chat:{chat_id}:{event_id}",
                knowledge_version=version,
                original={"by": user, "change": change.model_dump(mode="json")},
            ).id
            for index, change in enumerate(proposal)
        ]
