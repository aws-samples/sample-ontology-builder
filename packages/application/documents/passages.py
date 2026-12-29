"""Definitions read in the whole passage of their document they stand in, from the text its
analysis was made on (core.documents.passages): what their calculations are read from, their
quotes a sentence of it. Found when they are read, and never kept with them."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from application.artifacts import ArtifactNotFound
from application.documents.document_store import JsonFiles, load_analysis, load_segment
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Segment
from core.documents.passages import own_passage, said_before
from core.knowledge.document_definitions import QUOTED, DocumentDefinition

_AT_ONCE = 8


class Documents(Protocol):
    def get(self, project_id: str, document_id: str) -> Document | None: ...


class Passages:
    def __init__(self, files: JsonFiles, documents: Documents, project_id: str) -> None:
        self._files, self._documents, self._project = files, documents, project_id
        self._analyses: dict[str, DocumentAnalysis | None] = {}
        # The statements of each document by what a definition keeps of their quotes.
        self._quoted: dict[str, dict[str, list[DocumentStatement]]] = {}
        self._segments: dict[tuple[str, int], Segment | None] = {}

    def analysis(self, document_id: str) -> DocumentAnalysis | None:
        """A document's published analysis; None of one gone or not analysed."""
        if document_id not in self._analyses:
            self._analyses[document_id] = self._load(document_id)
        return self._analyses[document_id]

    def place(self, definitions: Iterable[DocumentDefinition]) -> bool:
        """Each statement of each definition given its passage, "" where it is none's; whether
        one was not yet."""
        new = [p for d in definitions for p in d.parts if p._passage is None]
        with ThreadPoolExecutor(_AT_ONCE) as pool:
            list(pool.map(self._index, {p.document_id for p in new} - self._quoted.keys()))
        stating = [(p, s) for p in new for q in p.quotes for s in self._quoted[p.document_id][q]]
        self._read({(p.document_id, s.evidence.segment) for p, s in stating})
        for p in new:
            p._passage = ""
        for p, s in stating:
            analysis = self.analysis(p.document_id)
            if analysis is not None and not p._passage:
                segment = self._segments[p.document_id, s.evidence.segment]
                read = p.structure or {}
                column = "" if read.get("aggregation") else read.get("column") or ""
                p._passage = own_passage(p.word, s, analysis.statements, segment, column)
        return bool(new)

    def before(self, document_id: str, statements: Sequence[DocumentStatement]) -> dict[str, str]:
        """By the id of each statement of a document, what its paragraph says before it."""
        self._read({(document_id, s.evidence.segment) for s in statements})
        each = [(s, self._segments[document_id, s.evidence.segment]) for s in statements]
        return {s.id: said_before(on, s.evidence.start) for s, on in each if on is not None}

    def _read(self, places: set[tuple[str, int]]) -> None:
        if left := places - self._segments.keys():
            with ThreadPoolExecutor(_AT_ONCE) as pool:
                self._segments |= pool.map(lambda one: (one, self._segment(*one)), left)

    def _index(self, document_id: str) -> None:
        analysis = self.analysis(document_id)
        by_quote: dict[str, list[DocumentStatement]] = defaultdict(list)
        for s in analysis.statements if analysis is not None else ():
            by_quote[s.evidence.quote[:QUOTED]].append(s)
        self._quoted[document_id] = by_quote

    def _load(self, document_id: str) -> DocumentAnalysis | None:
        document = self._documents.get(self._project, document_id)
        if document is None or document.analysis_version is None:
            return None
        try:
            return load_analysis(self._files, self._project, document_id, document.analysis_version)
        except ArtifactNotFound:
            return None

    def _segment(self, document_id: str, index: int) -> Segment | None:
        analysis = self.analysis(document_id)
        if analysis is None:
            return None
        try:
            return load_segment(
                self._files, self._project, document_id, index, analysis.content_version
            )
        except ArtifactNotFound:
            return None
