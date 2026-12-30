"""A word that is defined, counted by a limit of the person's own.

"If a big order is one of 500 or more, how many are there?", where the document says 700: the
question sets the word's limit itself. The spec was held to the document's all the same
(2026-12-27): sent back as one that does not compute the definition, and refused when it was
written so again; with one of two limits changed ("a key order, of 500 or more", where the
document says how many items too) the definition was put over it, and its own figure answered; and
where the spec said that it used the word, the right figure was said to be the document's.

A spec counts a definition so (`own_limits`) when it reads every column the definition reads, and
each condition, class or number it reads them by that is other than the definition's is written
with what the person said, and with nothing that no one did. The same spec may be a mistake: "of
the big orders, those of 500 or more", its definition left out. No wording tells the two, so its
writer is told once what each would be (`repair`), and what it writes then stands. The answer then
says that it was counted by another calculation than the definition's (the note held.otherwise),
and nowhere that it is the document's.

One whose condition keeps just the rows the definition leaves out ("not a big order, but 500 or
more") sets the word aside: its writer is asked as well (`apart`), and it is the document's
definition those rows are the rest of.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel

from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_held import document_id
from core.query.document_statements import said
from core.query.held import HeldDefinition, held_in, word_key
from core.query.kept_units import given_forms
from core.query.notes import Note
from core.query.plan.expression import exact
from core.query.plan.held import (
    _columns_in,
    _walk,
    _with_percent,
    asked_numbers,
    collapsed,
    decimal_of,
    literals,
    one_thing,
    referenced,
)
from core.query.previous_answer import previous_answer, unanswered_words
from core.query.spec import Condition, ConditionTree, Expression, QuerySpec, RowsIn

if TYPE_CHECKING:
    from core.query.definition_choice import Uncomputed


# What an answer says of what its SQL lacks of a definition: a number, a value it gives.
_MISSING = ("told.number_unheld", "told.value_unheld")
# What it says of a word by the document that defines it.
_BY_DOCUMENT = (
    "figure.document_definition_used",
    "figure.document_rules_unfound",
    "figure.document_example_apart",
    "figure.document_left_open",
)


@dataclass(frozen=True)
class _Part:
    """A condition, a class's or a number of a row, or what the rows of each thing come to: the
    columns it reads, and the numbers and the values it is written with."""

    node: BaseModel
    reads: frozenset[tuple[str, str]]
    numbers: frozenset[Decimal]
    values: frozenset[str]


def own_limits(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
) -> dict[str, HeldDefinition]:
    """Those of the definitions `held`, by their ids, that `spec` counts by a limit of the
    person's own (module doc)."""
    referred = set(referenced(spec))
    left = {i: d for i, d in held.items() if i not in referred and _of_a_row(d)}
    # Of a definition placed, its writer wrote its id alone.
    written = [*_parts(collapsed(spec))] if left else []
    return {i: d for i, d in left.items() if _by_own(snapshot, question, written, d)}


def _of_a_row(d: HeldDefinition) -> bool:
    """One that holds each row or each thing to limits of its own: no figure of many rows, and
    none built on another definition, whose limits are that one's."""
    return d.whole and d.kind != "measures" and not any(map(referenced, d.each_part()))


def of_documents(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    definitions: Iterable[DocumentDefinition],
) -> dict[str, HeldDefinition]:
    """`own_limits` of the documents' definitions, one read as its conditions alone (no
    calculation of it is held, so no spec refers to it) among them."""
    held, found = held_in(snapshot), {}
    for d in definitions:
        i = document_id(d.document_id, d.word)
        if (one := held.get(i) or _its_conditions(i, d)) is not None:
            found[i] = one
    return own_limits(snapshot, question, spec, found)


def apart(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    uncomputed: Iterable[Uncomputed],
) -> tuple[dict[str, HeldDefinition], list[Uncomputed]]:
    """The documents' formulas `spec` does not compute (definition_choice.uncomputed_formulas):
    those it counts by a limit of the person's own or sets aside, by their ids, which its writer
    is asked of (`repair`), and the rest."""
    held, written = held_in(snapshot), [*_parts(spec)]
    each = [(document_id(u.definition.document_id, u.definition.word), u) for u in uncomputed]
    asked = {i: held[i] for i, _ in each if i in held}
    found = own_limits(snapshot, question, spec, asked)
    found |= {i: d for i, d in asked.items() if _set_aside(written, d)}
    return found, [u for i, u in each if i not in found]


def said_once(notes: Sequence[Note], documented: Sequence[Note]) -> tuple[list[Note], list[Note]]:
    """An answer's notes and those of the documents' definitions it was read with, those left out
    that say otherwise of a word counted by another calculation than its definition's
    (held.otherwise): that it is the document's, that a number of it is missing, which of its
    rules were not confirmed, and that its document says two things of it."""
    other = {n.params["term"] for n in [*notes, *documented] if n.code == "held.otherwise"}

    def stands(n: Note) -> bool:
        if n.code in _BY_DOCUMENT:
            return n.params["word"] not in other
        return n.code not in _MISSING or n.params["term"] not in other

    return [n for n in notes if stands(n)], [n for n in documented if stands(n)]


def _its_conditions(i: str, d: DocumentDefinition) -> HeldDefinition | None:
    if not d.structure:
        return None
    each = [
        Condition(table=c.table, column=c.column, op=c.op, value=c.value)
        for c in StructuredDefinition.model_validate(d.structure).conditions
    ]
    if not each:
        return None
    return HeldDefinition(
        id=i,
        term=d.word,
        kind="condition",
        table=each[0].table,
        condition=ConditionTree(all_of=[*each]),
        words=d.meaning,
        whole=True,
    )


def _by_own(
    snapshot: KnowledgeSnapshot, question: str, written: Iterable[_Part], d: HeldDefinition
) -> bool:
    its = [*_parts(d.each_part())]
    reads = _all(part.reads for part in its)
    numbers, values = _all(part.numbers for part in its), _all(part.values for part in its)
    if any(said(value, (d.term,)) for value in values):
        return False  # the word is the value's own name: "the active or trial accounts"
    beside = [part for part in written if part.reads & reads]
    if not reads <= _all(part.reads for part in beside):
        return False
    if _is_it(beside, d) or _set_aside(beside, d):
        return False
    limits = [part for part in beside if part.numbers or part.values]
    others = [part for part in limits if not any(_alike(part, one) for one in its)]
    texts = (question, *_asked_before(snapshot, d))
    theirs = {n for text in texts for n in asked_numbers(text) | _with_percent(text)}

    def set_by_them(part: _Part) -> bool:
        """Whether something of it is what the person said, and nothing of it no one's."""
        named = {value for value in part.values if said(value, texts)}
        # (A number of a column kept in another unit, as they would say it: 500, for 50000 cents.)
        own = {
            n
            for n in part.numbers
            if theirs & {n, *map(Decimal, given_forms(snapshot, part.reads, n))}
        }
        whose = part.numbers <= own | numbers and part.values <= named | values
        return whose and bool(own or named)

    return bool(others) and all(map(set_by_them, others))


def _alike(part: _Part, other: _Part) -> bool:
    """Whether two parts are one, however each is written ("in (blue)" and "= blue")."""
    a, b = part.node, other.node
    computed = Condition | ConditionTree | Expression
    if isinstance(a, computed) and isinstance(b, computed):
        return one_thing(a, b)
    return a == b


def _is_it(written: Iterable[_Part], d: HeldDefinition) -> bool:
    """Whether the conditions written are together the one `d` is: "between 3 and 7" of one that
    is 3 or more, and 7 or less."""
    each = [part.node for part in written if isinstance(part.node, Condition | ConditionTree)]
    if d.condition is None or d.rows_in or not each:
        return False
    return one_thing(ConditionTree(all_of=each), d.condition)


def _set_aside(written: Iterable[_Part], d: HeldDefinition) -> bool:
    """Whether a condition written keeps just the rows `d` leaves out."""
    if d.condition is None or d.rows_in:
        return False
    rest = ConditionTree(none_of=[d.condition])
    return any(
        isinstance(part.node, Condition | ConditionTree) and one_thing(rest, part.node)
        for part in written
    )


def _asked_before(snapshot: KnowledgeSnapshot, d: HeldDefinition) -> tuple[str, ...]:
    """The person's words the answer before was asked in, where it was asked of `d`'s word: the
    limit they set it then is theirs in "by region?" too."""
    from core.query.definition_choice import definition_said_at

    # The request before this one that got no answer, where it says the word.
    since = tuple(w for w in unanswered_words() if definition_said_at(snapshot, d.term, w))
    earlier = previous_answer()
    if earlier is None or earlier.spec is None:
        return since
    used = {word_key(word) for word in earlier.spec.used_terms}
    if word_key(d.term) not in used and not definition_said_at(snapshot, d.term, earlier.question):
        return since
    return (*since, earlier.question, *(stated.quote for stated in earlier.spec.stated))


def _all[T](each: Iterable[frozenset[T]]) -> frozenset[T]:
    return frozenset[T]().union(*each)


def _parts(x: object) -> Iterator[_Part]:
    """The parts of `x`, each the outermost there is."""
    if isinstance(x, list):
        for item in x:
            yield from _parts(item)
    elif isinstance(x, Condition | Expression) or (
        isinstance(x, ConditionTree) and x.compared is not None
    ):
        yield _Part(x, frozenset(_columns_in(x)), frozenset(literals(x)), frozenset(_values_in(x)))
    elif isinstance(x, BaseModel):
        if isinstance(x, RowsIn) and x.having is not None:
            to = x.having
            reads = frozenset({(x.table, to.column or "")})
            yield _Part(to, reads, frozenset({exact(to.value)}), frozenset())
        for name in type(x).model_fields:
            yield from _parts(getattr(x, name))


def _values_in(x: BaseModel) -> Iterator[str]:
    """The values of text a part compares a column with."""
    for _, model in _walk(x):
        if isinstance(model, Condition):
            each = model.value if isinstance(model.value, list) else [model.value]
            yield from (value for value in each if value and decimal_of(value) is None)


_SAID = "- '{term}': {words} ({instead})"
_IN_PLACE = '그 정의대로 계산하라는 말이면 그 자리에 {{"definition": "{id}"}}를 쓰세요'
_BESIDE = '그 말에 드는 것 가운데 일부를 고른 것이면 {{"definition": "{id}"}}도 함께 쓰세요'


def repair(own: Mapping[str, HeldDefinition]) -> str:
    """What a spec's writer is told of the definitions it counts by the person's own limit."""
    each = "\n".join(
        _SAID.format(
            term=d.term,
            words=d.words,
            instead=(_BESIDE if d.kind == "condition" else _IN_PLACE).format(id=i),
        )
        for i, d in own.items()
    )
    return (
        "[own_limit] 다음 말은 정의되어 있는데, 이 해석은 그 정의가 아니라 사용자가 말한 기준으로 "
        f"셌습니다:\n{each}\n"
        "사용자가 그 말의 기준을 바꿔 말했거나 그 말에 들지 않는 것을 따로 말한 것이면 지금 쓴 "
        "조건과 식을 그대로 두세요. 나머지는 그대로 두세요."
    )
