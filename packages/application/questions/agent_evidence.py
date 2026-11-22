"""The document passages a turn's answer rests on, for its result card.

Kept as the document tools return them (kept_from), bounded; when the turn ends, the
ones its final answer cites (cited): those of the documents its composed sections
reference or its words name, else the evidence it read with get_document_evidence.
Which of them a reader is shown is decided when it is read (agent_models.view), by the
reader's document access then.
"""

from typing import Any

from application.questions.agent_models import AgentTurn, DocumentPassage

PASSAGE_TOOLS = frozenset({"search_documents", "get_document_evidence"})
# Bounds on what the turn record keeps (it is one stored item with its transcript): a
# few passages a document, of the documents read latest. Bounded by document, not by
# passage, so a later search's many hits of one document never push out the passages
# of another the answer then cites (about 50 KB at most, beside a transcript of 96 KB).
KEPT_PER_DOCUMENT = 3
KEPT_DOCUMENTS = 16
CITED = 8
PER_DOCUMENT = 3
TEXT = 1000


def _text(value: Any, limit: int = 300) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _index(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _web_url(source: Any) -> str:
    metadata = (source or {}).get("metadata") if isinstance(source, dict) else None
    url = metadata.get("sourceUrl") if isinstance(metadata, dict) else None
    return url[:2000] if isinstance(url, str) and url.startswith(("https://", "http://")) else ""


def _modified(source: Any, uploaded_at: Any) -> str:
    metadata = (source or {}).get("metadata") if isinstance(source, dict) else None
    lastmod = metadata.get("lastmod") if isinstance(metadata, dict) else None
    return _text(lastmod, 40) or _text(uploaded_at, 40)


def _placed(source: Any) -> dict[str, str]:
    if not isinstance(source, dict):
        return {}
    return {
        "collection_id": _text(source.get("collection_id"), 120),
        "path": _text(source.get("path"), 500),
    }


def passages_of(name: str, result: dict[str, Any]) -> list[DocumentPassage]:
    """The passages one document tool's result holds, in its order."""
    if name == "get_document_evidence":
        document = result.get("document") or {}
        location = result.get("location") or {}
        id = document.get("id")
        if not isinstance(id, str) or not isinstance(result.get("text"), str):
            return []
        source = document.get("source")
        return [
            DocumentPassage(
                document_id=id,
                document_name=_text(document.get("name")),
                section=_text(location.get("title")),
                page=_index(location.get("page")),
                segment=_index(location.get("index")),
                last_modified=_modified(source, document.get("uploaded_at")),
                text=result["text"][:TEXT],
                source_url=_web_url(source),
                uri=_text(result.get("uri"), 600),
                via="get_document_evidence",
                **_placed(source),
            )
        ]
    found = []
    for match in result.get("matches") or []:
        if not isinstance(match, dict) or not isinstance(match.get("document_id"), str):
            continue
        evidence = match.get("evidence") if isinstance(match.get("evidence"), dict) else None
        location = match.get("location") if isinstance(match.get("location"), dict) else {}
        source = match.get("source")
        quote = (evidence or {}).get("quote") if evidence else match.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        found.append(
            DocumentPassage(
                document_id=match["document_id"],
                document_name=_text(match.get("document_name") or match.get("name")),
                section=_text(match.get("title") or location.get("title")),
                page=_index(location.get("page")),
                segment=_index(
                    (evidence or {}).get("segment") if evidence else location.get("index")
                ),
                last_modified=_modified(source, None),
                text=quote[:TEXT],
                source_url=_web_url(source),
                uri=_text(match.get("uri"), 600),
                via="search_documents",
                **_placed(source),
            )
        )
    return found


def kept_from(turn: AgentTurn, name: str, result: dict[str, Any]) -> None:
    """Keeps the passages a document tool returned: one a place, the evidence read over a
    search hit of it; of each document its newest KEPT_PER_DOCUMENT (evidence read before
    search hits), of the KEPT_DOCUMENTS documents read latest."""
    if name not in PASSAGE_TOOLS or result.get("tool_error"):
        return
    by_document: dict[str, list[DocumentPassage]] = {}
    for passage in turn.document_evidence:
        by_document.setdefault(passage.document_id, []).append(passage)
    for passage in passages_of(name, result):
        # The document read now is the latest: it moves to the end of the order.
        kept = by_document.pop(passage.document_id, [])
        at = next((i for i, p in enumerate(kept) if p.segment == passage.segment), None)
        if at is None:
            kept.append(passage)
        elif passage.via == "get_document_evidence":
            kept[at] = passage
        while len(kept) > KEPT_PER_DOCUMENT:
            hits = [i for i, p in enumerate(kept) if p.via == "search_documents"]
            kept.pop(hits[0] if hits else 0)
        by_document[passage.document_id] = kept
    latest = list(by_document.values())[-KEPT_DOCUMENTS:]
    turn.document_evidence = [p for passages in latest for p in passages]


def _referenced(turn: AgentTurn) -> set[str]:
    """The documents the composed answer's sections reference, directly or through the
    graph's source nodes."""
    found: set[str] = set()
    for section in turn.answer_sections:
        for reference in section.get("references") or []:
            if not isinstance(reference, dict):
                continue
            if reference.get("kind") == "source" and isinstance(reference.get("document_id"), str):
                found.add(reference["document_id"])
            for source in reference.get("sources") or []:
                if isinstance(source, dict) and isinstance(source.get("document_id"), str):
                    found.add(source["document_id"])
            found.update(d for d in reference.get("documents") or [] if isinstance(d, str))
    return found


def cited(turn: AgentTurn) -> list[DocumentPassage]:
    """The kept passages the turn's final answer cites: of the documents its sections
    reference or its words name; with none, the evidence it read. Evidence read comes
    before search hits; a few a document, CITED in all, each with what is known of its
    document from any of them."""
    passages = turn.document_evidence
    if not passages:
        return []
    named = _referenced(turn) | {
        p.document_id
        for p in passages
        if len(p.document_name) >= 3 and p.document_name in turn.text
    }
    chosen = (
        [p for p in passages if p.document_id in named]
        if named
        else [p for p in passages if p.via == "get_document_evidence"]
    )
    chosen.sort(key=lambda p: p.via != "get_document_evidence")
    known: dict[str, dict[str, Any]] = {}
    for p in passages:
        facts = known.setdefault(p.document_id, {})
        for field in ("document_name", "collection_id", "path", "last_modified", "source_url"):
            if getattr(p, field) and not facts.get(field):
                facts[field] = getattr(p, field)
    shown: list[DocumentPassage] = []
    counts: dict[str, int] = {}
    for p in chosen:
        if counts.get(p.document_id, 0) >= PER_DOCUMENT or len(shown) >= CITED:
            continue
        counts[p.document_id] = counts.get(p.document_id, 0) + 1
        facts = known[p.document_id]
        shown.append(
            p.model_copy(
                update={field: getattr(p, field) or value for field, value in facts.items()}
            )
        )
    return shown
