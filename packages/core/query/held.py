"""A definition a person gave in this conversation, held: minted once into a structure the
catalog binds (a figure computed on each row, or which rows are kept), referenced by its id
from the spec (`{"definition": id}`), and expanded by the code before anything reads the
spec (plan/held.py). Told "score = 0.6 * behaviour + 0.4 * relation", the model picks the
subject, the period, the grain and which definition; the formula is the code's.

A definition is the conversation's alone: it is held by a session term (a conversation's or
an evaluation's, TermKnowledge.held) and by what a question taught (KnowledgeAdded.held),
never by a change set a person reviews (question_terms.proposed strips it, knowledge/edit
refuses it). Its id is of the conversation and the word, not of its structure: a corrected
definition keeps its id and gets another digest. The prefixes `metric:` and `doc:` are
reserved for the project's own (a metric's formula, a document's), none minted here.
"""

import hashlib
import json
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.spec import CompareOp, Condition, ConditionTree, Expression, ExpressionOp

# A conversation's definition's id: this prefix and its hash.
SESSION_PREFIX = "d"
# The project's own, reserved for later units: a metric's formula, a document's.
RESERVED_PREFIXES = ("metric:", "doc:")
# Where the terms a conversation (or an evaluation run) taught come from.
SESSION_SOURCES = ("conversation:", "evaluation:")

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
    `table`, or the rows of it a condition keeps; `whole` when every part was bound to the
    catalog and every number is the person's, else the `parts` that were (only the binding
    check reads them)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    term: str
    kind: Literal["figure", "condition"]
    table: str
    figure: Expression | None = None
    condition: Condition | ConditionTree | None = None
    # The person's words it was minted from (told_parts.reply_of).
    words: str
    whole: bool
    parts: list[HeldPart] = []

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if (self.kind == "figure") != (self.figure is not None) or (self.kind == "condition") != (
            self.condition is not None
        ):
            raise PydanticCustomError("held_kind", "a held definition is the kind it holds")
        if not self.id.startswith(SESSION_PREFIX) or self.id.startswith(RESERVED_PREFIXES):
            raise PydanticCustomError("held_id", "a held definition's id is a session's")
        return self

    def structure(self) -> dict[str, Any]:
        """Its figure or condition as JSON, its tags left out."""
        found = self.figure if self.figure is not None else self.condition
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


def is_session(term: TermKnowledge) -> bool:
    return term.source.startswith(SESSION_SOURCES)


def held_of(term: TermKnowledge) -> HeldDefinition | None:
    """The definition a session term holds, if one was minted and still reads; never one of
    a project's own term."""
    if term.held is None or not is_session(term):
        return None
    try:
        return HeldDefinition.model_validate(term.held)
    except ValidationError:
        return None


def held_in(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions this conversation holds, by id."""
    found = {}
    for term in snapshot.terms:
        if (held := held_of(term)) is not None:
            found[held.id] = held
    return found


def shown(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions the writer refers to by id: those held whole, by their word
    (casefolded). One held in parts is shown in its words, and its parts checked."""
    return {h.term.strip().casefold(): h for h in held_in(snapshot).values() if h.whole}


def reference(held: HeldDefinition) -> dict[str, str]:
    """What the writer is shown of a definition it refers to by id, in place of its words."""
    return {"definition": held.id, "reads": held.kind, "table": held.table}
