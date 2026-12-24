"""What the steward works with in one conversation: the knowledge, the documents, the
changes waiting for review and the data, as the tools it calls.

Every tool returns JSON the model reads. A proposal is checked here like any edit: the
waiting change sets it names must still wait, and what would be applied together must
apply to the knowledge, so a proposal the person sees can be applied as it stands.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from application.artifacts import ArtifactStore
from application.documents.document_store import DocumentRepository, load_analysis
from application.knowledge.change_store import ChangeRepository, ChangeSet
from application.knowledge.evidence import sources_in
from core.documents.model import DocumentAnalysis
from core.knowledge.edit import EditError, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.steward import (
    Check,
    LookUp,
    MeasureInput,
    Proposal,
    Question,
    look_up,
)

MAX_DOCUMENTS = 30
MAX_ITEMS = 60


def _analysis_of(analysis: DocumentAnalysis) -> dict[str, Any]:
    """A document's analysis as the steward reads it: what it names and says, without
    the offsets that only place it on the page."""
    names = {e.id: e.name for e in analysis.entities}
    return {
        "summary": analysis.summary,
        "knowledge_version": analysis.knowledge_version,
        "entities": [
            {
                "name": e.name,
                "concept": e.concept,
                "proposed_concept": e.proposed_concept,
                "linked": e.link.by,
                "iri": e.link.iri,
                "attributes": {a.name: a.value for a in e.attributes},
            }
            for e in analysis.entities[:MAX_ITEMS]
        ],
        "relations": [
            {
                "subject": names.get(r.subject, r.subject),
                "predicate": r.predicate,
                "label": r.label,
                "proposed_predicate": r.proposed_predicate,
                "object": names.get(r.object, r.object),
            }
            for r in analysis.relations[:MAX_ITEMS]
        ],
        "statements": [
            {"kind": s.kind, "term": s.term, "text": s.text, "quote": s.evidence.quote}
            for s in analysis.statements[:MAX_ITEMS]
        ],
        "proposed_concepts": [
            p.model_dump(mode="json", exclude={"evidence", "i18n"})
            for p in analysis.class_proposals
        ],
        "proposed_relations": [
            p.model_dump(mode="json", exclude={"evidence", "i18n"})
            for p in analysis.relation_proposals
        ],
    }


def _waiting(change: ChangeSet) -> dict[str, Any]:
    return {
        "id": change.id,
        "title": change.title,
        "origin": change.origin,
        "author": change.author,
        "created_at": change.created_at.isoformat(),
        "base_version": change.base_version,
        "changes": [c.model_dump(mode="json") for c in change.changes],
    }


_PART = "데이터 일부만 볼 수 있는 멤버에게는 문서와 검토 대기 변경을 보여 주지 않습니다."


@dataclass
class Desk:
    project_id: str
    user: str
    snapshot: KnowledgeSnapshot
    changes: ChangeRepository
    documents: DocumentRepository
    artifacts: ArtifactStore
    # Where documents and their analyses are kept.
    files: ArtifactStore
    measurer: Callable[[MeasureInput], Check]
    # Whether the person reads all of the data. A member kept to part of it sees the
    # knowledge as their scope shows it, and not the pending changes and documents,
    # which name and describe every table (as the API refuses them: require_whole_data).
    whole: bool = True
    # What the conversation made this turn, for the person to see.
    checks: list[Check] = field(default_factory=list)
    proposal: Proposal | None = None
    questions: list[Question] = field(default_factory=list)
    # What it was shown of the documents this turn (ChatMessage.read_with): all that the
    # knowledge it starts from says of them, and what it looks up beside that.
    read: set[str] = field(default_factory=set)

    def pending(self) -> dict[str, ChangeSet]:
        """Every change set waiting for review, oldest first; none for a member kept to
        part of the data."""
        if not self.whole:
            return {}
        waiting = sorted(self.changes.pending(self.project_id), key=lambda c: c.created_at)
        return {c.id: c for c in waiting}

    def look_up(self, request: LookUp) -> dict[str, Any]:
        if request.kind == "document":
            return self._document(request.id)
        if request.kind == "change":
            change = self.pending().get(request.id)
            if change is None:
                return {"error": f"기다리는 변경 {request.id}가 없습니다."}
            return self._waiting(change)
        return look_up(self.snapshot, request)

    def _waiting(self, change: ChangeSet) -> dict[str, Any]:
        self.read |= sources_in(change)
        return _waiting(change)

    def _document(self, document_id: str) -> dict[str, Any]:
        if not self.whole:
            return {"error": _PART}
        document = self.documents.get(self.project_id, document_id)
        if document is None:
            return {"error": f"없는 문서 {document_id}"}
        self.read.add(f"document:{document.id}")
        found: dict[str, Any] = {
            "id": document.id,
            "name": document.name,
            "media_type": document.media_type,
            "status": document.status,
            "waiting_changes": [
                c.id for c in self.pending().values() if c.origin == f"document:{document.id}"
            ],
        }
        if document.analysis_version is not None:
            try:
                analysis = load_analysis(
                    self.files, self.project_id, document.id, document.analysis_version
                )
            except Exception as error:  # a missing object reads as the S3 error it is
                found["analysis_error"] = f"{type(error).__name__}: {error}"[:300]
            else:
                found["analysis"] = _analysis_of(analysis)
        return found

    def find_documents(self, query: str = "") -> dict[str, Any]:
        """The documents, newest first, those whose name or summary mentions `query`."""
        if not self.whole:
            return {"error": _PART}
        waiting: dict[str, int] = {}
        for change in self.pending().values():
            waiting[change.origin] = waiting.get(change.origin, 0) + len(change.changes)
        documents = sorted(
            self.documents.list(self.project_id), key=lambda d: d.uploaded_at, reverse=True
        )
        words = query.strip().lower()
        matching = [d for d in documents if not words or words in f"{d.name} {d.summary}".lower()]
        self.read |= {f"document:{d.id}" for d in matching[:MAX_DOCUMENTS]}
        return {
            "documents": [
                {
                    "id": d.id,
                    "name": d.name,
                    "media_type": d.media_type,
                    "status": d.status,
                    "uploaded_at": d.uploaded_at.isoformat(),
                    "summary": d.summary,
                    "concepts": d.concepts,
                    "waiting_changes": waiting.get(f"document:{d.id}", 0),
                }
                for d in matching[:MAX_DOCUMENTS]
            ],
            "total": len(matching),
        }

    def pending_changes(self, origin: str = "") -> dict[str, Any]:
        """What waits for review, from one origin (`document:{id}`, `chat:{id}`) or all."""
        waiting = [c for c in self.pending().values() if not origin or c.origin == origin]
        return {"pending": [self._waiting(c) for c in waiting]}

    def measure(self, request: MeasureInput) -> Check:
        check = self.measurer(request)
        self.checks.append(check)
        return check

    def propose(self, proposal: Proposal) -> dict[str, Any]:
        """Record the proposal if it could be applied as it stands; else say why not."""
        pending = self.pending()
        missing = [i for i in [*proposal.applies, *proposal.replaces] if i not in pending]
        if missing:
            return {"error": f"기다리는 변경이 아닙니다: {', '.join(missing)}"}
        together = [c for i in proposal.applies for c in pending[i].changes]
        try:
            apply_changes(self.snapshot, [*together, *proposal.changes])
        except EditError as error:
            return {"error": str(error)[:2000]}
        self.proposal = proposal
        return {"ok": "제안을 기록했습니다. 사람이 적용하거나 검토로 보내면 들어갑니다."}

    def ask(self, questions: list[Question]) -> dict[str, Any]:
        self.questions = questions
        return {"ok": "질문을 선택지로 보여 줬습니다. 답을 기다리며 이번 차례를 마치세요."}
