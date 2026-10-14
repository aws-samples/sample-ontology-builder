"""The terms suggested from prepared materials, before a reviewer chooses them."""

from core.source_context.bind import normalized
from core.source_context.model import ContextError, Material, TermChoice

# How a second material's different definition is added to the first's, for a person to
# state the term's meaning.
OTHER_DEFINITION = "\n\n다른 자료의 정의: "


def definitions(terms: list[TermChoice]) -> dict[str, list[str]]:
    """Each term two materials define differently, with each one's definition: the review
    offers them to keep one."""
    return {
        t.term: [part.strip() for part in t.meaning.split(OTHER_DEFINITION)]
        for t in terms
        if OTHER_DEFINITION in t.meaning
    }


def suggest_terms(materials: list[Material]) -> list[TermChoice]:
    """The terms a reviewer starts from: each declared word once, its meaning as declared,
    on the collection it is declared in; a word two materials define differently waits
    for a definition."""
    collections = {c.id: c for m in materials for c in m.collections}
    result = {}
    for material in materials:
        for claim in material.claims:
            if claim.kind not in {"term", "rule"} or not claim.term or not claim.description:
                continue
            if len(claim.term) > 200 or len(claim.description) > 4000:
                continue
            word = normalized(claim.term)
            targets = [
                c.id
                for c in collections.values()
                if c.id == claim.collection
                or word in {normalized(c.name), normalized(c.service), normalized(c.group)}
            ]
            if word in result:
                previous = result[word]
                meanings = previous.meaning.split(OTHER_DEFINITION)
                if normalized(claim.description) not in {normalized(m) for m in meanings}:
                    meanings.append(claim.description)
                citations = list(previous.citations)
                if claim.citation not in citations:
                    citations.append(claim.citation)
                values = previous.model_dump()
                values.update(
                    meaning=OTHER_DEFINITION.join(meanings),
                    collections=list(dict.fromkeys([*previous.collections, *targets])),
                    synonyms=list(dict.fromkeys([*previous.synonyms, *claim.synonyms])),
                    citations=citations,
                    requirement=(
                        "definition_required"
                        if len(meanings) > 1 or claim.kind == "rule"
                        else previous.requirement
                    ),
                )
                # No silent truncation of definitions or scope when materials accumulate.
                if (
                    len(values["meaning"]) > 4000
                    or len(values["collections"]) > 50
                    or len(values["synonyms"]) > 30
                ):
                    raise ContextError(
                        f"용어 {previous.term}의 정의·범위가 검토 한도를 초과했습니다."
                    )
                result[word] = TermChoice.model_validate(values)
                continue
            # The collection a dictionary row declares the term in, then the ones it names.
            result[word] = TermChoice(
                term=claim.term,
                meaning=claim.description,
                synonyms=claim.synonyms,
                collections=targets,
                citation=claim.citation,
                citations=[claim.citation],
                requirement="definition_required" if claim.kind == "rule" else "definition",
            )
    return list(result.values())
