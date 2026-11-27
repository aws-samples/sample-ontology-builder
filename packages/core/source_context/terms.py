"""Document term alternatives, keeping each definition's scope and evidence together."""

import re

from pydantic import ValidationError

from core.source_context.bind import normalized
from core.source_context.model import Collection, ContextError, Material, TermChoice

OTHER_DEFINITION = "\n\n다른 자료의 정의: "

# A term's own spelling of several names: "X/Y", "X, Y", "X (Y)", "X · Y".
_PARTS = re.compile(r"\s*(?:[/,;·|]|\(|\)|\uff08|\uff09)\s*")
# A definition saying two names are one: "X와 Y는 같은 …", "X는 Y라고도 한다",
# "X is also called Y", "X, also known as Y", "X (a.k.a. Y)".
_SAME = [
    re.compile(
        r"(?P<a>[\w.\-]+?)\s*(?:와|과|및|하고)\s*(?P<b>[\w.\-]+?)\s*(?:은|는|이|가)\s*"
        r"(?:서로\s*)?(?:같은|동일한|동일)"
    ),
    re.compile(r"(?P<a>[\w.\-]+?)\s*(?:은|는|을|를)\s*(?P<b>[\w.\-]+?)\s*(?:이)?라고도\s*"),
    re.compile(
        r"(?P<a>[\w.\-]+)\s*,?\s*(?:(?:is|are)\s+)?(?:also\s+)?"
        r"(?:called|named|known\s+as|a\.k\.a\.?|aka)\s+(?P<b>[\w.\-]+)",
        re.IGNORECASE,
    ),
]


# A group or service value naming several: "A, B", "A; B".
LISTED = re.compile(r"[,;\uff0c\u3001]")

# A name said with the kind of thing it names ("X 서비스", "X service"): X is the name.
_KINDS = re.compile(r"^(?P<name>.+?)\s+(?:서비스|그룹|service|group)$", re.IGNORECASE)


def name_parts(text: str) -> list[str]:
    """The names a term spells as one ("X/Y", "X (Y)", "X 서비스"), the whole first."""
    parts = [p.strip() for p in _PARTS.split(text) if p.strip()]
    named = [m["name"] for p in parts if (m := _KINDS.match(p))]
    return list(dict.fromkeys([text.strip(), *parts, *named]))


def aliases(term: str, description: str) -> list[str]:
    """Other names of the term: its own parts, and the names a definition says are the
    same as one of them (by token: "X/Y" is X, and "X와 Z는 같은 서비스" makes Z one)."""
    own = name_parts(term)
    keys = {normalized(p) for p in own}
    found = own[1:]
    for pattern in _SAME:
        for match in pattern.finditer(description):
            a, b = match["a"].strip(" .-"), match["b"].strip(" .-")
            if normalized(a) in keys and normalized(b) not in keys:
                found.append(b)
            elif normalized(b) in keys and normalized(a) not in keys:
                found.append(a)
    return list(dict.fromkeys(word for word in found if len(normalized(word)) >= 2))


def scope_targets(words: list[str], collections: list[Collection]) -> list[str]:
    """The collections a term's names point at: a collection whose name, service or
    group one of them is (its parts and the names a definition says are the same:
    aliases, so "X/Y" or "X 서비스" names service X; never a word inside a name)."""
    keys = {normalized(w) for w in words if normalized(w)}
    return [
        c.id
        for c in collections
        if keys & {normalized(c.name), normalized(c.service), normalized(c.group)} - {""}
    ]


def groups_collections(words: list[str], collections: list[Collection]) -> bool:
    """Whether the words name some of the collections by their service or group (each
    one of a listed "A, B"), as scope_targets matches them: a service's or a group's
    term. Words naming collections only by their own name ("devices", "X (tenants)")
    define that data, and group nothing."""
    keys = {normalized(w) for w in words if normalized(w)}
    return any(
        keys
        & (
            {normalized(c.service), normalized(c.group)}
            | {normalized(v) for v in LISTED.split(c.service)}
        )
        - {""}
        for c in collections
    )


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
            other_names = aliases(claim.term, claim.description)
            targets = [
                *([claim.collection] if claim.collection in collections else []),
                *scope_targets([claim.term, *other_names], list(collections.values())),
            ]
            citations = list(previous.citations) if previous else []
            if claim.citation not in citations:
                citations.append(claim.citation)
            name = previous.term if previous else claim.term
            synonyms = unique_synonyms(
                name, [*(previous.synonyms if previous else []), *claim.synonyms, *other_names]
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


_GROUP_MEANING = "자료가 컬렉션을 묶은 "


def group_terms(materials: list[Material], known: set[str]) -> list[TermChoice]:
    """A term for each group and service the materials name their collections by, that no
    documented term (or its synonym) already is: what a question saying the service
    means, its collections (bind: the datasets chosen for them). The meaning names the
    kind of grouping only, never the collections: a reader who may see some of them is
    shown those (firewall), and nothing of the rest."""
    collections = [c for m in materials for c in m.collections]
    kinds: dict[str, tuple[str, set[str], list[str]]] = {}
    for collection in collections:
        for kind, listed in (("그룹", collection.group), ("서비스", collection.service)):
            # A collection listed under several ("A, B"): a term for each of them.
            for value in LISTED.split(listed):
                key = normalized(value)
                if not key or key in known:
                    continue
                word, named, ids = kinds.setdefault(key, (value.strip(), set(), []))
                named.add(kind)
                ids.append(collection.id)
    cited = {c.collection: c.citation for m in materials for c in m.claims if c.collection}
    result = []
    for word, named, ids in kinds.values():
        ids = list(dict.fromkeys(ids))[:50]
        citation = next((cited[i] for i in ids if i in cited), None)
        result.append(
            TermChoice(
                term=word[:200],
                meaning=f"{_GROUP_MEANING}{'·'.join(sorted(named))} 이름: {word}"[:4000],
                synonyms=unique_synonyms(word, name_parts(word))[:30],
                collections=ids,
                citation=citation,
                citations=[citation] if citation else [],
            )
        )
    return result


def merged(terms: list[TermChoice]) -> list[TermChoice]:
    """One term for the suggestions that share a word or a synonym (as confirmation
    compares them): the first of the best meaning kept, the others' names, synonyms and
    collections joined to it. A documented definition is better than a group's name, a
    plain one better than definitions still to choose between, then the more cited.
    The term asks for its criteria (definition_required) where the meaning it keeps does:
    a member sharing only a word with it (a deletion record's customerId beside the
    tenant's customerId) keeps its own alternatives for review, and its two wordings of one
    definition make no question of the term the others define plainly."""
    owner: dict[str, int] = {}
    parent = list(range(len(terms)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, term in enumerate(terms):
        for word in [term.term, *term.synonyms]:
            key = normalized(word)
            if key in owner:
                parent[root(i)] = root(owner[key])
            else:
                owner[key] = i
    joined: dict[int, list[TermChoice]] = {}
    for i, term in enumerate(terms):
        joined.setdefault(root(i), []).append(term)
    result = []
    for group in joined.values():
        if len(group) == 1:
            result.append(group[0])
            continue
        best = min(
            group,
            key=lambda t: (
                t.meaning.startswith(_GROUP_MEANING),
                OTHER_DEFINITION in t.meaning,
                -len(t.citations),
                len(name_parts(t.term)),
            ),
        )
        rest = [t for t in group if t is not best]
        required = best.requirement == "definition_required"
        result.append(
            best.model_copy(
                update={
                    "synonyms": unique_synonyms(
                        best.term,
                        [*best.synonyms, *(w for t in rest for w in [t.term, *t.synonyms])],
                    )[:30],
                    "collections": list(
                        dict.fromkeys(c for t in [best, *rest] for c in t.collections)
                    )[:50]
                    if OTHER_DEFINITION not in best.meaning
                    else [],
                    "requirement": "definition_required" if required else best.requirement,
                }
            )
        )
    return result


def suggest_terms(
    materials: list[Material], defined: dict[str, str] | None = None
) -> list[TermChoice]:
    """The terms a draft starts with. `defined`: the published knowledge's words (terms
    and synonyms) and their meanings; a suggestion naming one of them with another
    meaning is left out, as confirmation would refuse it: the knowledge's definition
    stands, and a person changes it there."""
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
    taken = {normalized(word): meaning for word, meaning in (defined or {}).items()}
    known = {normalized(w) for t in result for w in [t.term, *t.synonyms]} | set(taken)
    return [
        term
        for term in merged([*result, *group_terms(materials, known)])
        if all(
            taken.get(normalized(word), term.meaning) == term.meaning
            for word in [term.term, *term.synonyms]
        )
    ]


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
