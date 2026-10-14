"""Read the references a migration must preserve, including immutable original analyses."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from application.analysis.analysis_store import AnalysisRepository
from application.artifacts import ArtifactStore
from application.documents.document_store import DocumentFiles, DocumentRepository, load_analysis
from application.knowledge.change_store import ChangeRepository
from application.knowledge.evaluation_store import EvaluationRepository
from application.knowledge.identifier_manifest import MigrationNotice
from application.knowledge.identifier_migration import ReferenceInventory
from application.knowledge.knowledge_store import _unknown
from application.projects.source_context_objects import load_revisions
from application.projects.source_store import SourceRepository
from application.questions.verified_store import VerifiedRepository
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint


@dataclass
class IdentifierInventory:
    artifacts: ArtifactStore
    documents: DocumentRepository
    files: DocumentFiles
    changes: ChangeRepository
    evaluations: EvaluationRepository
    verified: VerifiedRepository
    sources: SourceRepository
    analyses: AnalysisRepository | None = None

    def source_names(self, project: str) -> dict[str, str]:
        return {source.id: source.name for source in self.sources.list(project)}

    def __call__(self, project: str, snapshot: KnowledgeSnapshot) -> ReferenceInventory:
        if snapshot.project_id != project:
            raise ValueError("Inventory project does not match the knowledge")
        records: dict[str, list[dict]] = {}
        notices = [
            MigrationNotice(
                kind="unknown_schema",
                target=path,
                severity="block",
                reason="A newer reader must review this unknown reference field.",
            )
            for path in sorted(set(_unknown(snapshot)))
        ]
        if self.analyses is not None:
            running = [
                run
                for source in self.sources.list(project)
                for run in self.analyses.list(project, source.id)
                if run.status == "running"
            ]
            records["running_analyses"] = [
                {"id": run.id, "source": run.source_id} for run in running
            ]
            notices.extend(
                MigrationNotice(
                    kind="analysis_running",
                    target=run.id,
                    severity="block",
                    reason="Finish source analysis before preparing or promoting identifiers.",
                )
                for run in running
            )
        history = []
        cursor = None
        while True:
            page, cursor = self.changes.history(project, 100, cursor)
            history.extend(
                {
                    "id": change.id,
                    "status": change.status,
                    "base_version": change.base_version,
                    "applied_version": change.applied_version,
                    "digest": fingerprint(change.model_dump(mode="json")),
                }
                for change in page
            )
            if cursor is None:
                break
        records["change_sets"] = sorted(history, key=lambda item: item["id"])
        records["source_context"] = [
            {
                "source_id": revision.source_id,
                "revision": revision.id,
                "digest": fingerprint(revision.model_dump(mode="json")),
            }
            for revision in sorted(
                load_revisions(self.artifacts, snapshot), key=lambda item: item.source_id
            )
        ]
        records["reference_cases"] = [
            {
                "id": case.id,
                "revision": case.revision,
                "digest": fingerprint(case.model_dump(mode="json")),
            }
            for case in sorted(self.evaluations.cases(project), key=lambda item: item.id)
        ]
        records["verified_queries"] = [
            {
                "id": query.id,
                "knowledge_version": query.knowledge_version,
                "tables": query.tables,
                "digest": fingerprint(query.model_dump(mode="json")),
            }
            for query in sorted(self.verified.list(project), key=lambda item: item.id)
        ]
        records["sources"] = []
        for source in sorted(self.sources.list(project), key=lambda item: item.id):
            records["sources"].append(
                {
                    "id": source.id,
                    "status": source.status,
                    # Config is hashed locally, never included in the review artifact.
                    "digest": fingerprint(source.model_dump(mode="json")),
                }
            )
            if source.status == "importing":
                notices.append(
                    MigrationNotice(
                        kind="source_busy",
                        target=source.id,
                        severity="block",
                        reason="Finish the active source import before preparing the migration.",
                    )
                )

        def document_record(document):
            if document.status == "processing":
                return {
                    "id": document.id,
                    "status": document.status,
                    "analysis_version": document.analysis_version,
                }, [
                    MigrationNotice(
                        kind="document_busy",
                        target=document.id,
                        severity="block",
                        reason="Finish document analysis before preparing the migration.",
                    )
                ]
            record = {
                "id": document.id,
                "status": document.status,
                "analysis_version": document.analysis_version,
                "file_version": document.file_version,
            }
            if document.analysis_version is None:
                return record, []
            try:
                analysis = load_analysis(
                    self.files, project, document.id, document.analysis_version
                )
            except Exception:
                return record, [
                    MigrationNotice(
                        kind="analysis_unreadable",
                        target=document.id,
                        severity="block",
                        reason="Analysis could not be read; references are not inventoried.",
                    )
                ]
            record["digest"] = fingerprint(analysis.model_dump(mode="json"))
            record["knowledge_version"] = analysis.knowledge_version
            record["entities"] = [
                {
                    "id": entity.id,
                    "concept": entity.concept,
                    "iri": entity.link.iri,
                    "candidates": entity.link.candidates,
                    "by": entity.link.by,
                }
                for entity in analysis.entities
            ]
            legacy = sum(
                bool(
                    entity.link.iri and entity.link.iri.startswith(f"urn:knoria:{project}:entity/")
                )
                for entity in analysis.entities
            )
            return record, [
                MigrationNotice(
                    kind="legacy_entity_reanalysis",
                    target=document.id,
                    reason=(
                        f"{legacy} entity references keep their original namespace; "
                        "reanalyse to resolve them in the new scopes."
                    ),
                )
            ] if legacy else []

        documents = sorted(self.documents.list(project), key=lambda item: item.id)
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(document_record, documents))
        records["documents"] = [record for record, _ in rows]
        notices.extend(notice for _, notes in rows for notice in notes)
        return ReferenceInventory(records=records, notices=notices)
