"""Document term alternatives, keeping each definition's scope and evidence together."""

from pydantic import ValidationError

from core.source_context.bind import normalized
from core.source_context.model import ContextError, Material, TermChoice

OTHER_DEFINITION = "\n\n다른 자료의 정의: "


def unique_synonyms(term: str, synonyms: list[str]) -> list[str]:
    """Use the confirmation rule, preserving the first spelling of each word."""
    seen = {normalized(term)}
    result = []
    for word in synonyms:
        key = normalized(word)
        if key and key not in seen:
            seen.add(key)
            result.append(word)
    return result


def definitions(terms: list[TermChoice]) -> dict[str, list[str]]:
    return {
        t.term: [part.strip() for part in t.meaning.split(OTHER_DEFINITION)]
        for t in terms
        if OTHER_DEFINITION in t.meaning
    }


def term_alternatives(materials: list[Material]) -> dict[str, list[TermChoice]]:
    """Rebuilt from immutable Materials, so persisted choices need no new format."""
    collections = {c.id: c for m in materials for c in m.collections}
    grouped: dict[str, dict[str, TermChoice]] = {}
    for material in materials:
        for claim in material.claims:
            if claim.kind not in {"term", "rule"} or not claim.term or not claim.description:
                continue
            if len(claim.term) > 200 or len(claim.description) > 4000:
                continue
            word, definition = normalized(claim.term), normalized(claim.description)
            choices = grouped.setdefault(word, {})
            previous = choices.get(definition)
            targets = [
                c.id
                for c in collections.values()
                if c.id == claim.collection
                or word
                in {
                    normalized(c.name),
                    normalized(c.service),
                    normalized(c.group),
                }
            ]
            citations = list(previous.citations) if previous else []
            if claim.citation not in citations:
                citations.append(claim.citation)
            name = previous.term if previous else claim.term
            synonyms = unique_synonyms(
                name, [*(previous.synonyms if previous else []), *claim.synonyms]
            )
            targets = list(dict.fromkeys([*(previous.collections if previous else []), *targets]))
            if len(targets) > 50 or len(synonyms) > 30:
                raise ContextError(f"용어 {name}의 정의·범위가 검토 한도를 초과했습니다.")
            choices[definition] = TermChoice(
                term=name,
                meaning=previous.meaning if previous else claim.description,
                collections=targets,
                synonyms=synonyms,
                citation=citations[0],
                citations=citations,
                requirement="definition_required"
                if claim.kind == "rule"
                or (previous and previous.requirement == "definition_required")
                else "definition",
            )
    return {
        next(iter(choices.values())).term: list(choices.values()) for choices in grouped.values()
    }


def suggest_terms(materials: list[Material]) -> list[TermChoice]:
    result = []
    for name, alternatives in term_alternatives(materials).items():
        if len(alternatives) == 1:
            result.append(alternatives[0])
            continue
        meaning = OTHER_DEFINITION.join(t.meaning for t in alternatives)
        if len(meaning) > 4000:
            raise ContextError(f"용어 {name}의 정의·범위가 검토 한도를 초과했습니다.")
        # A question awaiting a definition carries no union of incompatible scopes.
        result.append(TermChoice(term=name, meaning=meaning, requirement="definition_required"))
    return result


def resolve_terms(materials: list[Material], terms: list[TermChoice]) -> list[TermChoice]:
    alternatives = {
        normalized(name): values for name, values in term_alternatives(materials).items()
    }
    result = []
    for term in terms:
        choices = alternatives.get(normalized(term.term), [])
        selected = next(
            (c for c in choices if normalized(c.meaning) == normalized(term.meaning)), None
        )
        fields: dict[str, object] = {"synonyms": unique_synonyms(term.term, term.synonyms)}
        if selected is not None:
            fields.update(
                citation=selected.citation,
                citations=selected.citations,
            )
            if len(choices) > 1:
                fields["collections"] = (
                    term.collections
                    if set(term.collections) <= set(selected.collections)
                    else selected.collections
                )
                documented = {normalized(s) for c in choices for s in c.synonyms}
                fields["synonyms"] = unique_synonyms(
                    term.term,
                    [
                        *selected.synonyms,
                        *(s for s in term.synonyms if normalized(s) not in documented),
                    ],
                )
        elif len(choices) > 1 and OTHER_DEFINITION in term.meaning:
            fields.update(collections=[], citation=None, citations=[])
        try:
            result.append(TermChoice.model_validate({**term.model_dump(), **fields}))
        except ValidationError as error:
            raise ContextError(
                f"용어 {term.term}의 동의어·범위 보충 결과가 검토 한도를 초과했습니다. "
                "항목을 줄인 뒤 다시 저장해 주세요."
            ) from error
    return result
