"""The rules a document states of a word, for a person who is given its definition's sentence.

A sentence that defines a word often says less than its document does: "repair sales are the
fees the customers paid", and a page on, "a repair called off is left out of repair sales". Who
reads the whole data is given what the documents state about the question's tables
(KnowledgeSnapshot._document_rules), and what a calculation is held to carries the rule out by
itself. A person kept to part of the data is given none of those statements, and the calculation
only where all it is taken from is theirs, by the one path that computes it by its id. Of the rest
they had the sentence alone: the answer counted the repairs called off, and said it was by the
document's definition (2026-12-28 review).

So the rules of the words their question says, those that are theirs to be told (core.knowledge.
document_definitions.scoped), are given to its writers as the documents' statements are given to
everyone else's: the same field, read by the same instructions and checked by the same code. And
where nothing in the SQL that answers is what such a rule says, the answer tells which one it is
(unfound_notes): that it was not confirmed, for that is all the code knows. Nothing says why they
have no calculation, nor that there is something they may not read.
"""

import math
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import sqlglot
from pydantic import BaseModel
from sqlglot import exp

from core.documents.evidence import GivenRule
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import is_time
from core.query.document_held import document_id, document_ids
from core.query.document_statements import Statement, names_column, writes
from core.query.notes import Note, note
from core.query.plan.held import asked_numbers, written_numbers
from core.query.untold_values import Given, columns_read

# What an answer tells of a rule, at most, in its document's words.
MOST_SAID = 200


class Ruled(NamedTuple):
    """A definition that a rule given is of."""

    id: str
    word: str
    # The question says its word itself: another definition's words are not merely built on it.
    said: bool
    # Part of what the word counts whatever is asked, not left to the question.
    in_it: bool
    # It says which day a row is of: the number is the same by it until a time is asked of.
    of_day: bool
    # The columns the definition's own sentence is read by: an SQL has them, rule or no rule.
    reads: frozenset[tuple[str, str]]


class RuleBeside(GivenRule):
    """A rule of a definition's word as a statement the writers read, with whose it is."""

    asked = True
    of: tuple[Ruled, ...] = ()
    # The documents that say it, by id.
    documents: tuple[str, ...] = ()


def with_rules_beside(
    snapshot: KnowledgeSnapshot,
    question: str,
    also: Sequence[DocumentDefinition] = (),
    *,
    prior: BaseModel | None = None,
    replies: Sequence[str] = (),
) -> KnowledgeSnapshot:
    """The snapshot of a person kept to part of the data, with the rules of the definitions a
    question is given (definition_choice.definitions_given) among the documents' statements its
    writers read. As it was for anyone else, and where those have none."""
    from core.query.definition_choice import definitions_given

    held: list[DocumentDefinition] = snapshot._document_definitions
    if not snapshot._scoped or not any(any(d._beside) for d in held):
        return snapshot
    given = definitions_given(snapshot, question, also, prior=prior, replies=replies)
    names = {d.document_id: d.document_name for d in held if d.document_name}
    if not (rules := _as_statements(given, names)):
        return snapshot
    kept = snapshot.model_copy()
    kept._document_rules = [*snapshot._document_rules, *rules]
    return kept


def _as_statements(
    given: Iterable[tuple[DocumentDefinition, bool]], names: dict[str, str]
) -> list[RuleBeside]:
    """The rules of the definitions given, one that is of several once, with all of them."""
    found: dict[tuple[tuple[str, ...], str], RuleBeside] = {}
    for d, said in given:
        reads = frozenset(_columns_in([d.read_to, d.named]))
        for in_it, rules in zip((True, False), d._beside, strict=True):
            for rule in rules:
                by = tuple(rule.of) or (d.document_id,)
                document = next((names[at] for at in by if at in names), "")
                kept = found.setdefault((by, rule.says), RuleBeside())
                of = Ruled(
                    document_id(d.document_id, d.word), d.word, said, in_it, rule.of_day, reads
                )
                if any(one.id == of.id for one in kept.of):
                    continue
                kept.of, kept.documents = (*kept.of, of), by
                words = dict.fromkeys(one.word for one in kept.of)
                kept |= {
                    **({"document": document} if document else {}),
                    "kind": "rule",
                    "bears_on": "; ".join(words),
                    "says": rule.says,
                }
    return [*found.values()]


def _columns_in(read: Any) -> Iterator[tuple[str, str]]:
    """The columns a structure as stored names, with their tables, wherever in it."""
    if isinstance(read, dict):
        table, column = read.get("table"), read.get("column")
        if isinstance(table, str) and isinstance(column, str):
            yield table, column
        read = [*read.values()]
    elif isinstance(read, tuple) and len(read) == 2 and all(isinstance(at, str) for at in read):
        yield read
    if isinstance(read, list | tuple):
        for part in read:
            yield from _columns_in(part)


def rules_given(snapshot: KnowledgeSnapshot) -> list[RuleBeside]:
    """The rules a question of `snapshot` was given so."""
    return [rule for rule in snapshot._document_rules if isinstance(rule, RuleBeside)]


def unfound_notes(snapshot: KnowledgeSnapshot, spec: BaseModel | None, sql: str) -> list[Note]:
    """What an answer says of the rules it was given so (rules_given) that are part of what a word
    counts and of which its SQL shows nothing (_Written.shows), the definition's word with them
    (figure.document_rules_unfound). `spec`: what the SQL was made of, where it was: what it
    computes by a definition's id carries that one's rules out, with those of what it is built
    on. One of a day, only where the SQL reads a time."""
    if not (rules := rules_given(snapshot)):
        return []
    computed, written = {*document_ids(spec)}, _written(snapshot, sql)
    unfound: dict[str, tuple[str, list[str]]] = {}
    for rule in rules:
        for of in rule.of:
            by_id = of.id in computed or (computed and not of.said)
            if not of.in_it or by_id or (of.of_day and not written.dated):
                continue
            if not written.shows(rule["says"], of):
                unfound.setdefault(of.id, (of.word, []))[1].append(rule["says"][:MOST_SAID])
    return [
        note("figure.document_rules_unfound", word=word, rules=" / ".join(says))
        for word, says in unfound.values()
    ]


type _Columns = list[tuple[TableKnowledge, ColumnKnowledge]]


@dataclass(frozen=True)
class _Written:
    """What an SQL says that a rule may be carried out by."""

    # The texts it compares columns with, each with those.
    values: list[tuple[str, _Columns]] = field(default_factory=list)
    # The numbers it compares or computes with.
    numbers: set[float] = field(default_factory=set)
    # The columns it reads for more than to show them, to group by them or to join by them.
    columns: _Columns = field(default_factory=list)
    # Whether it reads a time. So it is taken to where the SQL is not read.
    dated: bool = True
    # Each code dictionary's names of its codes, by its id (Given).
    names: dict[str, dict[str, str]] = field(default_factory=dict)

    def shows(self, says: str, of: Ruled) -> bool:
        """Whether something here is what a rule says: a value it writes or calls by its name, a
        number of it, or a column it names that the definition's own sentence does not read (the
        time a rule of the day places rows by, whether that reads it or not)."""
        statement = Statement(says)
        given = Given("", (), (statement,), _names=self.names)
        for value, columns in self.values:
            if writes(value, says) or any(given.says(c, value, t) for t, c in columns):
                return True
        told = [float(number) for number in asked_numbers(says)]
        if any(math.isclose(number, other) for number in self.numbers for other in told):
            return True
        return any(
            names_column(statement, c)
            for t, c in self.columns
            if of.of_day or (t.id, c.name) not in of.reads
        )


def _written(snapshot: KnowledgeSnapshot, sql: str) -> _Written:
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return _Written()
    of = columns_read(snapshot, tree)
    found = _Written(
        dated=any(is_time(c) for column in tree.find_all(exp.Column) for _, c in of(column)),
        names={d.id: d.values for d in snapshot.code_domains if d.values},
    )
    for literal in tree.find_all(exp.Literal):
        side = _compared_with(literal)
        columns = [each for c in side.find_all(exp.Column) for each in of(c)] if side else []
        if not literal.is_string:
            _add_number(found.numbers, literal, compared=bool(columns))
        elif isinstance(literal.parent, exp.Interval):
            found.numbers.update(map(float, written_numbers(literal.this)))
        elif columns and literal.this.strip():
            found.values.append((literal.this, columns))
    for column in tree.find_all(exp.Column):
        if not _only_carried(column):
            found.columns.extend(of(column))
    return found


# What a value or a column is read through as itself.
_AS_ITSELF = (
    exp.Alias, exp.Cast, exp.TryCast, exp.Lower, exp.Upper, exp.Trim, exp.Paren, exp.Neg, exp.Tuple
)  # fmt: skip


def _around(node: exp.Expr) -> tuple[exp.Expr, exp.Expr | None]:
    """What a node stands in when it is read as itself, with the part of it that it is."""
    part, at = node, node.parent
    while isinstance(at, _AS_ITSELF):
        part, at = at, at.parent
    return part, at


def _compared_with(literal: exp.Literal) -> exp.Expr | None:
    """The comparison a literal is a side of; of a case's value ("case c when 'x'"), the case's
    own side."""
    part, at = _around(literal)
    if isinstance(at, exp.Predicate):
        return at
    if isinstance(at, exp.If) and at.this is part and isinstance(at.parent, exp.Case):
        return at.parent.args.get("this")
    return None


# Where a number is none of what is counted: how many rows are shown, which column they are
# ordered or grouped by, the size of a type, the places a figure is shown to.
_NO_NUMBER = (
    exp.Limit,
    exp.Offset,
    exp.Fetch,
    exp.Ordered,
    exp.Group,
    exp.DataTypeParam,
    exp.Round,
)


def _add_number(found: set[float], literal: exp.Literal, *, compared: bool) -> None:
    """A number the SQL computes with. A 0 and a 1 stand in any (an empty sum's, a flag's): they
    are read where a column is compared with them."""
    number = float(literal.this)
    if not isinstance(literal.parent, _NO_NUMBER) and (compared or number not in (0, 1)):
        found.add(number)


def _only_carried(column: exp.Column) -> bool:
    """Whether a column is only shown, grouped by, ordered by, or the key two tables join by."""
    part, at = _around(column)
    if isinstance(at, exp.EQ):
        other = at.right if at.left is part else at.left
        return isinstance(other, exp.Column)
    return isinstance(at, exp.Select | exp.Group | exp.Ordered | exp.Order)
