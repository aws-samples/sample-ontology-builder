"""A definition a person gave in this conversation, held: minted once into a structure the
catalog binds (a figure computed on each row, or which rows are kept), referenced by its id
from the spec (`{"definition": id}`), and expanded by the code before anything reads the
spec (plan/held.py). Told "score = 0.6 * behaviour + 0.4 * relation", the model picks the
subject, the period, the grain and which definition; the formula is the code's.

A document's calculation over many rows (a maximum, a total, a rate of two) is held as the
measures it is (`kind` measures: its figures in order, the definition's own number last),
read from the document's words at its analysis (core.query.document_calculation) and referred
to where a measure stands. The classes it puts the rows in by name ("below 3 is poor, 3 to 6
fair") are held as the labels a breakdown is made of (`kind` classes) and referred to where
one stands; the rows of each class alone are a condition with an id of its own
(query/class_rows.py), "how many are poor" asking of one.

A word decided by what the many rows of one thing come to ("a press is overworked when its
runs add up to more than 1000 hours") is a condition on the things (`rows_in`, beside a
`condition` of the thing's own row, or without one), and a number made of each thing's own
("the average of each press's total hours") is measures over a query of each (`over`): the
structures a question writes for the same, so that they are computed as it is. Where it is one of
two that are enough, or what the classes are told by, it stands among the conditions of the
thing's row (ConditionTree.thing_rows), and may be told anew of each day, week or month of the
thing: of which, no definition can say, for the rows a question counts do (`anew`).

A document may say from which day on it counts rows so, and nothing of those before
("it applies to every booking made from 1 May 2031"): that day stands beside what is computed
(`since`), no part of it, and a question whose rows go back past it is asked how those are
counted (core.query.in_force).

A definition is the conversation's alone: it is held by a session term (a conversation's or
an evaluation's, TermKnowledge.held) and by what a question taught (KnowledgeAdded.held),
never by a change set a person reviews (question_terms.proposed strips it, knowledge/edit
refuses it). Its id is of the conversation and the word, not of its structure: a corrected
definition keeps its id and gets another digest. The prefixes `metric:` and `doc:` are
reserved for the project's own (a metric's formula, a document's), none minted here.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    model_validator,
)
from pydantic_core import PydanticCustomError

from core.knowledge.edit import SESSION_SOURCES
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.spec import (
    Case,
    CaseBranch,
    CompareOp,
    Condition,
    ConditionTree,
    Expression,
    ExpressionOp,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    RowsIn,
    things_asked,
)

# A conversation's definition's id: this prefix and its hash.
SESSION_PREFIX = "d"
# The project's own: a metric's formula (reserved for a later unit), a document's
# (core.query.document_held: a formula its segment writes, held for a question saying its
# word, source-based and not approved).
RESERVED_PREFIXES = ("metric:", "doc:")
DOCUMENT_PREFIX = "doc:"
# Between a definition's id and that of one class it names (class_id).
_CLASS_OF = "/"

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


class OpenClass(BaseModel):
    """A class a document names and gives no limit, only a value it is about ("a belt of 9 mm is
    a new one"): no row is of it until its limit is told (core.query.open_classes)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    # The clause that gives the value, as the document writes it, and what its owner is asked.
    says: str
    asks: str = ""


class Since(BaseModel):
    """From which day on a document says it counts rows as it does, told by a date of theirs,
    where it does not say how those before that day are counted (core.query.in_force)."""

    model_config = ConfigDict(extra="forbid")

    # The rows it speaks of: their date, from that day on.
    rows: Condition
    # The clause, as the document writes it.
    says: str

    @property
    def before(self) -> Condition:
        """The rows it says nothing of: those of the days before. One with no date is of none."""
        return self.rows.model_copy(update={"op": "<"})


def days_open(rows: RowsIn) -> bool:
    """Whether which days the rows a thing is told by are of is left to the question: they are not
    all of them, nor of days of their own, nor those of each day, week or month it is told anew of
    (definition table held.things, held.anew)."""
    return rows.within == "question" and rows.period is None and rows.date is None


class HeldDefinition(BaseModel):
    """A person's definition of a word, held (module doc): a figure computed on each row of
    `table`, the rows of it a condition keeps (`condition`, `rows_in`, both where there are
    both), or a document's figures over many rows (its `measures`, `table` the last
    aggregate's) or named classes of a row (its `labels`); `whole` when every part was bound
    to the catalog and every number is the person's, else the `parts` that were (only the
    binding check reads them)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    term: str
    kind: Literal["figure", "condition", "measures", "classes"]
    table: str
    figure: Expression | None = None
    condition: Condition | ConditionTree | None = None
    # Of a condition, what the rows of each thing of `table` come to: it holds each of them.
    rows_in: list[RowsIn] = Field(default=[], exclude_if=lambda value: not value)
    # Its figures in order, each `derive` of those before it, the definition's number last.
    measures: list[Measure] = Field(default=[], exclude_if=lambda value: not value)
    # Of measures, the query whose rows they are of (the table "over"): one row for each
    # thing, its only breakdown the column that says which, its conditions those of its rows.
    over: InnerQuery | None = Field(default=None, exclude_if=lambda value: value is None)
    # Its classes in order, each by the condition of its rows: a row is of the first it holds.
    labels: Labels | None = Field(default=None, exclude_if=lambda value: value is None)
    # Of classes, those it names beside them and gives no limit.
    open_classes: list[OpenClass] = Field(default=[], exclude_if=lambda value: not value)
    # From which day on its document counts rows so, where it says nothing of those before.
    since: Since | None = Field(default=None, exclude_if=lambda value: value is None)
    # What the documents say of it that it does not compute and leaves to what is asked
    # (ReadCalculation.not_in_it): given with one question, for its writer.
    not_in_it: list[str] = Field(default=[], exclude_if=lambda value: not value)
    # The rules on rows written twice it was read without, by their ids: code holds them of
    # whatever counts those rows (query/repeated_rows.py), and it is computed only where it does.
    leans_on: list[str] = Field(default=[], exclude_if=lambda value: not value)
    # The person's words it was minted from (told_parts.reply_of).
    words: str
    whole: bool
    parts: list[HeldPart] = []
    # Of the rows of one class (class_rows), the digest of the definition naming it.
    _named_by: str | None = PrivateAttr(default=None)
    # Of its classes, the definitions a person gave of those it gave no limit (open_classes).
    _told: tuple[HeldDefinition, ...] = PrivateAttr(default=())

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if (
            (self.kind == "figure") != (self.figure is not None)
            or (self.kind == "condition") != (self.condition is not None or bool(self.rows_in))
            or (self.kind == "measures") != bool(self.measures)
            or (self.kind == "classes") != (self.labels is not None)
            or (self.over is not None and not self.measures)
            # Which rows are all the others is not known while one of its classes has no limit.
            or (self.open_classes and (self.labels is None or self.labels.otherwise is not None))
            # Whose day it is, the thing's or each of its many rows', is not told.
            or (self.since is not None and (self.over is not None or bool(self.of_things())))
        ):
            raise PydanticCustomError("held_kind", "a held definition is the kind it holds")
        session = self.id.startswith(SESSION_PREFIX) and not self.id.startswith(RESERVED_PREFIXES)
        if not (session or self.id.startswith(DOCUMENT_PREFIX)):
            raise PydanticCustomError(
                "held_id", "a held definition's id is a session's or a document's"
            )
        return self

    def structure(self) -> dict[str, Any]:
        """Its figure, condition, measures or classes as JSON, its tags left out, and what changes
        nothing it computes: the day it is counted from, what it leaves to a question."""

        def written(*parts: tuple[str, BaseModel | list[Any] | None]) -> dict[str, Any]:
            return {name: _as_json(part) for name, part in parts if part}

        if self.measures:
            return written(("measures", self.measures), ("over", self.over))
        if self.rows_in:
            return written(("condition", self.condition), ("rows_in", self.rows_in))
        found = self.figure if self.figure is not None else self.condition or self.labels
        assert found is not None
        return found.model_dump(mode="json", exclude_defaults=True)

    def each_part(self) -> list[BaseModel]:
        """What it computes, its parts each to be walked."""
        one = (self.figure, self.condition, self.labels, self.over)
        return [*(x for x in one if x is not None), *self.rows_in, *self.measures]

    def of_things(self) -> list[RowsIn]:
        """What it asks of the rows each thing has elsewhere: all of it held (`rows_in`), or one
        condition among others, or among those of its classes (ConditionTree.thing_rows)."""
        return [*self.rows_in, *things_asked([self.condition, self.labels])]

    @property
    def undated(self) -> bool:
        """Whether it is decided by the rows of each thing and does not say of which days: a
        question of a period has to."""
        return any(map(days_open, self.of_things()))

    @property
    def anew(self) -> Literal["day", "week", "month"] | None:
        """Of each of which it is told of a thing anew, by the thing's rows of that one alone
        (definition table held.anew); None: once."""
        return next((r.grain for r in self.of_things() if r.date and r.of is None), None)

    def digest(self) -> str:
        """Of its structure: a definition corrected keeps its id, not its digest. One class of
        a definition is told by the whole of it."""
        if self._named_by is not None:
            return self._named_by
        canonical = json.dumps(self.structure(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:12]

    def tag(self) -> str:
        """What a node the code expanded from it carries (Expression.held)."""
        return f"{self.id}@{self.digest()}"


def _as_json(part: BaseModel | list[Any]) -> Any:
    if isinstance(part, list):
        return [_as_json(x) for x in part]
    return part.model_dump(mode="json", exclude_defaults=True)


def only_where(
    d: HeldDefinition, kept: Callable[[Measure | None], Condition | ConditionTree | None]
) -> HeldDefinition:
    """`d` counting no other rows than `kept` says of each figure of many rows it is made of, its
    own or those of each thing, or (of None) of the table a condition, a class or a number of one
    row is read on; as it was, where that says nothing. All the others of its classes are the
    others of those rows then, and any other row has no number."""

    def among(measures: list[Measure]) -> list[Measure]:
        each = [(m, None if m.derive is not None else kept(m)) for m in measures]
        return [
            m if rows is None else m.model_copy(update={"filters": [*m.filters, rows]})
            for m, rows in each
        ]

    if d.over is not None:
        over = d.over.model_copy(update={"measures": among(d.over.measures)})
        return d.model_copy(update={"over": over})
    if d.measures:
        return d.model_copy(update={"measures": among(d.measures)})
    if (rows := kept(None)) is None:
        return d

    def so(when: Condition | ConditionTree | None) -> Condition | ConditionTree:
        if when is None:
            return rows
        each = when.all_of if isinstance(when, ConditionTree) and when.all_of else [when]
        return ConditionTree(all_of=[*each, rows])

    if d.labels is not None:
        each = [LabelBranch(label=b.label, when=so(b.when)) for b in d.labels.branches]
        if d.labels.otherwise is not None:
            each.append(LabelBranch(label=d.labels.otherwise, when=rows))
        return d.model_copy(update={"labels": Labels(branches=each)})
    if d.figure is not None:
        figure = Expression(case=Case(branches=[CaseBranch(when=rows, then=d.figure)]))
        return d.model_copy(update={"figure": figure})
    return d.model_copy(update={"condition": so(d.condition)})


def held_id(source: str, term: str) -> str:
    """The id of a conversation's definition of `term`: the same for every reply to it."""
    key = f"{source}|{term.strip().casefold()}"
    return SESSION_PREFIX + hashlib.sha256(key.encode()).hexdigest()[:8]


def word_key(word: str) -> str:
    """A word as two are read as one: whatever its case and its spaces."""
    return " ".join(word.casefold().split())


def class_id(definition: str, name: str) -> str:
    """The id of the rows of the class `name` that a definition puts the rows in: the same
    whatever the limits of the class, and whichever of the classes it is."""
    return f"{definition}{_CLASS_OF}{hashlib.sha256(word_key(name).encode()).hexdigest()[:6]}"


def definition_of(held_id: str) -> str:
    """The definition an id is of: its own, or of one class it names (class_id)."""
    return held_id.partition(_CLASS_OF)[0]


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


def computed_from(term: TermKnowledge) -> dict[str, set[str]]:
    """Each table the definition a term holds (held_of) is computed from, with the columns
    of it: what its words alone may name none of ("a stay is late when the guest left after
    the day it was booked to")."""
    from core.knowledge.document_definitions import read_by

    found: dict[str, set[str]] = {}
    if held_of(term) is not None:
        for table, column, _ in read_by(term.held):
            found.setdefault(table, set()).update([column] if column else [])
    return found


def held_in(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions this conversation holds, by id, and the rows of each class they name
    (class_rows.each_class), by its own; a class a document gives no limit by the one a person
    gave it here (open_classes.with_told), a value its scale gives no number by the one they
    gave that (value_gaps.with_numbers), and the rows before the day a document counts from as
    they said those are counted (in_force.with_told)."""
    from core.query.value_gaps import told_values, with_numbers

    found = {}
    for term in snapshot.terms:
        if (held := held_of(term)) is not None:
            found[held.id] = held
    if found and (told := told_values(snapshot)):
        found = {i: with_numbers(d, told, snapshot) for i, d in found.items()}
    if any(d.since is not None for d in found.values()):
        from core.query import in_force

        found = {i: in_force.with_told(d, snapshot) for i, d in found.items()}
    if any(d.labels is not None for d in found.values()):
        from core.query.class_rows import each_class, number_places
        from core.query.open_classes import with_told

        numbers = number_places(snapshot)
        for i, d in list(found.items()):
            found[i] = with_told(d, snapshot.terms)
            found |= {c.id: c for c in each_class(found[i], numbers)}
    return found


def class_name(one: HeldDefinition, of: HeldDefinition) -> str:
    """What the definition `of` calls the class whose rows `one` is (class_rows)."""
    return one.term.removeprefix(f"{of.term}: ")


def class_names(held: Mapping[str, HeldDefinition]) -> set[str]:
    """What the definitions held call the classes they put rows in, or give no limit."""
    each = [d.labels for d in held.values() if d.labels is not None]
    found = {b.label for labels in each for b in labels.branches}
    found |= {c.name for d in held.values() for c in d.open_classes}
    return found | {labels.otherwise for labels in each if labels.otherwise is not None}


def names_of(held: Mapping[str, HeldDefinition], ids: Iterable[str]) -> set[str]:
    """What the definitions of `ids` may be called where a writer says what it read a word
    by: the id and the word of each and, of the rows of one class, the class's name and the
    id and the word of the definition that names it."""
    found: set[str] = set()
    for one in (held[i] for i in ids if i in held):
        of = held.get(definition_of(one.id), one)
        found |= {one.id, one.term, of.id, of.term}
        if of is not one:
            found.add(class_name(one, of))
    return found


def shown(snapshot: KnowledgeSnapshot) -> dict[str, HeldDefinition]:
    """The definitions the writer refers to by id: those held whole, by their word
    (casefolded), a person's over a document's of the same word. One held in parts is
    shown in its words, and its parts checked; the rows of a class with the definition that
    names it (reference)."""
    found: dict[str, HeldDefinition] = {}
    for h in held_in(snapshot).values():
        if h.id != definition_of(h.id):
            continue
        key = h.term.strip().casefold()
        # A person's definition of the word is theirs: a document's of it is not held over it.
        if h.whole and (key not in found or found[key].id.startswith(DOCUMENT_PREFIX)):
            found[key] = h
    return found


def reference(
    held: HeldDefinition, every: Mapping[str, HeldDefinition] | None = None
) -> dict[str, Any]:
    """What the writer is shown of a definition it refers to by id, in place of its words;
    of one that names classes, the id of the rows of each too (`every`: held_in), of one
    without a limit as of any: what is asked for it is the code's (open_classes.needs)."""
    shown: dict[str, Any] = {"definition": held.id, "reads": held.kind, "table": held.table}
    if rows := held.of_things():
        by = "by_rows_of" if held.rows_in else "told_by_rows_of"
        shown[by] = list(dict.fromkeys(r.table for r in rows))
        if held.undated:
            shown["within"] = ["question", "ever"]
        if held.anew is not None:
            shown["anew"] = held.anew
    if held.over is not None:
        shown["of_each"] = [f"{d.table}.{d.column}" for d in held.over.dimensions]
    if held.not_in_it:
        shown["rules_not_in_it"] = list(held.not_in_it)
    if held.labels is None:
        return shown
    called: dict[str, str] = {}
    for name in [*(b.label for b in held.labels.branches), held.labels.otherwise]:
        if name is not None:
            called.setdefault(class_id(held.id, name), name)
    unsaid = {class_id(held.id, c.name): c.name for c in held.open_classes if every}
    classes = [
        {"class": name, "definition": i}
        for i, name in (called | unsaid).items()
        if i in (every or {}) or i in unsaid
    ]
    return {**shown, **({"classes": classes} if classes else {})}


def held_answered(
    snapshot: KnowledgeSnapshot, answered: list[dict[str, str]]
) -> list[dict[str, Any]]:
    """The person's answers as the writer reads them: one held whole named by its id in
    place of its meaning, with their reply (`reply`) where no other answer sent holds it. A
    reply says more than the word it was asked of: what else to show, by what to sort, which
    rows stay, the day a length of time is counted back from. The definition holds its
    calculation alone (BIRD-Interact lite, 2026-12-27: named by the id alone in 57 of 390
    turns, "one year back from the most recent alert time in the sensor data" was counted
    from today, and an order the reply gave was said to have been left open). Their words
    stay the told checks' too (told_parts.told_with reads the answers as given, not this)."""
    from core.query.told_parts import compact_reply, replies_of

    held = shown(snapshot)
    if not held:
        return answered
    every = held_in(snapshot)
    by_id = [held.get(str(given.get("term", "")).strip().casefold()) for given in answered]
    sent = [
        compact_reply(str(given.get("meaning", "")))
        for given, d in zip(answered, by_id, strict=True)
        if d is None
    ]
    found: list[dict[str, Any]] = []
    for given, d in zip(answered, by_id, strict=True):
        if d is None:
            found.append(given)
            continue
        reply = "\n".join(replies_of(str(given.get("meaning", ""))))
        said = {} if any(compact_reply(reply) in other for other in sent) else {"reply": reply}
        rest = {k: v for k, v in given.items() if k != "meaning"}
        found.append(rest | reference(d, every) | said)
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


# And where a breakdown stands, while one that names classes is.
_CLASSES_REFERENCE = {
    "Dimension": "자료가 정한 등급(reads classes)의 id: 나눌 컬럼과 조건 대신 이것과 table·label만 "
    "쓴다",
}


def over_many_rows(shown: Iterable[HeldDefinition]) -> bool:
    """Whether a definition shown is referred to where a measure stands."""
    return any(d.kind == "measures" for d in shown)


def names_classes(shown: Iterable[HeldDefinition]) -> bool:
    """Whether a definition shown is referred to where a breakdown stands."""
    return any(d.kind == "classes" for d in shown)


def of_each_thing(shown: Iterable[HeldDefinition]) -> bool:
    """Whether a definition shown is decided by the many rows of each thing, or made of each
    one's number."""
    return any(d.rows_in or d.over is not None for d in shown)


def leaves_rules(shown: Iterable[HeldDefinition]) -> bool:
    """Whether of a definition shown its documents say what it leaves to a question."""
    return any(d.not_in_it for d in shown)


def undated(shown: Iterable[HeldDefinition]) -> bool:
    """Whether of a definition shown a question of a period says which rows it is decided by."""
    return any(d.undated for d in shown)


# Beside the reference to a condition decided by the rows of each thing, while one shown does
# not say of which days they are.
_WITHIN = {
    "type": "string",
    "enum": ["question", "ever"],
    "description": "definition 옆에만, within이 함께 보인 정의에만: 대상마다 모아 보는 행이 "
    "질문 기간 안의 것인지(question) 기간과 상관없이 전부인지(ever)",
}


def with_references(
    schema: dict[str, Any], measures: bool = False, classes: bool = False, days: bool = False
) -> dict[str, Any]:
    """`schema` with the reference to a held definition added where a figure (Expression)
    and a condition tree (ConditionTree) stand; where a measure does too (`measures`), while
    one shown is a calculation over many rows (over_many_rows), and where a breakdown does
    (`classes`), while one names classes of the rows (names_classes). `days`: with what a
    question of a period says beside a condition's, while one shown is `undated`."""
    places = _REFERENCE | (_MEASURE_REFERENCE if measures else {})
    for name, description in (places | (_CLASSES_REFERENCE if classes else {})).items():
        found = schema.get("$defs", {}).get(name)
        if found is not None:
            found.setdefault("properties", {})["definition"] = {
                "type": "string",
                "description": description,
            }
            if days and name == "ConditionTree":
                found["properties"]["within"] = dict(_WITHIN)
    return schema
