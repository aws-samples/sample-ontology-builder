"""The values a column holds that a scale read of it gives no number: "High counts as 3, Medium
as 2, Low as 1", and rows of a fourth value, Critical. A query writes the scale as it was given,
so those rows get no number, and a sum, an average or a product leaves them out without a word.
A value's number is never assumed (value_mappings, 2026-12-05 ruling), and that it has none is
no less someone's to say.

Read off the SQL an answer ran, whichever path wrote it (answer._answer, the gate each path's
answer passes), never from its words:

- a scale is a CASE that reads one column of the catalog, or one field of its JSON text, as
  numbers with none for every other row (value_mappings.compared): more than the 0 and 1 that
  mark the rows counted, and more than each value's own number. One a COALESCE gives a number
  where it has none is no scale with a gap: that number is there to be held to who gave it;
- the values it leaves out are counted on the rows the query reads it on (`left_out`): those
  its own FROM, joins and conditions keep, within the branches and the FILTERs it stands in,
  through the row rules any answer's SQL reads by. A value the project says stands for none
  (ColumnKnowledge.no_value_marker, one of no letter or digit) is none of them;
- where the column's listed values are all of the scale, nothing is counted.

What is found is asked of the person, once, in the reader's language (`settled`): how many of
the rows read hold it, and what number it counts as. The code asks and the code reads the reply
(Clarification kind "value"): no model call. It is not asked of a value the text that gives the
scale names, one the person was asked about already, nor where its rows are few
(ASKED_SHARE) or its values many (MOST_ASKED): the answer then says how many rows were left out.

The reply is the conversation's term of the value (`word_of`: the column's name, then the value
quoted). Said as one number, it is the scale's from then on, wherever a definition held in the
conversation computes with it (`with_numbers`, held.held_in); said otherwise ("twice High", "three
times"), the definition is shown in its words, for the writer to write with theirs. Only the pick
that leaves the values out says that they have none.

A question may give the number itself ("with store as 3"). Which of its numbers is a value's no
place in it tells, so its writer does: a definition written out with the value's number is that
definition with the number (`with_said`), where the person's words write the two together; and
where it is referred to without it, its writer is told of it once (`unsaid`).
"""

import logging
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import partial
from itertools import chain
from typing import Any, cast

import sqlglot
from pydantic import BaseModel
from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from core.analysis.profile import names_nothing
from core.knowledge.document_definitions import documents_in
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge, TermKnowledge
from core.languages import LANGUAGE_NAMES
from core.query import value_mappings
from core.query.asked_words import asked
from core.query.entity_grain import _bind, _Bound, _traced
from core.query.held import HeldDefinition, held_id
from core.query.notes import Note, note
from core.query.rows_read import over_rows, reached, with_read
from core.query.spec import (
    CASE_BRANCHES,
    Case,
    CaseBranch,
    Clarification,
    Condition,
    Expression,
    Mapped,
    MappedNumber,
    Option,
    QuerySpec,
)
from core.query.sql_reads import _conjuncts
from core.query.untold_values import _field, _json_field

log = logging.getLogger(__name__)

# The queries counting the rows one answer's scales leave out, at most.
SCALES_COUNTED = 3
# A value the rows read hold in less than this share of them is said, not asked about.
ASKED_SHARE = 0.01
# Values left out beyond this many are no gap in a scale but a column it reads a few values of.
MOST_ASKED = 8
# The values with no number read back of one scale, at most.
_READ = 100
# How many queries a column is followed through to the one that reads it.
_DEEP = 32
# The word a value with no number is asked by (word_of): its column's name, the values quoted.
_WORD = re.compile(r"^(?P<name>.*?\S) '(?P<values>.+)'$", re.DOTALL)
_BETWEEN = "', '"


@dataclass(frozen=True)
class Gap:
    """The values of a column that a scale a query reads gives no number, with how many of the
    rows read hold each (the most first), of `of` rows read. `more`: beyond those read back."""

    table: TableKnowledge
    column: ColumnKnowledge
    scale: value_mappings.Mapping
    values: tuple[tuple[str, int], ...]
    of: int
    more: bool = False

    @property
    def rows(self) -> int:
        return sum(n for _, n in self.values)


def unnumbered(
    snapshot: KnowledgeSnapshot, sql: str, run_sql: Callable[..., Any] | None, scanned: int = 0
) -> tuple[Clarification | None, list[Note]]:
    """What an answer's SQL needs of the values its scales give no number (module doc): the
    question back, or what it says of them. `scanned`: the bytes the answer read."""
    return settled(snapshot, left_out(snapshot, sql, run_sql, scanned))


def left_out(
    snapshot: KnowledgeSnapshot, sql: str, run_sql: Callable[..., Any] | None, scanned: int = 0
) -> list[Gap]:
    """The values the scales of `sql` leave without a number, the most rows first; none of a
    scale whose rows cannot be counted (refused, stopped, failed). Counting them reads the rows
    the answer read, fewer columns: it is stopped past what that `scanned`."""
    if run_sql is None:
        return []
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree is None or not any(_open(m) for _, _, m in value_mappings.scales_in(tree)):
        return []
    bound = _bind(snapshot, sql)
    if bound is None or not bound.levels:
        return []
    levels = {id(level.expression): level for level in bound.levels}
    limit = {"max_scanned_bytes": scanned} if scanned else {}
    found: dict[tuple[str, str, frozenset[tuple[str, float]]], Gap] = {}
    counted: set[str] = set()
    for case, thing, scale in value_mappings.scales_in(bound.levels[-1].expression):
        if not _open(scale) or (level := levels.get(id(case.parent_select))) is None:
            continue
        source = _source(bound, level, thing)
        if source is None:
            continue
        table, column = source
        # A scale read in several places is counted where it first leaves a row out.
        key = (table.id, column.name, frozenset(scale.pairs))
        if key in found or (column.values and not _uncovered(column, scale, column.values)):
            continue
        counting = _counting(level, case, thing)
        if counting is None or counting in counted:
            continue
        if len(counted) == SCALES_COUNTED:
            break
        counted.add(counting)
        run = partial(run_sql, table.id, **limit)
        if gap := _counted(snapshot, table, column, scale, counting, run):
            found[key] = gap
    return sorted(found.values(), key=lambda gap: -gap.rows)


def _open(scale: value_mappings.Mapping) -> bool:
    """Whether a mapping is a scale with no number for the rows of every other value: not one
    that marks rows (or what of them is added and what taken away, 1 and -1), nor one that
    reads each value as the number it writes."""
    return (
        scale.otherwise is None
        and not value_mappings.marks_rows(scale)
        and {abs(number) for number in scale.numbers()} != {1}
        and not all(value_mappings._own(value, number) for value, number in scale.pairs)
    )


def _source(
    bound: _Bound, level: Scope, thing: exp.Expr
) -> tuple[TableKnowledge, ColumnKnowledge] | None:
    """The catalog's column, or the field of one's JSON text, that `thing` reads as it is,
    through the queries it is selected from; None where it is computed, or of no table."""
    for _ in range(_DEEP):
        read = value_mappings._itself(thing)
        field = _json_field(thing)
        at = field[0] if field is not None else read
        if not isinstance(at, exp.Column):
            return None
        if (traced := _traced(bound, level, at)) is not None:
            table, name = traced
            column = next((c for c in table.columns if c.name.lower() == name), None)
            if column is None:
                return None
            return table, _field(column, field[1]) if field is not None else column
        within = level.sources.get(at.table)
        if field is not None or not isinstance(within, Scope):
            return None
        if not isinstance(within.expression, exp.Select):
            return None
        shown = (p for p in within.expression.expressions if p.alias_or_name == at.name)
        if (projection := next(shown, None)) is None:
            return None
        level, thing = within, projection.unalias()
    return None


def _key(value: str) -> str | Decimal:
    """A value as two are read as one: whatever its case and its spaces, a number by what it
    comes to."""
    text = " ".join(value.split()).casefold()
    try:
        number = Decimal(text)
    except InvalidOperation:
        return text
    return number if number.is_finite() else text


def _stands_for_none(column: ColumnKnowledge, value: str) -> bool:
    if value in column.declined_no_value_markers:
        return False
    return names_nothing(value) or value in (
        column.no_value_marker,
        column.proposed_no_value_marker,
    )


def _uncovered(
    column: ColumnKnowledge, scale: value_mappings.Mapping, values: Iterable[str]
) -> list[str]:
    """Those of `values` the scale names none of, but for one that stands for no value."""
    given = {_key(v) for v, _ in scale.pairs}
    return [v for v in values if _key(v) not in given and not _stands_for_none(column, v)]


# Counting the rows a scale leaves without a number.


def _counting(level: Scope, case: exp.Case, thing: exp.Expr) -> str | None:
    """The query counting the rows a scale is read on that it gives no number, by value: each
    value, its rows, and all the rows read. None where they are not told apart from others."""
    conditions = reached(case)
    if conditions is None:
        return None
    where = level.expression.args.get("where")
    kept = [
        part
        for part in _conjuncts(where.this if where is not None else None)
        if not any(other == case for other in part.find_all(exp.Case))
    ]

    def named(node: exp.Expr, name: str) -> exp.Expr:
        return cast(exp.Expr, exp.alias_(node, name, quoted=True))

    value = value_mappings._itself(thing) or thing
    each = over_rows(
        level,
        [
            named(exp.cast(value.copy(), "VARCHAR"), "value"),
            named(exp.Count(this=exp.Star()), "n"),
            named(exp.Count(this=case.copy()), "given"),
            named(exp.Window(this=exp.Sum(this=exp.Count(this=exp.Star()))), "of"),
        ],
        [*kept, *conditions],
    )
    if each is None:
        return None
    counted = (
        exp.select('"value"', '"n"', '"of"')
        .from_(each.group_by("1").subquery("read"))
        .where('"given" = 0', '"value" IS NOT NULL')
        .order_by('"n" DESC', '"value"')
        .limit(_READ + 1)
    )
    return with_read(counted, level.expression)


def _counted(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    column: ColumnKnowledge,
    scale: value_mappings.Mapping,
    sql: str,
    run: Callable[[str], Any],
) -> Gap | None:
    """The gap the counting query reads; None where it finds none, or cannot be read."""
    from core.query.row_policy import protect_row_policies

    try:
        rows = run(protect_row_policies(snapshot, sql)).rows
        read = [(str(value), int(Decimal(str(n))), int(Decimal(str(of)))) for value, n, of in rows]
    except Exception as error:  # what cannot be counted is not said, nor is the answer lost
        log.info("value_gaps.uncounted %s", type(error).__name__)
        return None
    left = set(_uncovered(column, scale, [value for value, _, _ in read[:_READ]]))
    values = tuple((value, n) for value, n, _ in read[:_READ] if value in left)
    return Gap(table, column, scale, values, read[0][2], len(read) > _READ) if values else None


# What an answer with a gap needs: the question back, or how many rows it leaves out.


def word_of(name: str, values: Sequence[str]) -> str:
    """The word values with no number are asked by, and their reply is kept under."""
    return f"{name} '{_BETWEEN.join(values)}'"


def _of_word(word: str) -> tuple[str, list[str]] | None:
    """The column's name and the values a word asks of (word_of); None for any other."""
    found = _WORD.match(word)
    return (found["name"], found["values"].split(_BETWEEN)) if found is not None else None


def said_of_values(terms: Iterable[TermKnowledge]) -> list[str]:
    """Each reply of a value with no number, with the value it is of: a number alone names
    neither the value nor the column it is given for."""
    return [f"{t.term}: {t.meaning}" for t in terms if _of_word(t.term) is not None]


def _name(said: str) -> str:
    return " ".join(said.split()).casefold()


def _names(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> set[str]:
    """What a column, or a field of one's JSON text, is asked by: its label, else its name."""
    from core.knowledge.json_columns import field_column, field_of

    found = {_name(column)}
    for table in (t for t in snapshot.tables if t.id == table_id):
        found |= {_name(c.label or c.name) for c in table.columns if c.name == column}
        if (field := field_of(table, column)) is not None:
            found.add(_name(field_column(*field).label or column))
    return found


def _gives(scale: value_mappings.Mapping, text: str) -> bool:
    """Whether a text gives the scale: a piece of it writes one of its values with its number,
    or alone where the texts' words, not their figures, were read as its numbers ("a suite
    counts triple": given_numbers)."""
    from core.query.told_parts import read_in_words

    in_words = read_in_words(scale)
    return any(
        value_mappings._writes(value, piece)
        and (in_words or number in value_mappings._numbers(piece))
        for piece in value_mappings.pieces([text])
        for value, number in scale.pairs
    )


def _untold(snapshot: KnowledgeSnapshot, gap: Gap) -> list[tuple[str, int]]:
    """The values of a gap nobody has spoken of: named by no text that gives the scale, asked
    about in no turn before."""
    from core.query.told_parts import _given, in_hand

    names = _names(snapshot, gap.table.id, gap.column.name)
    asked_of = {
        _key(value)
        for t in snapshot.terms
        if (word := _of_word(t.term)) is not None and _name(word[0]) in names
        for value in word[1]
    }
    giving = [t for t in _given(in_hand(snapshot), snapshot) if _gives(gap.scale, t)]
    return [
        (value, n)
        for value, n in gap.values
        if _key(value) not in asked_of
        and not any(value_mappings._writes(value, text) for text in giving)
    ]


def _documents(snapshot: KnowledgeSnapshot, scale: value_mappings.Mapping) -> list[str] | None:
    """The documents whose words give the scale, by id: none of one the person gave. None where
    whose it is cannot be told (a document's statement, which carries no id; a scale no text
    here gives): its numbers are then not said."""
    from core.query.told_parts import asked_words

    if any(_gives(scale, str(rule.get("says", ""))) for rule in snapshot._document_rules):
        return None
    definitions = [d for d in snapshot._document_definitions if _gives(scale, str(d.meaning))]
    terms = [t for t in snapshot.terms if _gives(scale, t.meaning)]
    if not definitions and not terms and not any(_gives(scale, a) for a in asked_words()):
        return None
    found = [d.document_id for d in definitions]
    for t in terms:
        own = [t.source] if t.source.startswith("document:") else []
        found += [d.removeprefix("document:") for d in [*own, *documents_in(t)]]
    return list(dict.fromkeys(d for d in found if d))


def settled(
    snapshot: KnowledgeSnapshot, gaps: Sequence[Gap]
) -> tuple[Clarification | None, list[Note]]:
    """What an answer's gaps need: the question back for the one of the most rows that is to be
    asked (module doc), or else how many rows each leaves out."""
    for gap in gaps:
        untold = _untold(snapshot, gap)
        rows = sum(n for _, n in untold)
        if gap.more or not untold or len(untold) > MOST_ASKED or rows < ASKED_SHARE * gap.of:
            continue
        return _asking(snapshot, gap, untold), []
    return None, [_said(snapshot, gap) for gap in gaps]


def _quoted(values: Iterable[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _asking(
    snapshot: KnowledgeSnapshot, gap: Gap, untold: Sequence[tuple[str, int]]
) -> Clarification:
    name = gap.column.label or gap.column.name
    values = [value for value, _ in untold]
    documents = _documents(snapshot, gap.scale)
    given = (
        _quoted(dict.fromkeys(value for value, _ in gap.scale.pairs))
        if documents is None
        else gap.scale.written()
    )
    said = {"word": name, "options": "", "values": _quoted(values)}
    return Clarification(
        kind="value",
        term=word_of(name, values),
        question=asked(
            "unnumbered" if len(values) == 1 else "unnumbered_each",
            **said,
            given=given,
            rows=f"{sum(n for _, n in untold):,}",
            of=f"{gap.of:,}",
        ),
        options=[
            Option(
                label=asked("unnumbered_out", **said),
                description=asked("unnumbered_out_described", **said),
                meaning=asked("unnumbered_out_meant", **said),
            )
        ],
        documents=documents or [],
    )


def _said(snapshot: KnowledgeSnapshot, gap: Gap) -> Note:
    shown = [value for value, _ in gap.values[:MOST_ASKED]]
    more = gap.more or len(gap.values) > MOST_ASKED
    return note(
        "figure.values_unnumbered",
        column=gap.column.label or gap.column.name,
        values=_quoted(shown) + (", …" if more else ""),
        rows=f"{gap.rows:,}" + ("+" if gap.more else ""),
        of=f"{gap.of:,}",
    )


# The number a person gave a value, in the definitions the conversation holds.


@dataclass(frozen=True)
class _Told:
    """A person's reply of the values it was asked of (word_of)."""

    name: str
    values: tuple[str, ...]
    word: str
    source: str
    words: str
    # The scale a writer completed by the person's question, and the number of each value of it.
    wrote: tuple[tuple[str, float], ...] = ()

    def number(self, value: str, scale: Mapping[str, float]) -> float | None:
        """The number their words give `value`; None where they pick to leave it out, or give
        another value alone one. Unread where they say it some other way: beside another value of
        the scale, several, as a percentage, or as no figure the code reads ("three times")."""
        if self.wrote:
            wrote = {_key(v): n for v, n in self.wrote}
            same = all(wrote.get(_key(v)) == n for v, n in scale.items())
            return wrote[_key(value)] if same else None
        text = self.words.replace(self.name, " ")
        others = {v: n for v, n in scale.items() if _key(v) not in {_key(x) for x in self.values}}
        written = [v for v in self.values if value_mappings._writes(v, text)]
        if written and value not in written:
            return None
        beside = {n for v, n in others.items() if value_mappings._writes(v, text)}
        pairs = value_mappings._pairs_given(value_mappings.pieces([text]), written)
        for v in self.values:
            for start in reversed(value_mappings._spans(v, text)):
                text = text[:start] + " " + text[start + len(v.strip()) :]
        said = set(pairs.get(value, ())) or value_mappings._written_in(text)
        if not said and not beside and self._left_out():
            return None
        if len(said) != 1 or beside - said:
            raise Unread
        return next(iter(said))

    def _left_out(self) -> bool:
        """Whether their words are the pick that leaves the values out (_asking), as it was
        offered in any language."""
        said = {"word": self.name, "values": _quoted(self.values), "options": ""}
        picks = (
            asked(kind, language=language, **said)
            for kind in ("unnumbered_out", "unnumbered_out_meant")
            for language in LANGUAGE_NAMES
        )
        words = _name(self.words)
        return any(_name(pick) in words for pick in picks)


class Unread(ValueError):
    """A reply that gives a value its number in words the code does not read as one."""


def told_values(snapshot: KnowledgeSnapshot) -> list[_Told]:
    """The replies the conversation, or the project, keeps of values with no number."""
    return [
        _Told(word[0], tuple(word[1]), t.term, t.source, t.meaning)
        for t in snapshot.terms
        if (word := _of_word(t.term)) is not None
    ]


def with_numbers(
    d: HeldDefinition, told: Sequence[_Told], snapshot: KnowledgeSnapshot
) -> HeldDefinition:
    """`d` with each value a scale of it gives no number read as the one a person gave it, said
    as theirs (open_classes.told_notes); held in its words alone where theirs are not read."""
    from core.query.plan.held import case_mapping

    used: dict[str, HeldDefinition] = {}
    unread = False

    def added(scale: Mapped) -> list[MappedNumber]:
        nonlocal unread
        if scale.otherwise is not None:
            return []
        names = _names(snapshot, scale.table, scale.column)
        has = {_key(pair.value) for pair in scale.numbers}
        given = {pair.value: pair.number for pair in scale.numbers}
        found: list[MappedNumber] = []
        for one in told:
            if _name(one.name) not in names:
                continue
            for value in one.values:
                if _key(value) in has or any(pair.value == value for pair in found):
                    continue
                try:
                    number = one.number(value, given)
                except Unread:
                    unread = True
                    continue
                if number is not None:
                    found.append(MappedNumber(value=value, number=number))
                    used[one.word] = HeldDefinition(
                        id=held_id(one.source, one.word),
                        term=one.word,
                        kind="figure",
                        table=scale.table,
                        figure=Expression(number=number),
                        words=one.words,
                        whole=True,
                    )
        return found

    def filled(x: Any) -> Any:
        if isinstance(x, Mapped) and (more := added(x)):
            return x.model_copy(update={"numbers": [*x.numbers, *more]})
        if isinstance(x, Case) and (scale := case_mapping(x)) is not None:
            branches = [
                CaseBranch(
                    when=Condition(
                        table=scale.table,
                        column=scale.column,
                        via=scale.via,
                        op="=",
                        value=pair.value,
                    ),
                    then=Expression(number=pair.number),
                )
                for pair in added(scale)
            ]
            if branches and len(x.branches) + len(branches) <= CASE_BRANCHES:
                return x.model_copy(update={"branches": [*x.branches, *branches]})
            return x
        if isinstance(x, BaseModel):
            update = {
                name: new
                for name in type(x).model_fields
                if (new := filled(old := getattr(x, name))) is not old
            }
            return x.model_copy(update=update) if update else x
        if isinstance(x, list):
            items = [filled(v) for v in x]
            return items if any(a is not b for a, b in zip(items, x, strict=True)) else x
        return x

    found = cast(HeldDefinition, filled(d))
    if unread:
        return d.model_copy(update={"whole": False})
    if found is d:
        return d
    found._told = (*d._told, *used.values())
    return found


# The number a person's question gives a value itself.


def _scales(x: Any) -> Iterator[Mapped]:
    """Every scale with no number for every other value that `x` reads a column by."""
    from core.query.plan.held import case_mapping

    if isinstance(x, Mapped):
        scale: Mapped | None = x
    else:
        scale = case_mapping(x) if isinstance(x, Case) else None
    if scale is not None and scale.otherwise is None:
        yield scale
    if isinstance(x, BaseModel):
        for name in type(x).model_fields:
            yield from _scales(getattr(x, name))
    elif isinstance(x, list):
        for each in x:
            yield from _scales(each)


def _own_words(snapshot: KnowledgeSnapshot) -> list[str]:
    from core.query.told_parts import asked_words, in_hand

    return [*asked_words(), *(t.words for t in in_hand(snapshot, documents=False))]


def with_said(
    held: Mapping[str, HeldDefinition],
    specs: Iterable[QuerySpec | None],
    snapshot: KnowledgeSnapshot,
) -> dict[str, HeldDefinition]:
    """`held` with each value a scale of theirs gives no number read as `specs` write it, where
    they write that scale whole and the person's own words say the number of that value alone
    (value_mappings.own_pairs): said as theirs, as a reply is (with_numbers)."""
    told: list[_Told] = []
    words = value_mappings.pieces(_own_words(snapshot))
    for scale in chain.from_iterable(_scales(spec) for spec in specs if spec is not None):
        pairs = tuple((pair.value, pair.number) for pair in scale.numbers)
        written = value_mappings.Mapping(scale.column, scale.table, pairs)
        for value, number in sorted(value_mappings.own_pairs(written, words)):
            piece = next(p for p in words if value_mappings.writes_both(value, number, p))
            word = word_of(_label(snapshot, scale), [value])
            told.append(_Told(scale.column, (value,), word, "question", piece, pairs))
    if not told:
        return dict(held)
    return {i: with_numbers(d, told, snapshot) for i, d in held.items()}


def _label(snapshot: KnowledgeSnapshot, scale: Mapped) -> str:
    columns = (c for t in snapshot.tables if t.id == scale.table for c in t.columns)
    return next((c.label for c in columns if c.name == scale.column and c.label), scale.column)


def unsaid(spec: QuerySpec, held: Mapping[str, HeldDefinition], snapshot: KnowledgeSnapshot) -> str:
    """What the writer is told of a definition it refers to that gives a value of its column no
    number, where the person's words write that value with one: whether the number is the
    value's is the writer's to read. "" where there is none."""
    from core.query.plan.held import referenced

    words = value_mappings.pieces(_own_words(snapshot))
    columns = {(t.id, c.name): c for t in snapshot.tables for c in t.columns}
    said: dict[str, None] = {}
    for d in (held[i] for i in dict.fromkeys(referenced(spec)) if i in held):
        for scale in _scales(d):
            column = columns.get((scale.table, scale.column))
            if column is None:
                continue
            pairs = tuple((pair.value, pair.number) for pair in scale.numbers)
            read = value_mappings.Mapping(scale.column, scale.table, pairs)
            values = [v for v, _ in pairs]
            for value in _uncovered(column, read, column.values or []):
                every = [*values, *(column.values or [])]
                numbers = value_mappings.numbers_beside(value, every, words)
                if numbers:
                    shown = ", ".join(f"{n:g}" for n in sorted(numbers))
                    said[
                        f"- '{d.term}'의 정의에는 '{value}'의 수가 없는데, 질문은 '{value}'을(를) "
                        f"수({shown})와 함께 말했습니다. 그 값의 수를 말한 것이면 "
                        f'{{"definition": "{d.id}"}} 자리에 정의의 식을 직접 쓰고 '
                        f"'{value}'에 그 수를 넣으세요. 다른 것을 말한 수면 그대로 두세요."
                    ] = None
    return "[held.value_unsaid] 정의에 수가 없는 값이 있습니다:\n" + "\n".join(said) if said else ""
