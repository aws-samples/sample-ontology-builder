"""Wire the shared graph reader/projector to existing original-store guards."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any, cast
from uuid import uuid4

from adapters.persistence.project_graph import DynamoGraphReader, DynamoGraphRepository
from application.documents.source_knowledge import published
from application.knowledge.expansion_store import Row
from application.knowledge.knowledge_store import KnowledgeVersion
from application.knowledge.project_graph import ProjectGraph
from application.knowledge.project_graph_store import GraphChanged, Guard, InMemoryGraphRepository
from application.projects.document_access import ACCESS_EPOCH, DocumentAccess
from application.realtime import Change
from application.settings import Settings
from core.documents.model import Document
from core.project_graph.projection import document_unit


def attach(app: Any, settings: Settings, *, writable: bool = True) -> None:
    state = app.state
    state.document_access = DocumentAccess(state.projects, state.expansion_records)

    def memory_read(guard: Guard) -> Any:
        project = guard.pk.removeprefix("PROJECT#")
        kind, _, id = guard.sk.partition("#")
        if kind in {"DOCUMENT", "COLLECTION_DOCUMENT"}:
            doc = state.documents._items.get((project, id))
            return doc.model_dump_json(exclude={"extracted"}) if doc else None
        if kind == "KNOWLEDGE":
            return state.knowledge.pointer(project)
        if kind in {"DOC_COLLECTION", "DOC_IMPORT"}:
            records = state.document_collection_records
            items = records.heads if kind == "DOC_COLLECTION" else records.imports
            row = items.get((project, id))
            return row.version if row else None
        if kind == "EXPANSION":
            row = state.expansion_records.get(project, id)
            return row.revision if row else None
        raise ValueError("Unsupported graph input guard")

    @contextmanager
    def memory_locked() -> Iterator[None]:
        # Match the original stores' lock order: epoch before collection/document.
        with ExitStack() as stack:
            locks = [
                state.knowledge.source_epoch.lock,
                state.document_collection_records.source_epoch.lock,
                state.document_collection_records.lock,
                state.documents._lock,
                state.expansion_records._lock,
            ]
            seen = set()
            for lock in locks:
                if id(lock) not in seen:
                    stack.enter_context(lock)
                    seen.add(id(lock))
            yield

    repository = (
        (
            DynamoGraphRepository(settings.table_name)
            if writable
            else DynamoGraphReader(settings.table_name)
        )
        if settings.table_name
        else InMemoryGraphRepository(memory_read, memory_locked)
    )

    def capture(
        document: Document, active: KnowledgeVersion | None, mappings: list[Row]
    ) -> tuple[Guard, ...]:
        project = document.project_id
        pk = f"PROJECT#{project}"
        prefix = "COLLECTION_DOCUMENT" if document.id.startswith("bundle-document-") else "DOCUMENT"
        sk = f"{prefix}#{document.id}"
        if settings.table_name:
            item = (
                cast(DynamoGraphReader, repository)
                .table.get_item(
                    Key={"PK": pk, "SK": sk},
                    ConsistentRead=True,
                )
                .get("Item")
            )
            if not item or item.get("withdrawn"):
                raise GraphChanged("Document was withdrawn")
            raw = item["document"]
            stored = Document.model_validate_json(raw)
        else:
            stored = state.documents.get(project, document.id)
            if stored is None:
                raise GraphChanged("Document was withdrawn")
            raw = stored.model_dump_json(exclude={"extracted"})
        publication = published(stored)
        effective = (
            stored.model_copy(
                update={
                    **publication.model_dump(),
                    "sha256": publication.sha256,
                    "file_version": publication.file_version,
                }
            )
            if stored.previous_publication and publication
            else stored
        )
        if (
            publication is None
            or publication.analysis_version != document.analysis_version
            or publication.content_version != document.content_version
            or document_unit(stored) != document_unit(document)
            or effective.sha256 != document.sha256
            or effective.file_version != document.file_version
            or effective.source != document.source
            or effective.name != document.name
        ):
            raise GraphChanged("Document publication changed")
        guards = [
            Guard(pk, sk, "document", raw),
            Guard(
                pk,
                "KNOWLEDGE#active",
                "version",
                active.version if active else None,
                absent=active is None,
            ),
            Guard(pk, f"EXPANSION#SOURCE_BLOCK#{document.id}", "revision", None, absent=True),
            Guard(
                pk,
                f"EXPANSION#SOURCE_UNIT_BLOCK#{document_unit(document)}",
                "revision",
                None,
                absent=True,
            ),
        ]
        if document.source:
            collection = state.document_collection_records.get(
                project, document.source.collection_id
            )
            if not collection or not state.source_knowledge.visible(stored):
                raise GraphChanged("Source collection is unavailable")
            guards.append(
                Guard(pk, f"DOC_COLLECTION#{collection.id}", "revision", collection.version)
            )
            if collection.pending_import:
                imported = state.document_collection_records.get_import(
                    project, collection.pending_import
                )
                guards.append(
                    Guard(
                        pk,
                        f"DOC_IMPORT#{collection.pending_import}",
                        "revision",
                        imported.version if imported else None,
                        absent=imported is None,
                    )
                )
        guards.extend(
            Guard(pk, f"EXPANSION#{row.key}", "revision", row.revision) for row in mappings
        )
        return tuple(guards)

    state.project_graph = ProjectGraph(
        repository=repository,
        source_store=state.source_knowledge,
        visible_documents=state.document_reads,
        artifacts=state.artifacts,
        knowledge=state.knowledge,
        records=state.expansion_records,
        changes=getattr(state, "knowledge_changes", None),
        access=state.document_access,
        capture=capture,
        context=getattr(state, "source_context_records", None),
    )
    runtime = getattr(state, "realtime", None)
    local = runtime.local if runtime is not None else None
    if local is not None:

        def grant_revision(project: str) -> int:
            row = state.expansion_records.get(project, ACCESS_EPOCH)
            return row.revision if row else 0

        local.service.authority.grant_revision = grant_revision
        state.document_access.on_changed = lambda project: local.emit(
            Change(id=uuid4().hex, project_id=project, kind="access")
        )
        state.project_graph.on_published = lambda project: local.emit(
            Change(id=uuid4().hex, project_id=project, kind="knowledge")
        )
    if writable:
        state.source_knowledge.project_projection = lambda document, analysis, segments: (
            state.project_graph.refresh(
                document.project_id,
                document_ids=[document.id],
                published_input=(document, analysis, segments),
            )
        )
