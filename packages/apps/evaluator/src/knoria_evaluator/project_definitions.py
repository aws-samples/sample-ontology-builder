"""Published project definitions available to a full-project evaluation editor."""

import json
import re
from dataclasses import dataclass
from typing import Any

from application.documents.collection_store import VisibleDocuments
from application.documents.document_store import JsonFiles, load_analysis
from application.documents.source_knowledge import usable_claim_documents
from application.knowledge.expansion_store import ExpansionRepository
from core.documents.model import Document
from core.response_language import ResponseLanguage

# Surface a few relevant pages in the first request. The same tool can page through
# every other document or definition without putting the entire project in one call.
DOCUMENT_PAGE = 20
PREVIEW_DOCUMENTS = 3
PAGE_CHARS = 16000


@dataclass
class ProjectDefinitions:
    documents: VisibleDocuments
    files: JsonFiles
    records: ExpansionRepository
    language: ResponseLanguage

    def _current(self, project: str) -> list[Document]:
        eligible = [
            d
            for d in self.documents.list(project)
            if d.project_id == project
            and d.status == "analyzed"
            and d.analysis_version is not None
            and not d.claims_withheld
        ]
        return usable_claim_documents(self.records, project, eligible)

    def _page(self, project: str, doc: Document, offset: int) -> dict[str, Any]:
        assert doc.analysis_version is not None
        analysis = load_analysis(self.files, project, doc.id, doc.analysis_version)
        if (analysis.project_id, analysis.document_id, analysis.version) != (
            project,
            doc.id,
            doc.analysis_version,
        ):
            raise ValueError("Document analysis does not match the publication")
        selected = [
            s
            for s in analysis.statements
            if s.kind in {"definition", "metric", "rule"} and s.text.strip()
        ]
        entries: list[dict[str, Any]] = []
        size = 0
        for statement in selected[offset:]:
            form = statement.i18n.get(self.language)
            entry: dict[str, Any] = {
                "kind": statement.kind,
                "term": (form.label if form else "") or statement.term,
                "meaning": (form.description if form else "") or statement.text,
                "quote": statement.evidence.quote[:500],
                "citation": (
                    f"document:{doc.id}#analysis-{analysis.version}"
                    f"/segment-{statement.evidence.segment}"
                ),
            }
            if form and form.description and form.description != statement.text:
                entry["source_meaning"] = statement.text
            if statement.formula:
                entry["formula"] = statement.formula
            # Keep a single unusually long statement from exhausting the model input.
            # A clipped definition is explicitly incomplete, so it cannot certify a check.
            for field in ("term", "meaning", "source_meaning", "formula"):
                if field in entry and len(entry[field]) > PAGE_CHARS // 4:
                    entry[field] = entry[field][: PAGE_CHARS // 4]
                    entry["partial"] = True
            amount = len(json.dumps(entry, ensure_ascii=False))
            if entries and amount + size > PAGE_CHARS:
                break
            entries.append(entry)
            size += amount
        next_at = offset + len(entries)
        return {
            "id": doc.id,
            "name": doc.name,
            "statements": entries,
            "next": next_at if next_at < len(selected) else None,
        }

    def read(self, project: str, document_id: str = "", offset: int = 0) -> dict[str, Any]:
        if offset < 0:
            raise ValueError("offset must be non-negative")
        docs = self._current(project)
        if document_id:
            doc = next((d for d in docs if d.id == document_id), None)
            if doc is None:
                raise ValueError("Document is not available in this project")
            result = self._page(project, doc, offset)
            self._still_current(project, [doc])
            return result
        return {
            "documents": [
                {"id": d.id, "name": d.name} for d in docs[offset : offset + DOCUMENT_PAGE]
            ],
            "next": offset + DOCUMENT_PAGE if offset + DOCUMENT_PAGE < len(docs) else None,
        }

    def _still_current(self, project: str, used: list[Document]) -> None:
        # Recheck the same publication-selection and block policy after reading S3.
        versions = {d.id: d.analysis_version for d in self._current(project)}
        if any(versions.get(d.id) != d.analysis_version for d in used):
            raise ValueError("Document publication changed; repeat the request")

    def context(self, project: str, request: str) -> dict[str, Any]:
        docs = self._current(project)
        if not docs:
            return {}
        words = set(re.findall(r"\w+", request.casefold()))

        def relevance(d: Document) -> int:
            return len(words.intersection(re.findall(r"\w+", f"{d.name} {d.summary}".casefold())))

        ranked = sorted(docs, key=relevance, reverse=True)
        preview = [self._page(project, d, 0) for d in ranked[:PREVIEW_DOCUMENTS]]
        self._still_current(project, ranked[:DOCUMENT_PAGE])
        return {
            "documents": [{"id": d.id, "name": d.name} for d in ranked[:DOCUMENT_PAGE]],
            "document_count": len(docs),
            "definitions": preview,
        }
