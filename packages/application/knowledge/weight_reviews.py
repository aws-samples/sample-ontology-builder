"""What a project's owner decided a subject repeated in a group weighs in a document's
average there: once, or at each link.

A decision is about a word of a document, not about one reading of it: a row of its own
(DECIDED), by the document and the word, beside the definitions the document's analyses
register. Whatever writes those (an analysis run again, a translation, a release that knows
nothing of decisions) leaves it as it is, and whether it still holds is found where it is
read, against the definition and the knowledge as they are then (calculation_review.decides:
the same average, the same grouping, words the document still says). It is never part of a
definition's payload, so an extraction can neither author one nor drop one.

A card shows what stands now, or what was decided before the document's words or the tables
and keys it is grouped by changed, to be decided again. A decision withdrawn leaves its row
and its marker: a card opened before it is refused. Each change is kept (its audit row).
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository, Row
from core.documents.model import Document
from core.knowledge.document_definitions import DocumentDefinition, ReviewedWeight
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.calculation_review import (
    decides,
    grouping,
    published_copy,
    same_grouping,
    weighed,
    wordings,
)
from core.query.document_held import document_id

if TYPE_CHECKING:
    from application.knowledge.document_definitions import Usable

Choice = Literal["once", "each", "clear"]
# The decisions, by document and word; the record of each change of them.
DECIDED = "DOCUMENT_WEIGHT#"
CHANGED = "DOCUMENT_WEIGHT_CHANGE#"
# The wordings of one word a decision is remembered by, the last ones.
_MOST_WORDINGS = 12


def _key(document: str, word: str) -> str:
    return f"{DECIDED}{document}#{document_id(document, word)}"


def _decision(row: Row | None) -> ReviewedWeight | None:
    """What a row says was decided: nothing, where it was withdrawn or a release that writes
    it otherwise did."""
    try:
        return ReviewedWeight.model_validate(row.data["decision"]) if row else None
    except KeyError, ValueError:
        return None


def decided(records: ExpansionRepository, project: str) -> list[DocumentDefinition]:
    """The project's decisions as a question's definitions are listed with them
    (document_definitions.for_questions): each names the document's word it is about."""
    found = []
    after = ""
    while True:
        rows, following = records.page(project, DECIDED, 100, after)
        for row in rows:
            word, document = row.data.get("word"), row.data.get("document")
            if (choice := _decision(row)) is None or not word or not document:
                continue
            about = DocumentDefinition(word=word, meaning="", document_id=document)
            about._decided = choice
            found.append(about)
        if following is None:
            return found
        after = following


def offer(
    records: ExpansionRepository,
    view: KnowledgeSnapshot,
    d: DocumentDefinition,
    *,
    published: bool = False,
) -> dict[str, str]:
    """What the owner may decide of `d`, for its card: the candidate, a token of all the
    decision is made on, and the policy that stands (`current`) or did before the document's
    words or the grouping changed (`previous`); nothing where the grouping cannot be
    decided."""
    option = grouping(view, d)
    if not option or not option[0] or not d.candidate_id or not d.citations:
        return {}
    if published and not published_copy(view, d):
        return {}
    route, subject, group = option
    row = records.get(view.project_id, _key(d.document_id, d.word))
    saved = _decision(row)
    said = [route.model_dump(mode="json"), subject, group, sorted(wordings(d)), published]
    token = fingerprint([*said, row.data.get("change") if row else None])
    found = {"candidate": d.candidate_id, "token": token, "current": ""}
    if saved:
        found["current" if decides(view, d, saved) else "previous"] = saved.policy
    return found


def decide(
    records: ExpansionRepository,
    view: KnowledgeSnapshot,
    document: Document,
    candidate_id: str,
    token: str,
    choice: Choice,
    actor: str,
    *,
    usable: Usable,
) -> None:
    """Keep the owner's choice for the card `token` was offered with, or refuse it
    (ExpansionConflict) where anything it was made on has changed since."""
    from application.knowledge.document_definitions import _UNDECIDED, _pending_key, pending
    from core.knowledge.document_definitions import for_questions, read_unread
    from core.query.document_pairs import computes, linked_average

    project = view.project_id
    if (
        document.project_id != project
        or not actor
        or not document.analysis_version
        or document.status != "analyzed"
        or document.id not in usable(project, [document.id])
    ):
        raise ExpansionConflict("Document changed")
    row = records.get(project, _pending_key(document.id, candidate_id))
    candidate = records.get(project, "CANDIDATE#" + candidate_id)
    if not row or not candidate or candidate.data.get("status") not in {"open", "adopted"}:
        raise ExpansionConflict("Definition changed")
    case = records.get(project, "CASE#" + candidate.data["case_id"])
    published = candidate.data.get("status") == "adopted"
    if not case or case.data.get("state") not in ({"resolved"} if published else _UNDECIDED):
        raise ExpansionConflict("Case changed")
    d = DocumentDefinition.model_validate(row.data["definition"])
    prefix = f"document:{document.id}#analysis-{document.analysis_version}/"
    if (
        d.document_id != document.id
        or d.candidate_id != candidate_id
        or d.case_id != candidate.data["case_id"]
        or not d.citations
        or not all(c.startswith(prefix) for c in d.citations)
    ):
        raise ExpansionConflict("Evidence changed")
    key = _key(document.id, d.word)
    kept = records.get(project, key)
    option = grouping(view, d)
    if (
        not option
        or not option[0]
        or not token
        or offer(records, view, d, published=published).get("token") != token
    ):
        raise ExpansionConflict("Review changed")
    before = _decision(kept)
    after: ReviewedWeight | None = None
    if choice == "clear":
        if before is None:
            raise ExpansionConflict("Nothing to withdraw")
    else:
        # Confirmed again in other words, it is held to those said before too.
        same = (
            before is not None
            and before.policy == choice
            and same_grouping(before.route, option[0])
        )
        said = [*(before.wordings if before and same else []), *wordings(d)]
        after = ReviewedWeight(
            route=option[0],
            policy=choice,
            wordings=list(dict.fromkeys(said[::-1]))[:_MOST_WORDINGS][::-1],
        )
        # Compile the chosen grouping on what a question reads before it is kept.
        related = for_questions(view, read_unread(view, pending(records, project, usable=usable)))
        average = linked_average(view, weighed(view, d, after), related)
        if average is None or not computes(view, average):
            raise ExpansionConflict("The reviewed calculation no longer compiles")
    stamp = uuid4().hex
    at = datetime.now(UTC).isoformat()
    decision = after.model_dump(mode="json") if after else None
    body: dict[str, Any] = {
        "document": document.id,
        "word": d.word,
        "decision": decision,
        "change": stamp,
        "by": actor,
        "at": at,
    }
    event = {
        "by": actor,
        "at": at,
        "document": document.id,
        "word": d.word,
        "candidate": candidate_id,
        "version": view.version,
        "before": before.model_dump(mode="json") if before else None,
        "after": decision,
    }
    audit = CHANGED + stamp
    records.transact(
        project,
        {
            row.key: row.revision,
            candidate.key: candidate.revision,
            case.key: case.revision,
            key: kept.revision if kept else None,
            audit: None,
        },
        {key: body, audit: event},
        knowledge_version=view.version,
    )
