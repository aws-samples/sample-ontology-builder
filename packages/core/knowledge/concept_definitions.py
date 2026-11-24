"""A concept a person defines in words ("프리미엄 영화는 대여료가 4.99인 영화"): the sentence
read onto the catalog with the concept's name (definition_structure.structured, one model
call, its structured output: the name is read from the sentence's meaning, never cut from
its letters), and what of it a question applies.

The model drafts; a person confirms (the screen shows the draft as a picture, every part
named by its label) and it is kept as a term of the knowledge (TermKnowledge.structure),
reviewed and published as any change. A question using it is counted as defined, every
condition and rows required (core.query.defined_concepts); those naming a column's values
(`=`, `in`) are also the term's refers, what a catalog and the other paths read of a term. A
part no column says (`unmapped`) is kept in the person's words, said as not applied.
"""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.concept_inference import Inference, inferred
from core.knowledge.definition_structure import (
    MOST_TABLES,
    DefinedWord,
    NamedDefinition,
    StructuredDefinition,
    Vague,
    tables_for,
)
from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    DefinitionStructure,
    KnowledgeSnapshot,
    TermKnowledge,
    TermRef,
)

# The operators kept as a term's refers too (a column's values).
APPLIED_OPS = frozenset({"=", "in"})


def structure_of(found: StructuredDefinition) -> DefinitionStructure:
    """The model's reading kept as the knowledge holds it."""
    return DefinitionStructure(
        table=found.table,
        conditions=[
            DefinitionCondition(table=c.table, column=c.column, op=c.op, value=c.value)
            for c in found.conditions
        ],
        related_rows=[
            DefinitionRelated(
                table=r.table,
                conditions=[
                    DefinitionCondition(table=c.table, column=c.column, op=c.op, value=c.value)
                    for c in r.conditions
                ],
                within_days=r.within_days,
                time_column=r.time_column,
                absent=r.absent,
            )
            for r in found.related_rows
        ],
        unmapped=[
            *found.unmapped,
            # A comparison of two columns of a row is said, not applied, today.
            *(f"{c.column} {c.op} {c.factor:g}*{c.other}" for c in found.comparisons),
        ],
    )


def applied(condition: DefinitionCondition) -> bool:
    """Whether the condition is one of the term's refers (a column's values)."""
    return condition.op in APPLIED_OPS


def refers_of(structure: DefinitionStructure) -> list[TermRef]:
    """What a question applies of the definition: each column it holds to values, its
    values (the conditions on its own table of `=` or `in`), one per column."""
    values: dict[tuple[str, str], list[str]] = {}
    for condition in structure.conditions:
        if not applied(condition) or condition.table != structure.table:
            continue
        said = condition.value if isinstance(condition.value, list) else [condition.value]
        held = values.setdefault((condition.table, condition.column), [])
        held.extend(v for v in said if v not in held)
    return [TermRef(table=t, column=c, values=v) for (t, c), v in values.items()]


class Parent(BaseModel):
    """What a definition is a kind of: the concept identified on its table, else the table."""

    kind: str
    id: str
    label: str


def parent_of(snapshot: KnowledgeSnapshot, table: str | None) -> Parent | None:
    if table is None:
        return None
    for concept in snapshot.concepts:
        if any(b.table == table and b.identity for b in concept.bindings):
            return Parent(kind="concept", id=concept.name, label=concept.label or concept.name)
    found = next((t for t in snapshot.tables if t.id == table), None)
    if found is None:
        return None
    return Parent(kind="table", id=found.id, label=found.label or found.name)


class ItemRef(BaseModel):
    """An item of the knowledge a word is: a concept, a defined concept, a named thing or a
    relation, by its id, and its words to show."""

    kind: Literal["concept", "term", "individual", "relation"]
    id: str
    label: str


class DraftWord(BaseModel):
    """A word the sentence defines it by, as the knowledge holds it: the item it is (its
    name said exactly: linked), else the items a search finds it may be (offered, never
    taken), else none (new). A relation's value left unstated is asked (`vague`), its
    default offered."""

    word: str
    kind: Literal["concept", "individual", "relation"]
    match: ItemRef | None = None
    candidates: list[ItemRef] = []
    vague: Vague | None = None
    unit: str | None = None
    default: float | None = None


# The search of the knowledge (exact names, then words and meaning): the items `text`
# finds among `kinds`, best first, as (kind, id). None where there is no index.
Search = Callable[[str, Sequence[str]], list[tuple[str, str]]]
# The kinds of item a word of each kind may be.
_KINDS: dict[str, tuple[str, ...]] = {
    "concept": ("concept", "term"),
    "individual": ("individual",),
    "relation": ("relation",),
}
CANDIDATES = 3


def _words_of(snapshot: KnowledgeSnapshot) -> list[tuple[ItemRef, list[str]]]:
    """Every item a word may be, with every word it goes by (every language)."""

    def forms(i18n: dict[str, Any]) -> list[str]:
        return [w for f in i18n.values() for w in (f.label, *f.synonyms) if w]

    return [
        *(
            (
                ItemRef(kind="concept", id=c.name, label=c.label or c.name),
                [c.label, c.name, *c.synonyms, *forms(c.i18n)],
            )
            for c in snapshot.concepts
        ),
        *(
            (ItemRef(kind="term", id=t.term, label=t.term), [t.term, *t.synonyms, *forms(t.i18n)])
            for t in snapshot.terms
        ),
        *(
            (
                ItemRef(kind="individual", id=i.name, label=i.name),
                [i.name, *i.synonyms, *forms(i.i18n)],
            )
            for i in snapshot.individuals
        ),
        *(
            (
                ItemRef(kind="relation", id=r.name, label=r.label or r.name),
                [r.name, r.label, *forms(r.i18n)],
            )
            for r in snapshot.relation_types
        ),
    ]


def _fold(word: str) -> str:
    return " ".join(word.casefold().split())


def _of_name(words: str, name: str) -> bool:
    """`words` its name, or words of it ("상권" of "좋은 상권"; "역" is no word of "역세권")."""
    said, own = _fold(words).split(), _fold(name).split()
    return bool(said) and any(own[i : i + len(said)] == said for i in range(len(own)))


def resolved(snapshot: KnowledgeSnapshot, word: DefinedWord, search: Search | None) -> DraftWord:
    """`word` as the knowledge holds it (DraftWord): exact first, then the search's."""
    kinds = _KINDS[word.kind]
    items = [(ref, names) for ref, names in _words_of(snapshot) if ref.kind in kinds]
    said = _fold(word.word)
    match = next((ref for ref, names in items if said in {_fold(n) for n in names if n}), None)
    candidates: list[ItemRef] = []
    if match is None and search is not None:
        held = {(ref.kind, ref.id): ref for ref, _ in items}
        for kind, item in search(word.word, kinds):
            ref = held.get((kind, item))
            if ref is not None and ref not in candidates:
                candidates.append(ref)
            if len(candidates) == CANDIDATES:
                break
    relation = (
        next((r for r in snapshot.relation_types if r.name == match.id), None)
        if match is not None and match.kind == "relation"
        else None
    )
    parameter = relation.parameter if relation is not None else None
    return DraftWord(
        word=word.word.strip(),
        kind=word.kind,
        match=match,
        candidates=candidates,
        vague=word.vague,
        unit=(parameter.unit if parameter else None) or (word.vague.unit if word.vague else None),
        default=parameter.default if parameter else None,
    )


class InferenceSaid(BaseModel):
    """One inference (concept_inference.Inference) as the API and the screen read it."""

    kind: Literal["kind_of", "same", "contradiction"]
    term: str
    other: str = ""
    why: list[str] = []


def said(found: list[Inference]) -> list[InferenceSaid]:
    return [InferenceSaid(kind=i.kind, term=i.term, other=i.other, why=list(i.why)) for i in found]


class Draft(BaseModel):
    """A concept's definition as the model read it, for a person to confirm."""

    name: str
    meaning: str
    structure: DefinitionStructure
    refers: list[TermRef]
    parent: Parent | None
    # Read onto the catalog whole: no part left in words.
    mapped: bool
    # The concepts it is defined by that neither a column nor a defined concept says, by their
    # bare names (the model's, NamedDefinition.words): each to be defined in turn.
    undefined: list[str] = []
    # Every word it is defined by, as the knowledge holds it (exact, found, or new).
    vocabulary: list[DraftWord] = []
    # What the engine reads of it against the concepts kept (concept_inference): a kind of
    # which, the same as which, or no thing at all. Offered, never written.
    inferred: list[InferenceSaid] = []


Structure = Callable[[KnowledgeSnapshot, Sequence[str], str, str], StructuredDefinition | None]


def _tables(snapshot: KnowledgeSnapshot, meaning: str) -> list[str]:
    """The tables a sentence is read against: those its words rank first, those of a
    concept it names (its label or a synonym: "고객 중 …"), and of a catalog small enough
    to be read whole, every table."""
    found = tables_for(snapshot, meaning)
    folded = meaning.casefold()
    for concept in snapshot.concepts:
        # Its words in every language the knowledge holds them in (a Japanese sentence names
        # 映画, not 영화).
        words = [
            concept.label,
            concept.name,
            *concept.synonyms,
            *(w for form in concept.i18n.values() for w in (form.label, *form.synonyms)),
        ]
        if any(w and w.casefold() in folded for w in words):
            for binding in concept.bindings:
                if binding.identity and binding.table not in found:
                    found.append(binding.table)
    if not found and len(snapshot.tables) <= MOST_TABLES:
        found = [t.id for t in snapshot.tables]
    if not found:
        # Words naming none of a large catalog: the tables its concepts are, the things the
        # project knows (a sentence of a concept is most often of one of them).
        found = list(
            dict.fromkeys(b.table for c in snapshot.concepts for b in c.bindings if b.identity)
        )
    return found[:MOST_TABLES]


def _referring(
    snapshot: KnowledgeSnapshot, name: str, meaning: str, structure: DefinitionStructure
) -> DefinitionStructure:
    """The structure with the other defined concepts its sentence names (`uses`), by
    their words or synonyms, longest first; a part left unread that only names one of
    them is said by the reference, not kept as words."""
    own = name.casefold()
    # What it is said to be: the sentence past its own name (which may hold another's).
    folded = meaning.casefold()
    if own and own in folded:
        folded = folded.split(own, 1)[1]
    uses: list[str] = []
    said: list[str] = []
    for term in sorted(snapshot.terms, key=lambda t: -len(t.term)):
        if term.term.casefold() == own:
            continue
        # Its words in every language the knowledge holds (an English sentence names it so).
        words = [
            term.term,
            *term.synonyms,
            *(w for form in term.i18n.values() for w in (form.label, *form.synonyms)),
        ]
        named = any(w and w.casefold() in folded for w in words)
        # One inside a longer one named already ("영화" in "프리미엄 영화") is that one.
        if named and not any(term.term.casefold() in used.casefold() for used in uses):
            uses.append(term.term)
            said.extend(w.casefold() for w in words if w)
    if not uses:
        return structure
    unmapped = [u for u in structure.unmapped if not any(w in u.casefold() for w in said)]
    return structure.model_copy(update={"uses": uses, "unmapped": unmapped})


def draft(
    snapshot: KnowledgeSnapshot,
    text: str,
    structure: Structure,
    name: str = "",
    search: Search | None = None,
) -> Draft:
    """The sentence read as a concept's definition (module doc): `structure` reads it onto
    the tables its words rank first (definition_structure.tables_for)."""
    meaning = " ".join(text.split())
    given = name.strip()
    tables = _tables(snapshot, meaning)
    # Asked always, a catalog of no table too: its name and the concepts it is made of are
    # the sentence's to read whatever the data says of it.
    found = structure(snapshot, tables, given, meaning)
    # The name the person gave, else the one the model read from the sentence (structured
    # output, NamedDefinition), else none: the person writes it.
    named = given or (found.name.strip() if isinstance(found, NamedDefinition) else "")
    if found is None:
        kept = DefinitionStructure(unmapped=[meaning])
        return Draft(
            name=named, meaning=meaning, structure=kept, refers=[], parent=None, mapped=False
        )
    kept = _referring(snapshot, named, meaning, structure_of(found))
    # Its own name, or a word of it ("상권" of "좋은 상권"), is what it defines: never a part
    # left unsaid of it.
    own = [u for u in kept.unmapped if not _of_name(u, named)]
    if own != kept.unmapped:
        kept = kept.model_copy(update={"unmapped": own})
    # A relation relating nothing the sentence says is no relation of it (a particle read
    # as one, "으로부터"): left out.
    relating = {
        _fold(r.relation) for r in (found.relates if isinstance(found, NamedDefinition) else [])
    }
    words = [
        w
        for w in (found.words if isinstance(found, NamedDefinition) else [])
        if (w.kind != "relation" or _fold(w.word) in relating)
        # A word of its own name ("상권" of "좋은 상권") is what it defines, no part of it.
        and w.word.strip()
        and not _of_name(w.word, named)
    ]
    vocabulary = list({_fold(w.word): resolved(snapshot, w, search) for w in words}.values())
    # A relation's unit, when the sentence states its value with one ("500m") and the
    # knowledge holds none for it.
    stated = {
        _fold(r.relation): r.unit
        for r in (found.relates if isinstance(found, NamedDefinition) else [])
        if r.unit
    }
    vocabulary = [
        w.model_copy(update={"unit": stated[_fold(w.word)]})
        if w.kind == "relation" and not w.unit and _fold(w.word) in stated
        else w
        for w in vocabulary
    ]
    kept = _with_words(kept, vocabulary, found)
    known = {t.term.casefold() for t in snapshot.terms} | {u.casefold() for u in kept.uses}
    undefined = [
        w.word
        for w in vocabulary
        if w.kind == "concept" and w.match is None and w.word.casefold() not in known
    ]
    return Draft(
        name=named,
        meaning=meaning,
        structure=kept,
        refers=refers_of(kept),
        parent=parent_of(snapshot, kept.table),
        mapped=found.mapped and not kept.unmapped,
        undefined=list(dict.fromkeys(undefined)),
        vocabulary=vocabulary,
        inferred=said(inferred(snapshot, among=[_as_term(named, meaning, kept)])),
    )


def _as_term(name: str, meaning: str, structure: DefinitionStructure) -> TermKnowledge:
    """The draft as the term it would be kept as, read against those kept."""
    return TermKnowledge(
        term=name or "?",
        meaning=meaning,
        structure=structure,
        source="",
        added_by="",
        added_at=datetime.now(UTC),
    )


# A relation's bound as the model says it, as a definition keeps it.
_BOUNDS = {"at_most": "<=", "at_least": ">=", "exactly": "="}

# Units a value may be said in, by what they measure, in a base unit of it: a value said in
# one is kept in its relation's own ("2km" of a distance in m: 2000).
_UNITS: dict[str, tuple[str, float]] = {
    **{u: ("length", 1.0) for u in ("m", "미터", "metre", "meter", "meters", "メートル")},
    **{u: ("length", 1000.0) for u in ("km", "킬로미터", "킬로", "kilometre", "kilometer", "キロ")},
    **{u: ("length", 0.01) for u in ("cm", "센티미터", "センチ")},
    **{u: ("time", 1.0) for u in ("s", "초", "sec", "second", "seconds", "秒")},
    **{u: ("time", 60.0) for u in ("min", "분", "minute", "minutes", "分")},
    **{u: ("time", 3600.0) for u in ("h", "시간", "hour", "hours", "時間")},
    **{u: ("days", 1.0) for u in ("일", "day", "days", "日")},
    **{u: ("days", 7.0) for u in ("주", "week", "weeks", "週")},
}


def in_unit(value: float, said: str | None, unit: str | None) -> float:
    """`value` said in `said`, in `unit` (as itself when either is unknown or they measure
    different things)."""
    a, b = _UNITS.get((said or "").strip().lower()), _UNITS.get((unit or "").strip().lower())
    if a is None or b is None or a[0] != b[0] or said == unit:
        return value
    return round(value * a[1] / b[1], 9)


def _with_words(
    structure: DefinitionStructure, vocabulary: list[DraftWord], found: StructuredDefinition
) -> DefinitionStructure:
    """The structure with what its words are: a defined concept a word is, used; each
    relation it is put in, to the item its target word is (or the word, a new one, defined
    with it), with the value stated, else the relation's default; the words now said by
    them no longer left unsaid."""
    by_word = {_fold(w.word): w for w in vocabulary}
    uses = list(structure.uses)
    for w in vocabulary:
        if w.match is not None and w.match.kind == "term" and w.match.id not in uses:
            uses.append(w.match.id)
    relations = list(structure.relations)
    said: list[str] = [w.word for w in vocabulary if w.match is not None and w.match.kind == "term"]
    for r in found.relates if isinstance(found, NamedDefinition) else []:
        relation, target = by_word.get(_fold(r.relation)), by_word.get(_fold(r.to))
        if relation is None or relation.kind != "relation" or target is None:
            continue
        kind, name = (
            ("term" if target.match.kind == "term" else target.match.kind, target.match.id)
            if target.match is not None and target.match.kind != "relation"
            else ("individual" if target.kind == "individual" else "term", target.word)
        )
        relations.append(
            DefinitionRelation(
                relation=relation.match.id if relation.match else relation.word,
                target_kind=kind,  # type: ignore[arg-type]
                target=name,
                # In the relation's own unit (the knowledge's, else the first said).
                value=in_unit(r.value, r.unit, relation.unit)
                if r.value is not None
                else relation.default,
                op=_BOUNDS.get(r.bound or "") if r.value is not None else None,
            )
        )
        said += [relation.word, target.word]
    # A related concept is referred to by its relation, not besides it as a plain use.
    targets = {(x.target_kind, x.target) for x in relations}
    uses = [u for u in uses if ("term", u) not in targets]
    unmapped = [u for u in structure.unmapped if not any(_fold(w) in _fold(u) for w in said if w)]
    return structure.model_copy(update={"uses": uses, "relations": relations, "unmapped": unmapped})
