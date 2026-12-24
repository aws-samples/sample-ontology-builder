"""A definition a person gave in this conversation, held: minted once into a structure the
catalog binds (a figure computed on each row, or which rows are kept), referenced by its id
from the spec (`{"definition": id}`), and expanded by the code before anything reads the
spec (plan/held.py). Told "score = 0.6 * behaviour + 0.4 * relation", the model picks the
subject, the period, the grain and which definition; the formula is the code's.

A document's calculation over many rows (a maximum, a total, a rate of two) is held as the
measures it is (`kind` measures: its figures in order, the definition's own number last),
read from the document's words at its analysis (core.query.document_calculation) and referred
to where a measure stands. The classes it puts the rows in by name ("below 3 is poor, 3 to 6
fair") are held as the labels a breakdown is made of (`kind` classes).

A definition is the conversation's alone: it is held by a session term (a conversation's or
an evaluation's, TermKnowledge.held) and by what a question taught (KnowledgeAdded.held),
never by a change set a person reviews (question_terms.proposed strips it, knowledge/edit
refuses it). Its id is of the conversation and the word, not of its structure: a corrected
definition keeps its id and gets another digest. The prefixes `metric:` and `doc:` are
reserved for the project's own (a metric's formula, a document's), none minted here.
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from core.knowledge.edit import SESSION_SOURCES
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.spec import (
    CompareOp,
    Condition,
    ConditionTree,
    Expression,
    ExpressionOp,
    Labels,
    Measure,
)

# A conversation's definition's id: this prefix and its hash.
SESSION_PREFIX = "d"
# The project's own: a metric's formula (reserved for a later unit), a document's
# (core.query.document_held: a formula its segment writes, held for a question saying its
# word, source-based and not approved).
RESERVED_PREFIXES = ("metric:", "doc:")
DOCUMENT_PREFIX = "doc:"

Role = Literal["weight", "addend", "divisor", "threshold", "mapped"]


class HeldPart(BaseModel):
    """One number of a person's words, bound to where it applies: what the binding check
    holds a spec to (plan/binding.py) when the whole definition could not be held."""

    model_config = ConfigDict(extra="forbid")

    # The exact decimal, as written (plan.expression.exact).
    number: str
    role: Role
    # A column, a mapped column (its one value read as `number`), or another definition.
    operand: Expression
    # "*" for a weight, "/" for a divisor, "+" for an addend, the comparison of a threshold;
    # none for a mapped value.
    op: ExpressionOp | CompareOp | None = None


class HeldDefinition(BaseModel):
    """A person's definition of a word, held (module doc): a figure computed on each row of
    `table`, the rows of it a condition keeps, or a document's figures over many rows (its
    `measures`, `table` the last aggregate's) or named classes of a row (its `labels`);
    `whole` when every part was bound to the catalog and every number is the person's, else
    the `parts` that were (only the binding check reads them)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    term: str
    kind: Literal["figure", "condition", "measures", "classes"]
    table: str
    figure: Expression | None = None
    condition: Condition | ConditionTree | None = None
    # Its figures in order, each `derive` of those before it, the definition's number last.
    measures: list[Measure] = Field(default=[], exclude_if=lambda value: not value)
    # Its classes in order, each by the condition of its rows: a row is of the first it holds.
    labels: Labels | None = Field(default=None, exclude_if=lambda value: value is None)
    # The person's words it was minted from (told_parts.reply_of).
    words: str
    whole: bool
    parts: list[HeldPart] = []

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if (
            (self.kind == "figure") != (self.figure is not None)
            or (self.kind == "condition") != (self.condition is not None)
            or (self.kind == "measures") != bool(self.measures)
            or (self.kind == "classes") != (self.labels is not None)
        ):
            raise PydanticCustomError("held_kind", "a held definition is the kind it holds")
        session = self.id.startswith(SESSION_PREFIX) and not self.id.startswith(RESERVED_PREFIXES)
        if not (session or self.id.startswith(DOCUMENT_PREFIX)):
            raise PydanticCustomError(
                "held_id", "a held definition's id is a session's or a document's"
            )
        return self

    def structure(self) -> dict[str, Any]:
        """Its figure, condition, measures or classes as JSON, its tags left out."""
        if self.measures:
            return {
                "measures": [
                    m.model_dump(mode="json", exclude_defaults=True) for m in self.measures
                ]
            }
        found = self.figure if self.figure is not None else self.condition or self.labels
        assert found is not None
        return found.model_dump(mode="json", exclude_defaults=True)

    def digest(self) -> str:
        """Of its structure: a definition corrected keeps its id, not its digest."""
        canonical = json.dumps(self.structure(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:12]

    def tag(self) -> str:
        """What a node the code expanded from it carries (Expression.held)."""
        return f"{self.id}@{self.digest()}"


def held_id(source: str, term: str) -> str:
    """The id of a conversation's definition of `term`: the same for every reply to it."""
    key = f"{source}|{term.strip().casefold()}"
    return SESSION_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:8]


def split_tag(tag: str) -> tuple[str, str]:
    """A tag's id and digest."""
    found, _, digest = tag.partition("@")
    return found, digest


def tag_of(m: Measure) -> str | None:
    """The tag of a measure the code expanded from a reference to a definition: one that says
    which rows it is counted on (Measure.narrowed), or any other (Measure.held)."""
    return m.narrowed.tag if m.narrowed is not None else m.held


def is_session(term: TermKnowledge) -> bool:
    return term.source.startswith(SESSION_SOURCES)


def is_document(term: TermKnowledge) -> bool:
    """A document's definition given for this question (definition_choice.document_terms)."""
    return term.source.startswith("document:")


def held_of(term: TermKnowledge) -> HeldDefinition | None:
    """The definition a session term holds, if one was minted and still reads, or the one a
    document's term of this question holds (core.query.document_held); never one of a
    project's own term otherwise. A session's id is a session's, a document's a document's."""
    if term.held is None or not (is_session(term) or is_document(term)):
        return None
    try:
        held = HeldDefinition.model_validate(term.held)
    except ValidationError:
        return None
    return held if held.id.startswith(DOCUMENT_PREFIX) == is_document(term) else None


def held_in(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions this conversation holds, by id."""
    found = {}
    for term in snapshot.terms:
        if (held := held_of(term)) is not None:
            found[held.id] = held
    return found


def shown(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions the writer refers to by id: those held whole, by their word
    (casefolded), a person's over a document's of the same word. One held in parts is
    shown in its words, and its parts checked."""
    found: dict[str, HeldDefinition] = {}
    for h in held_in(snapshot).values():
        key = h.term.strip().casefold()
        # A person's definition of the word is theirs: a document's of it is not held over it.
        if h.whole and (key not in found or found[key].id.startswith(DOCUMENT_PREFIX)):
            found[key] = h
    return found


def reference(held: HeldDefinition) -> dict[str, str]:
    """What the writer is shown of a definition it refers to by id, in place of its words."""
    return {"definition": held.id, "reads": held.kind, "table": held.table}


def held_answered(
    snapshot: KnowledgeSnapshot, answered: list[dict[str, str]]
) -> list[dict[str, str]]:
    """The person's answers as the writer reads them: one held whole named by its id in
    place of its meaning. Their words stay the told checks' (told_parts.told_with reads the
    answers as given, not this)."""
    held = shown(snapshot)
    if not held:
        return answered
    found = []
    for given in answered:
        d = held.get(str(given.get("term", "")).strip().casefold())
        found.append(
            given
            if d is None
            else {k: v for k, v in given.items() if k != "meaning"} | reference(d)
        )
    return found


# The reference a writer may write where a figure or a condition stands, while one is held:
# its schema's alone (Expression.definition and ConditionTree.definition skip the schema
# otherwise, so a request with none held is as before).
_REFERENCE = {
    "Expression": "이 대화에서 정한 정의(reads figure)의 id: 그 식 대신 이것 하나만 쓴다",
    "ConditionTree": "이 대화에서 정한 정의(reads condition)의 id: 그 조건 대신 이것 하나만 쓴다",
}
# The same where a measure stands, while a calculation over many rows is shown.
_MEASURE_REFERENCE = {
    "Measure": "자료가 정한 계산(reads measures)의 id: 이 측정값의 다른 필드 대신 이것과 "
    "label만 쓴다",
}


def over_many_rows(shown: Iterable[HeldDefinition]) -> bool:
    """Whether a definition shown is referred to where a measure stands."""
    return any(d.kind == "measures" for d in shown)


def with_references(schema: dict[str, Any], measures: bool = False) -> dict[str, Any]:
    """`schema` with the reference to a held definition added where a figure (Expression)
    and a condition tree (ConditionTree) stand; where a measure does too (`measures`), while
    one shown is a calculation over many rows (over_many_rows)."""
    for name, description in (_REFERENCE | (_MEASURE_REFERENCE if measures else {})).items():
        found = schema.get("$defs", {}).get(name)
        if found is not None:
            found.setdefault("properties", {})["definition"] = {
                "type": "string",
                "description": description,
            }
    return schema
