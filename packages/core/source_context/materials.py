"""Document definitions and rules join typed declarations with their original evidence."""

from collections.abc import Iterable

from core.documents.model import DocumentStatement
from core.source_context.model import Citation, Claim, Material, stable_id


def with_statements(material: Material, statements: Iterable[DocumentStatement]) -> Material:
    ref = material.ref
    claims = {claim.id: claim for claim in material.claims}
    for statement in statements:
        if statement.kind not in {"definition", "metric", "rule"}:
            continue
        evidence = statement.evidence
        id = stable_id(ref.document_id, str(ref.analysis_version), statement.id)
        claims[id] = Claim(
            id=id,
            collection="",
            kind="rule" if statement.kind == "rule" else "term",
            term=statement.term,
            description=statement.text,
            # The other names its reading says the word has (StatementShape.synonyms).
            synonyms=statement.shape.synonyms[:30] if statement.shape else [],
            citation=Citation(
                document_id=ref.document_id,
                analysis_version=ref.analysis_version,
                segment=evidence.segment,
                quote=evidence.quote,
                start=evidence.start,
                end=evidence.end,
            ),
        )
    return material.model_copy(update={"claims": list(claims.values())})
