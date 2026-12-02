"""One document's assertions as one set, and each entity tied to its instance.

Within the document, an entity named twice (in two batches, or by an alias) is one
entity: same concept, and a name or alias in common. Then each is tied to an
instance of the ontology, deterministically:

- key / code: its name, an alias or an attribute value is a key value the database
  holds for that concept, or a code's name in its code list (a product's name is the
  name of its product code). It gets the database instance's IRI.
- term: a term of the project names it, and the term points at that value.
- document: nothing matched. The publishing pipeline supplies the document ID, so
  the normalized name identifies an instance only within that document. The optional
  legacy name helper is retained for old readers, never for new global name merging:
  two documents' instances of one name are joined only as a link of the project graph,
  by what both say of it beyond the name (core.project_graph.namesakes.joins).

Two or more matches are not guessed between: they are candidates, left unlinked.
"""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from urllib.parse import quote

from core.analysis.athena import QueryResult
from core.documents.extract import Validated
from core.documents.lookup import Lookup, lookups, matches, words
from core.documents.model import (
    ClassProposal,
    DocumentEntity,
    DocumentRelation,
    DocumentStatement,
    EntityLink,
    RelationProposal,
)
from core.knowledge.concepts import entity_iri
from core.knowledge.model import KnowledgeSnapshot


def normalized(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s\-_·.,()\[\]'\"]+", "", text)


def document_entity_iri(project_id: str, concept: str, name: str, document_id: str = "") -> str:
    scope = f"document/{quote(document_id, safe='-_')}/" if document_id else ""
    return (
        f"urn:knoria:{project_id}:{scope}named/"
        f"{quote(concept, safe='-_')}/{quote(normalized(name))}"
    )


def _names(entity: DocumentEntity) -> set[str]:
    return {n for n in (normalized(x) for x in [entity.name, *entity.aliases]) if n}


_TURNS = ("제외", "포함", "않", "아니", "없", "금지", "불가", "not ", "except", "exclud", "includ")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _pairs(text: str) -> list[str]:
    bare = re.sub(r"[^\w]+", "", text.lower())
    return [bare[i : i + 2] for i in range(len(bare) - 1)]


def _same_words(a: str, b: str) -> bool:
    """Two quotes of the same words: one, spaces and marks aside, holds the other whole
    (a rendered page's quote can stop at a line's end), and the shorter is no fragment."""
    x, y = sorted((normalized(a), normalized(b)), key=len)
    return len(x) >= 8 and x in y and len(x) * 2 >= len(y)


def _one_saying(a: DocumentStatement, b: DocumentStatement) -> bool:
    """One saying of an Office document read twice, from its own text and from its rendered
    page: the same kind and word, the same numbers, and nine in ten of their letter pairs
    shared (a word ending apart). A document that says a thing in two places keeps both.
    Either way, the same words quoted (but for spaces and marks: a rendered page breaks a
    line, spaces "1 호점") from one place, or from the text and its page, are one saying
    however the two readings worded it."""
    if a.kind != b.kind or a.term != b.term:
        return False
    rendered = (a.evidence.origin == "rendered", b.evidence.origin == "rendered")
    one_place = rendered[0] != rendered[1] or a.evidence.segment == b.evidence.segment
    if one_place and _same_words(a.evidence.quote, b.evidence.quote):
        return True
    if rendered[0] == rendered[1]:
        return False
    numbers = lambda t: {n.replace(",", "") for n in _NUMBER.findall(t)}  # noqa: E731
    if numbers(a.text) != numbers(b.text):
        return False
    # A word that turns a saying around ("포함한다" and "제외한다") keeps them two.
    turned = lambda t: {w for w in _TURNS if w in t}  # noqa: E731
    if turned(a.text) != turned(b.text):
        return False
    x, y = _pairs(a.text), _pairs(b.text)
    if not x or not y:
        return a.text == b.text
    pool = {}
    for pair in y:
        pool[pair] = pool.get(pair, 0) + 1
    shared = 0
    for pair in x:
        if pool.get(pair, 0):
            pool[pair] -= 1
            shared += 1
    return 2 * shared / (len(x) + len(y)) >= 0.9


def _one_concept_per_name(parts: list[Validated]) -> dict[str, str]:
    """proposed class -> the concept it is folded into: one thing the document names once
    as a kind the ontology has ("강남점" a store) and in another batch as a kind proposed
    for it (a "branch") is that one thing, of the ontology's kind; named under two proposed
    kinds, of the first. Two kinds the ontology has are never folded: a genre and a team
    may share a name ("Family")."""
    entities = [e for part in parts for e in part.entities]
    known: dict[str, str] = {}
    proposed: dict[str, str] = {}
    for entity in entities:
        held = proposed if entity.proposed_concept else known
        for name in _names(entity):
            held.setdefault(name, entity.concept)
    votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for entity in (e for e in entities if e.proposed_concept):
        for name in _names(entity):
            target = known.get(name) or proposed[name]
            if target != entity.concept:
                votes[entity.concept][target] += 1
    folded: dict[str, str] = {}
    for kind, targets in votes.items():
        # A proposed kind is folded only when every one of its things is another kind's
        # too: a kind with one thing of its own ("branch": 강남점, and a third branch only
        # it holds) is a kind of its own.
        target = max(targets, key=lambda t: targets[t])
        own = [
            e
            for e in entities
            if e.concept == kind and all((known.get(n) or proposed[n]) == kind for n in _names(e))
        ]
        if not own:
            folded[kind] = target
    # A fold into a kind folded in turn ends where that one ends.
    for kind in list(folded):
        seen = {kind}
        while folded[kind] in folded and folded[kind] not in seen:
            seen.add(folded[kind])
            folded[kind] = folded[folded[kind]]
    return {kind: target for kind, target in folded.items() if kind != target}


def _folding(part: Validated, folded: dict[str, str], known: set[str]) -> Validated:
    """A batch with each folded kind's things of the kind it is folded into (`known`: the
    kinds the ontology has, as the document's batches named them)."""
    return part.model_copy(
        update={
            "entities": [
                e.model_copy(
                    update={
                        "concept": folded[e.concept],
                        "proposed_concept": folded[e.concept] not in known,
                    }
                )
                if e.concept in folded
                else e
                for e in part.entities
            ],
            "class_proposals": [c for c in part.class_proposals if c.name not in folded],
            "relation_proposals": [
                r.model_copy(
                    update={
                        "domain": folded.get(r.domain, r.domain),
                        "range": folded.get(r.range, r.range),
                    }
                )
                for r in part.relation_proposals
            ],
        }
    )


def merge_within(parts: list[Validated]) -> Validated:
    """Batches of one document as one: entities sharing a concept and a name are one (a
    kind proposed for a thing the ontology already has a kind of folded into that kind,
    _one_concept_per_name)."""
    folded = _one_concept_per_name(parts)
    if folded:
        known = {e.concept for part in parts for e in part.entities if not e.proposed_concept}
        parts = [_folding(part, folded, known) for part in parts]
    groups: list[DocumentEntity] = []
    renamed: dict[str, str] = {}
    # (concept, name) -> the first group holding it: an entity joins the first group in
    # order that shares a concept and a name with it, found without scanning them all.
    first: dict[tuple[str, str], int] = {}

    def holds(index: int, entity: DocumentEntity) -> None:
        for name in _names(entity):
            key = (entity.concept, name)
            first[key] = min(first.get(key, index), index)

    for entity in (e for part in parts for e in part.entities):
        found = [first[(entity.concept, n)] for n in _names(entity) if (entity.concept, n) in first]
        if not found:
            groups.append(entity)
            holds(len(groups) - 1, entity)
            renamed[entity.id] = entity.id
            continue
        index = min(found)
        same = groups[index]
        holds(index, entity)
        groups[index] = same.model_copy(
            update={
                "aliases": sorted({*same.aliases, *entity.aliases, entity.name} - {same.name}),
                "attributes": [*same.attributes, *entity.attributes],
                "mentions": [*same.mentions, *entity.mentions],
            }
        )
        renamed[entity.id] = same.id

    def ids(items: list[str]) -> list[str]:
        return list(dict.fromkeys(renamed[i] for i in items if i in renamed))

    relations: dict[tuple[str, str, str], DocumentRelation] = {}
    for relation in (r for part in parts for r in part.relations):
        moved = relation.model_copy(
            update={"subject": renamed[relation.subject], "object": renamed[relation.object]}
        )
        relations.setdefault((moved.subject, moved.predicate, moved.object), moved)
    statements: list[DocumentStatement] = []
    # Only a statement of the same kind and word can be the same saying (_one_saying).
    alike: dict[tuple[str, str], list[int]] = defaultdict(list)
    for statement in (s for part in parts for s in part.statements):
        moved = statement.model_copy(update={"entities": ids(statement.entities)})
        same = next(
            (i for i in alike[(moved.kind, moved.term)] if _one_saying(statements[i], moved)),
            None,
        )
        if same is None:
            alike[(moved.kind, moved.term)].append(len(statements))
            statements.append(moved)
        elif moved.evidence.box is not None and statements[same].evidence.box is None:
            # The same saying read twice (an Office slide's text and its rendered page):
            # once, by the reading that shows where it is on the page.
            statements[same] = moved.model_copy(
                update={
                    "entities": list(dict.fromkeys([*statements[same].entities, *moved.entities]))
                }
            )
    classes: dict[str, ClassProposal] = {}
    for proposal in (c for part in parts for c in part.class_proposals):
        classes.setdefault(proposal.name, proposal)
    kinds: dict[str, RelationProposal] = {}
    for proposal in (r for part in parts for r in part.relation_proposals):
        kinds.setdefault(proposal.name, proposal)
    return Validated(
        summary="\n\n".join(p.summary for p in parts if p.summary),
        entities=groups,
        relations=list(relations.values()),
        statements=statements,
        class_proposals=list(classes.values()),
        relation_proposals=list(kinds.values()),
        rejected=[r for part in parts for r in part.rejected],
    )


def instance_names(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, set[tuple[str, str]]]]:
    """concept -> normalized name -> {(scoped instance IRI, why)}."""
    domains = {d.id: d for d in snapshot.code_domains}
    tables = {t.id: t for t in snapshot.tables}
    found: dict[str, dict[str, set[tuple[str, str]]]] = defaultdict(lambda: defaultdict(set))
    bound: dict[tuple[str, str], tuple[str, str]] = {}
    for concept in snapshot.concepts:
        if snapshot.identifier_format == "legacy" and concept.key_size != 1:
            continue
        for binding in concept.bindings:
            table = tables.get(binding.table)
            if table is None or not binding.aligned or len(binding.columns) != 1:
                continue
            bound[(binding.table, binding.columns[0])] = (concept.name, binding.identity_scope)
            column = next((c for c in table.columns if c.name == binding.columns[0]), None)
            if column is None:
                continue
            where = f"{table.name}.{column.name}"
            for value in column.values:
                iri = entity_iri(
                    snapshot.project_id, concept.name, [value], scope=binding.identity_scope
                )
                found[concept.name][normalized(value)].add((iri, f"key:{where} 값 {value}"))
            domain = domains.get(column.code_domain or "")
            for code, name in (domain.values if domain else {}).items():
                iri = entity_iri(
                    snapshot.project_id, concept.name, [code], scope=binding.identity_scope
                )
                found[concept.name][normalized(code)].add((iri, f"code:코드 {code}"))
                found[concept.name][normalized(name)].add((iri, f"code:코드 {code}의 이름 {name}"))
    for term in snapshot.terms:
        for ref in term.refers:
            binding = bound.get((ref.table or "", ref.column or ""))
            if binding is None or len(ref.values) != 1:
                continue
            concept, scope = binding
            for word in [term.term, *term.synonyms]:
                found[concept][normalized(word)].add(
                    (
                        entity_iri(snapshot.project_id, concept, ref.values, scope=scope),
                        f"term:용어 {term.term} = {ref.values[0]}",
                    )
                )
    return found


def own_keys(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, ...]]:
    """concept -> the IRI prefixes of its instances as its own tables key them (a binding
    whose rows are the instances, ConceptBinding.identity), one per identity scope."""
    found: dict[str, list[str]] = defaultdict(list)
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            if binding.identity and binding.aligned and len(binding.columns) == 1:
                prefix = entity_iri(
                    snapshot.project_id, concept.name, [], scope=binding.identity_scope
                )
                if prefix not in found[concept.name]:
                    found[concept.name].append(prefix)
    return {concept: tuple(prefixes) for concept, prefixes in found.items()}


def link(
    entity: DocumentEntity,
    project_id: str,
    names,
    document_id: str = "",
    own: dict[str, tuple[str, ...]] | None = None,
) -> EntityLink:
    """The instance `entity` is, of the names `names` holds (instance_names). Two matches
    of which one alone is keyed by the concept's own table (`own`: own_keys) are that one:
    the same value in a column of no verified join to the concept's table (a customer's
    store number) is not known to be that instance, the concept's own key is."""
    known = names.get(entity.concept, {})
    said = [*words(entity), *(a.value for a in entity.attributes)]
    found: dict[str, str] = {}
    for word in said:
        for value, why in known.get(normalized(word), set()):
            found.setdefault(value, why)
    matches = found
    prefixes = (own or {}).get(entity.concept, ())
    keyed = {v: why for v, why in found.items() if v.startswith(prefixes)} if prefixes else {}
    if len(found) > 1 and len(keyed) == 1:
        matches = keyed
    if len(matches) == 1:
        [(value, why)] = matches.items()
        by, reason = why.split(":", 1)
        text = normalized(" ".join(m.quote for m in entity.mentions))
        # The words that matched may be the model's, not the document's.
        read = not any(
            normalized(w) in text and (value, why) in known.get(normalized(w), set()) for w in said
        )
        return EntityLink(
            iri=value,
            by=by,  # type: ignore[arg-type]
            reason=reason,
            model_read=read,
        )
    candidates = list(matches)
    return EntityLink(
        iri=document_entity_iri(project_id, entity.concept, entity.name, document_id),
        by="document",
        reason="확인된 매핑이 없어 이 문서 안에서 식별"
        if not candidates
        else f"후보가 {len(candidates)}개라 고르지 않음",
        candidates=candidates,
    )


def resolve(
    parts: list[Validated],
    snapshot: KnowledgeSnapshot | None,
    project_id: str,
    run: Callable[[Lookup], QueryResult] | None = None,
    *,
    document_id: str = "",
) -> Validated:
    """`run` answers a lookup in the database; without it only the knowledge is used."""
    merged = merge_within(parts)
    names = instance_names(snapshot) if snapshot else {}
    own = own_keys(snapshot) if snapshot else {}
    problems = []
    for asked in lookups(snapshot, merged.entities) if snapshot and run else []:
        try:
            found = matches(asked, run(asked))
        except Exception as error:  # one concept's lookup failing leaves the rest
            problems.append(f"{asked.table.id}에서 {asked.concept} 찾기 실패: {error}"[:300])
            continue
        for word, keys in found.items():
            for value, why in keys.items():
                names.setdefault(asked.concept, defaultdict(set))[normalized(word)].add(
                    (
                        entity_iri(project_id, asked.concept, [value], scope=asked.identity_scope),
                        why,
                    )
                )
    return merged.model_copy(
        update={
            "entities": [
                e.model_copy(update={"link": link(e, project_id, names, document_id, own)})
                for e in merged.entities
            ],
            "rejected": [*merged.rejected, *problems],
        }
    )
