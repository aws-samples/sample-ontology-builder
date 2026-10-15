"""Admit explicit reference decisions against a frozen set of eligible targets."""

from core.knowledge.concepts import derive_concepts
from core.knowledge.identifiers import binding_key
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.reference_reviews import ReferenceReview


def with_reviews(snapshot: KnowledgeSnapshot, reviews: list[ReferenceReview]) -> KnowledgeSnapshot:
    tables = {t.id: t for t in snapshot.tables}
    kept = {r.key: r for r in snapshot.reference_reviews}
    for review in reviews:
        if (
            review.table in tables
            and tables[review.table].source_id == review.source_id
            and (review.key not in kept or kept[review.key].revision <= review.revision)
        ):
            kept[review.key] = review
    scopes = dict(snapshot.identity_scopes)
    # Applied links are explicit issuer grants, as in existing identity_scopes.
    # Only a newer recorded decision replaces such a grant; a new measurement
    # alone must not silently undo a person's applied scope approval.
    for review in snapshot.reference_reviews:
        key = binding_key(review.concept, review.table, review.columns)
        newer = kept.get(review.key)
        if (
            review.outcome == "linked"
            and newer is not None
            and newer.revision > review.revision
            and scopes.get(key) == review.scope
        ):
            scopes.pop(key)
    kept = {
        key: review
        for key, review in kept.items()
        if review.outcome != "unlinked"
        or binding_key(review.concept, review.table, review.columns) not in scopes
    }
    result = derive_concepts(
        snapshot.model_copy(
            update={
                "identity_scopes": scopes,
                "reference_reviews": sorted(kept.values(), key=lambda r: r.key),
            }
        )
    )
    cases = {case.key: case for case in result._reference_cases}
    for review in kept.values():
        case = cases.get(review.key)
        if review.outcome == "linked" and case is not None and case.accepts(review):
            scopes[binding_key(review.concept, review.table, review.columns)] = review.scope
    return derive_concepts(result.model_copy(update={"identity_scopes": scopes}))


def cases_for_review(snapshot: KnowledgeSnapshot):
    scopes = dict(snapshot.identity_scopes)
    for review in snapshot.reference_reviews:
        key = binding_key(review.concept, review.table, review.columns)
        if review.outcome == "linked" and scopes.get(key) == review.scope:
            scopes.pop(key)
    return derive_concepts(
        snapshot.model_copy(update={"identity_scopes": scopes, "reference_reviews": []})
    )._reference_cases


def validate_review(snapshot: KnowledgeSnapshot, review: ReferenceReview) -> None:
    case = next((case for case in cases_for_review(snapshot) if case.key == review.key), None)
    if case is None or not case.accepts(review):
        raise ValueError("The reference or its eligible targets changed; review the current case")
