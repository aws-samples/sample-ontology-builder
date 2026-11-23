"""A concept a person defines in words ("프리미엄 영화는 대여료가 4.99인 영화"): its name
split from the sentence, the sentence read onto the catalog (definition_structure.
structured, one model call), and what of it a question applies.

The model drafts; a person confirms (the screen shows the draft as a picture, every part
named by its label) and it is kept as a term of the knowledge (TermKnowledge.structure),
reviewed and published as any change. A question using it is counted as defined, every
condition and rows required (core.query.defined_concepts); those naming a column's values
(`=`, `in`) are also the term's refers, what a catalog and the other paths read of a term. A
part no column says (`unmapped`) is kept in the person's words, said as not applied.
"""

import re
from collections.abc import Callable, Sequence

from pydantic import BaseModel

from core.knowledge.definition_structure import MOST_TABLES, StructuredDefinition, tables_for
from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    DefinitionStructure,
    KnowledgeSnapshot,
    TermRef,
)

# The operators kept as a term's refers too (a column's values).
APPLIED_OPS = frozenset({"=", "in"})

# "X는 …", "X란 …", "X: …", "X is …", "X means …", "Xとは…", "Xは…": the name, then what
# it is. Of a sentence of no such shape the name is the person's to write.
_SPLITS = (
    re.compile(r"^\s*(?P<name>[^,.:=]{1,40}?)\s*(?:이란|란|이라는 것은|라는 것은)\s*(?P<rest>.+)$"),
    re.compile(r"^\s*(?P<name>[^,.:=]{1,40}?)(?:은|는)\s+(?P<rest>.+)$"),
    re.compile(r"^\s*(?P<name>[^:=]{1,40}?)\s*[:=]\s*(?P<rest>.+)$"),
    re.compile(
        r"^\s*(?:(?:a|an|the)\s+)?(?P<name>[^,.]{1,40}?)"
        r"\s+(?:is|are|means|refers to)\s+(?P<rest>.+)$",
        re.I,
    ),
    re.compile(r"^\s*(?P<name>[^、。]{1,40}?)(?:とは|は)(?P<rest>.+)$"),
)


def split_sentence(text: str) -> tuple[str, str]:
    """(its name, its meaning) of a sentence defining a concept; the name "" when the
    sentence names none plainly (the person writes it). The meaning is the sentence."""
    said = " ".join(text.split())
    for pattern in _SPLITS:
        if found := pattern.match(said):
            return found["name"].strip(" '\"「」"), said
    return "", said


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


Structure = Callable[[KnowledgeSnapshot, Sequence[str], str, str], StructuredDefinition | None]


def _tables(snapshot: KnowledgeSnapshot, meaning: str) -> list[str]:
    """The tables a sentence is read against: those its words rank first, those of a
    concept it names (its label or a synonym: "고객 중 …"), and of a catalog small enough
    to be read whole, every table."""
    found = tables_for(snapshot, meaning)
    folded = meaning.casefold()
    for concept in snapshot.concepts:
        words = [concept.label, concept.name, *concept.synonyms]
        if any(w and w.casefold() in folded for w in words):
            for binding in concept.bindings:
                if binding.identity and binding.table not in found:
                    found.append(binding.table)
    if not found and len(snapshot.tables) <= MOST_TABLES:
        found = [t.id for t in snapshot.tables]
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
    split, meaning = split_sentence(text)
    named = name.strip() or split
    tables = _tables(snapshot, meaning)
    found = structure(snapshot, tables, named, meaning) if tables else None
    if found is None:
        kept = DefinitionStructure(unmapped=[meaning])
        return Draft(
            name=named, meaning=meaning, structure=kept, refers=[], parent=None, mapped=False
        )
    kept = _referring(snapshot, named, meaning, structure_of(found))
    return Draft(
        name=named,
        meaning=meaning,
        structure=kept,
        refers=refers_of(kept),
        parent=parent_of(snapshot, kept.table),
        mapped=found.mapped and not kept.unmapped,
    )
