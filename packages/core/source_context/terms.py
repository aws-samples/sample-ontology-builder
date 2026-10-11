"""The terms suggested from prepared materials, before a reviewer chooses them."""

from core.source_context.bind import normalized
from core.source_context.model import Material, TermChoice


def suggest_terms(materials: list[Material]) -> list[TermChoice]:
    """The terms a reviewer starts from: each declared word once, its meaning as declared;
    a word two materials define differently waits for a definition."""
    collections = {c.id: c for m in materials for c in m.collections}
    result = {}
    for material in materials:
        for claim in material.claims:
            if claim.kind not in {"term", "rule"} or not claim.term or not claim.description:
                continue
            if len(claim.term) > 200 or len(claim.description) > 4000:
                continue
            word = normalized(claim.term)
            if word in result:
                previous = result[word]
                if normalized(previous.meaning) != normalized(claim.description):
                    result[word] = previous.model_copy(
                        update={
                            "requirement": "definition_required",
                            "meaning": (
                                previous.meaning[:1800]
                                + "\n\n다른 자료의 정의: "
                                + claim.description[:1800]
                            ),
                        }
                    )
                continue
            targets = [
                c.id
                for c in collections.values()
                if word in {normalized(c.name), normalized(c.service), normalized(c.group)}
            ]
            result[word] = TermChoice(
                term=claim.term,
                meaning=claim.description,
                synonyms=claim.synonyms,
                collections=targets,
                citation=claim.citation,
                requirement="definition_required" if claim.kind == "rule" else "definition",
            )
    return list(result.values())
