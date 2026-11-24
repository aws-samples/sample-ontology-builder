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

from pydantic import BaseModel

from core.knowledge.definition_structure import (
    MOST_TABLES,
    NamedDefinition,
    StructuredDefinition,
    tables_for,
)
from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionStructure,
    KnowledgeSnapshot,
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
    # bare names (the model's, NamedDefinition.undefined): each to be defined in turn.
    undefined: list[str] = []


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


def draft(snapshot: KnowledgeSnapshot, text: str, structure: Structure, name: str = "") -> Draft:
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
    own = [u for u in kept.unmapped if u.strip().casefold() not in named.casefold()]
    if own != kept.unmapped:
        kept = kept.model_copy(update={"unmapped": own})
    known = {t.term.casefold() for t in snapshot.terms} | {u.casefold() for u in kept.uses}
    undefined = [
        w.strip()
        for w in (found.undefined if isinstance(found, NamedDefinition) else [])
        if w.strip() and w.strip().casefold() not in known | {named.casefold()}
    ]
    return Draft(
        name=named,
        meaning=meaning,
        structure=kept,
        refers=refers_of(kept),
        parent=parent_of(snapshot, kept.table),
        mapped=found.mapped and not kept.unmapped,
        undefined=list(dict.fromkeys(undefined)),
    )
