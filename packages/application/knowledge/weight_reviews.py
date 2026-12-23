"""Project owner decisions about repeated links in a pending document average.

Keep the decision outside the document payload, so it cannot be authored by
extraction or confused with quoted evidence. Use the registry's normal revision
and the active knowledge pointer for caches and concurrent publication.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from application.knowledge.expansion_store import ExpansionConflict, ExpansionRepository
from core.documents.model import Document
from core.knowledge.document_definitions import DocumentDefinition, ReviewedWeight, WeightRoute
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.calculation_review import grouping

Choice = Literal["once", "each", "clear"]


def restore(d: DocumentDefinition, data: dict[str, Any]) -> None:
    """Called only on fresh objects loaded from this project's registry."""
    value = data.get("owner_weight")
    if value is not None:
        d._weight = ReviewedWeight.model_validate(value)


def offer(
    view: KnowledgeSnapshot, d: DocumentDefinition, data: dict[str, Any], *, published: bool = False
) -> dict[str, str]:
    option = grouping(view, d)
    if not option or not option[0] or not d.candidate_id or not d.citations:
        return {}
    _, subject, group = option
    route = option[0]
    previous = data.get("owner_weight")
    try:
        saved = ReviewedWeight.model_validate(previous) if previous is not None else None
    except ValueError:
        return {}
    current = saved.policy if saved and saved.route == route else ""
    inactive = ""
    if published:
        from core.query.calculation_review import adopted_weight, published_copy

        copy = published_copy(view, d)
        if not copy:
            return {}
        if saved and not current:
            review = d.model_copy()
            review._weight = saved
            if rebound := adopted_weight(view, copy, review):
                current = rebound.policy
    elif saved and not current:
        # A pending choice expires on every publication. It is only safe
        # to show the old choice if nothing but the version has changed.
        if (
            saved.route.version < view.version
            and saved.route.model_copy(update={"version": view.version}) == route
        ):
            inactive = saved.policy
    token = fingerprint(
        [
            route.model_dump(mode="json"),
            subject,
            group,
            previous,
            data.get("weight_change"),
            published,
        ]
    )
    result = {"candidate": d.candidate_id, "token": token, "current": current}
    if inactive:
        result["previous"] = inactive
    return result


def decide(
    records: ExpansionRepository,
    view: KnowledgeSnapshot,
    document: Document,
    candidate_id: str,
    token: str,
    choice: Choice,
    actor: str,
    *,
    usable: Callable[[str, str], bool],
) -> None:
    from application.knowledge.document_definitions import _UNDECIDED, _pending_key, pending
    from core.knowledge.document_definitions import for_questions, read_unread
    from core.query.document_pairs import reviewed_preview

    project = view.project_id
    if (
        document.project_id != project
        or not actor
        or not document.analysis_version
        or document.status != "analyzed"
        or not usable(project, document.id)
    ):
        raise ExpansionConflict("Document changed")
    key = _pending_key(document.id, candidate_id)
    row = records.get(project, key)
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
    option = grouping(view, d)
    if (
        not option
        or not option[0]
        or not token
        or offer(view, d, row.data, published=published).get("token") != token
    ):
        raise ExpansionConflict("Review changed")
    route: WeightRoute = option[0]
    body = dict(row.data)
    old = body.pop("owner_weight", None)
    if choice == "clear":
        if old is None:
            raise ExpansionConflict("Nothing to withdraw")
    else:
        d._weight = ReviewedWeight(route=route, policy=choice)
        # Check actual dependencies and compile the chosen grouping before publication.
        related = for_questions(view, read_unread(view, pending(records, project, usable=usable)))
        if reviewed_preview(view, d, related) is None:
            raise ExpansionConflict("The reviewed calculation no longer compiles")
        body["owner_weight"] = d._weight.model_dump(mode="json")
    stamp = uuid4().hex
    body["weight_change"] = stamp
    audit_key = "DOCUMENT_WEIGHT_CHANGE#" + stamp
    event = {
        "by": actor,
        "at": datetime.now(UTC).isoformat(),
        "document": document.id,
        "candidate": candidate_id,
        "version": view.version,
        "before": old,
        "after": body.get("owner_weight"),
    }
    records.transact(
        project,
        {
            key: row.revision,
            candidate.key: candidate.revision,
            case.key: case.revision,
            audit_key: None,
        },
        {key: body, audit_key: event},
        knowledge_version=view.version,
    )
