"""Whose rows a document's calculation gathers, held to its words, and written as a question
writes the same.

"A belt is hot when its average heat is over 80" and "the average of each site's total cost"
are of a number each thing has by itself, made of its many rows: a reading writes it as
EACH(column, aggregate) (core.query.written_sql), the column saying how the rows are gathered.
One row of a table is of a belt, of a site and of whoever looked at it, and gathered by another
of them a number is another number though all the rest of it is right. So the column is held to
the words as what is written in it is (`gathered`):

- it says which of something a row is of, by a key or a code. By one that every row has its own
  of, nothing is gathered;
- the words name that thing, by what the knowledge calls it, before they name another the same
  rows are of: the definition's own words (of a number, with those of the definitions they
  name: "the average load of the machines" and "a load is ..."), then the rules it carries
  out. Of rows that are of one thing alone they need not, where they name nothing else that
  could gather them;
- a word that ends in what a thing is called says it is one ("a busy machine", "a multi-site
  customer"): what is kept is those things, or what each of them has one of;
- of several relations between the rows and the thing, which one is meant is the words' to
  tell, by the name of the column it goes by ("of each payer"), or by the word it has where
  another's has another ("whoever decorated it": the decorating potter, not the shaping one).
  Those that have reached one row so far (plan/same_rows.py) are one, and the number is of the
  thing by its own key: once they part, which is meant is asked.

What is held is what a question writes for it (core.query.held.HeldDefinition): rows elsewhere
that the things are kept by, and a query of one row for each thing for a number made of theirs.
What the rows elsewhere come to that is no one aggregate of a column of theirs (the average of
two scores added up, the share of them that failed) is made of figures, which no question writes
by itself (spec.RowsHaving), and so are things the rows say nothing of but the row each belongs to
does (the lines of an order, by its customer). Of a number of rows, what is so of none (never
checked, fewer than three) is so of a thing no row is of: it is one whose rows do not come to the
opposite.

What stands beside such a limit is of the thing's own row. Of a value each of its many rows has
its own of, whether one such row is enough or all have to be so is asked.

A limit that not every thing has to pass is one of the conditions of the thing's row, where the
words put it (`in_place`): one of two that are enough, one of those a class is told by. And so is
every limit of a word told anew of each month, by that month's rows (`Anew`): which month it is of
is said beside each, and of which month it is asked a question says (definition table held.anew).
"""

import math
import re
from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass
from itertools import permutations
from os.path import commonprefix
from typing import Literal, NamedTuple

from pydantic import BaseModel

from core.knowledge.counted import one_per_row
from core.knowledge.document_definitions import _PARTICLES, CalculationLack, said_at
from core.knowledge.labels import labelled, name_words, note_names
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot
from core.knowledge.semantics import _norm
from core.query.plan.expression import exact
from core.query.plan.held import _rewritten
from core.query.same_figures import conditions_alike, measures_alike
from core.query.spec import (
    Between,
    ColumnRef,
    CompareOp,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    ElapsedTime,
    Expression,
    InnerQuery,
    Labels,
    Measure,
    Moment,
    QuerySpec,
    RowsHaving,
    RowsIn,
    condition_columns,
    things_asked,
)
from core.query.subjects import own_key
from core.query.written_sql import (
    _COMES_TO,
    _COUNTS,
    _OPPOSITE,
    OVER,
    Each,
    Limit,
    any_or_none,
    formula_of,
    limit_of,
    met_by_none,
    of_no_row,
    passes,
    told_by_none,
)

type Rows = Condition | ConditionTree

# The letters that may be a word by themselves (店, 방), and those that beside one make another
# word of it.
_ONE_LETTER = re.compile(r"[가-힣々\u3400-\u9fff\uf900-\ufaff]")
_BESIDE = r"[0-9a-z가-힣々\u3400-\u9fff\uf900-\ufaff]"


class Words(NamedTuple):
    """What a calculation is read by: the word defined and what says of it."""

    word: str
    # The definition's own words; those with the words of the definitions it names; and with
    # the rules it carries out too.
    own: str
    named: str
    whole: str

    def nearest(self, first: str) -> tuple[str, str]:
        """What names a thing before the rest does: the word and `first`, then all of them."""
        return f"{self.word}\n{first}", f"{self.word}\n{self.whole}"


class Anew(NamedTuple):
    """Of each of which a thing is told anew, by its rows of that one alone, and by the table those
    rows are of the date that says which one a row is of."""

    each: Literal["day", "week", "month"]
    dates: Mapping[str, str]


@dataclass(frozen=True)
class Gathered:
    """A calculation of the rows of each thing as a question writes it: the rows elsewhere its
    things are kept by (`table`: whose rows the things are), one for each limit in their order,
    or the query of each a number is made over (`table`: whose rows it gathers). Where it is none
    there is no table, and either
    what of it does not hold to the words (`told`, each by its code), or what its owner is to
    say or no spec has (`lacks`)."""

    table: str = ""
    rows_in: tuple[RowsIn, ...] = ()
    over: InnerQuery | None = None
    told: tuple[tuple[str, str], ...] = ()
    lacks: CalculationLack | None = None


def gathered(
    view: KnowledgeSnapshot,
    limits: Sequence[Limit],
    own: Rows | None,
    over: Each | None,
    made: Sequence[Measure],
    words: Words,
    *,
    classes: bool = False,
    anew: Anew | None = None,
) -> Gathered:
    """What a reading of the rows of each thing is: the `limits` its things are held to and the
    condition of their `own` row beside them, or the measures `made` of the number of each
    (`over`). `classes`: the limits and the conditions are of the classes the word puts the
    things in, and no name of theirs. `anew`: of each of which the word is told anew."""
    if over is not None:
        return _made(view, over, made, words)
    return _kept(view, limits, own, words, classes, anew)


def _kept(
    view: KnowledgeSnapshot,
    limits: Sequence[Limit],
    own: Rows | None,
    words: Words,
    classes: bool,
    anew: Anew | None,
) -> Gathered:
    """The things whose rows come to what the limits say: all of them the rows of one table."""
    whose: list[str] | None = None
    for limit in limits:
        rows, by = _rows_of(limit.of), limit.of.by
        if (astray := _of_no_thing(view, rows, by)) is not None:
            return Gathered(told=(astray,))
        said = _first_said(view, rows, by, words.nearest(words.own))
        if unsaid := _unsaid(view, limit.of, said, words):
            return Gathered(told=tuple(unsaid))
        things = _things(view, rows, by, said)
        whose = things if whose is None else [t for t in whose if t in things]
        if not whose:
            return Gathered(lacks=CalculationLack(name=limit.of.sql, why="operation"))
    [table, *more] = whose or [""]
    many = dict.fromkeys(_rows_of(x.of) for x in limits).keys()
    told_by: list[ColumnRef | None] = []
    for limit in limits:
        rows, by = _rows_of(limit.of), limit.of.by
        which = None if more else _relation_told(view, rows, by, table, words.nearest(words.own))
        if more or not (which or _by_one_relation(view, rows, by, table)):
            return Gathered(lacks=_which(view, rows, table))
        told_by.append(which)
    told = [] if classes else _of_another(view, words.word, table, many)
    if told := [*told, *_of_many_rows(view, own, table, many)]:
        return Gathered(told=tuple(told))
    kept: list[RowsIn] = []
    for limit, which in zip(limits, told_by, strict=True):
        if (elsewhere := _rows_in(view, limit, table, which)) is None:
            return Gathered(lacks=CalculationLack(name=limit.of.sql, why="operation"))
        if anew is not None:
            of_one = {"date": anew.dates[elsewhere.table], "grain": anew.each, "after": 0}
            elsewhere = elsewhere.model_copy(update=of_one)
        kept.append(elsewhere)
    return Gathered(table=table, rows_in=tuple(kept))


def _made(view: KnowledgeSnapshot, each: Each, made: Sequence[Measure], words: Words) -> Gathered:
    """A number made of each thing's own: over the query of each."""
    rows, by = _rows_of(each), each.by
    if (astray := _of_no_thing(view, rows, by)) is not None:
        return Gathered(told=(astray,))
    # A key of their own names every one of the things, and one of no row has none of them: 0.
    # The query of each has only those with a row (definition table over.population).
    if by.table != rows and any(
        told_by_none(each.measures[: int(m.column[1:]) + 1], m.aggregation)
        for m in made
        if m.table == OVER and m.column is not None
    ):
        return Gathered(lacks=CalculationLack(name=each.sql, why="operation"))
    by_whom = words.nearest(words.named)
    said, whose = _first_said(view, rows, by, by_whom), by
    if unsaid := _unsaid(view, each, said, words):
        return Gathered(told=tuple(unsaid))
    things = _things(view, rows, by, said) if by.table == rows else []
    for thing in things:
        if _alone(view, rows, thing) or _by_name(view, rows, by, thing, by_whom):
            continue
        if not _one_relation(view, rows, thing):
            return Gathered(lacks=_which(view, rows, thing))
        if len(things) == 1:
            whose = ColumnRef(table=thing, column=own_key(view.table(thing)) or "")
    key = {"table": whose.table, "column": whose.column, "via": whose.via}
    query = InnerQuery(
        measures=[_labelled(view, m, words.word) for m in each.measures],
        dimensions=[Dimension.model_validate(key | {"label": _called(view, by, said)})],
        filters=[Condition.model_validate(key | {"op": "is not null"})],
    )
    return Gathered(table=rows, over=query)


# ---- which thing ---------------------------------------------------------------------


def _rows_of(each: Each) -> str:
    """The table whose rows are gathered: that of its figures, which stand on one."""
    return next(m.table for m in each.measures if m.table)


def _column(view: KnowledgeSnapshot, table: str, name: str) -> ColumnKnowledge | None:
    return next((c for c in view.table(table).columns if c.name == name), None)


def _refers(view: KnowledgeSnapshot, table: str) -> dict[str, list[str]]:
    """The columns of a table that say which of something a row is of, each with the other
    tables whose own key it holds: none, where a concept or the column's role alone says so."""
    from core.query.plan.resolve_fields import _joins_n1

    of = view.table(table)
    found: dict[str, list[str]] = {c.name: [] for c in of.columns if c.role == "identifier"}
    if (key := own_key(of)) is not None:
        found.setdefault(key, [])
    for join in _joins_n1(view, table):
        [(child, parent), *more] = join.pairs
        if not more and own_key(view.table(join.parent_table)) == parent:
            owners = found.setdefault(child, [])
            owners += [join.parent_table] if join.parent_table not in owners else []
    for concept in view.concepts:
        for b in concept.bindings:
            if b.table == table and b.aligned and len(b.columns) == 1:
                found.setdefault(b.columns[0], [])
    return found


def _whose_key(view: KnowledgeSnapshot, table: str, column: str) -> list[str]:
    """The tables a column holds the own key of, its own among them."""
    its_own = [table] if own_key(view.table(table)) == column else []
    return [*its_own, *(t for t in _refers(view, table).get(column, []) if t != table)]


def _one_a_row(view: KnowledgeSnapshot, table: str, column: str) -> bool:
    """Whether a column is the key of a table's rows. Not one that only holds a value a row so
    far: a reference may."""
    of = view.table(table)
    return of.key_verified and of.key_columns == [column]


def _of_no_thing(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> tuple[str, str] | None:
    """Why a column gathers the rows of no thing: it says which of nothing (a time, a size), or
    each row has its own."""
    name = view.table(by.table).name
    column = _column(view, by.table, by.column)
    if by.column not in _refers(view, by.table) and (column is None or column.role != "code"):
        return (
            "thing_unknown",
            "EACH begins with the column whose value says which thing a row is of, a key or a "
            f"code, and {name}.{by.column} is none",
        )
    if by.table == rows and _one_a_row(view, rows, by.column):
        return (
            "thing_of_one_row",
            f"each row of {name} has a {by.column} of its own, so EACH gathers nothing by it: a "
            "number of one row is written as it is, and one made of a thing's many rows by the "
            "column that says which thing they are of",
        )
    return None


def _written(*said: str) -> set[str]:
    """The names given, one of the database as words too ("payer_id", "payer id")."""
    return {form for w in said if w.strip() for form in (w, w.replace("_", " "))}


def _concept_names(concept: Concept) -> set[str]:
    forms = [w for f in concept.i18n.values() for w in (f.label, *f.synonyms)]
    return _written(concept.name, concept.label, *concept.synonyms, *forms)


def _column_names(view: KnowledgeSnapshot, table: str, name: str) -> set[str]:
    """What a column by itself is called; its name in the database too, where that is more than
    one word ("payer_id"): every table has an "id"."""
    if (column := _column(view, table, name)) is None:
        return set()
    forms = [w for f in column.i18n.values() for w in (f.label, *f.synonyms)]
    its_own = column.name if len(name_words(column.name)) > 1 else ""
    return _written(its_own, column.label, *column.synonyms, *forms)


def _row_names(view: KnowledgeSnapshot, table: str) -> set[str]:
    """What a row of a table is called: the concept its rows are, else the table's own name."""
    of = view.table(table)
    its = [
        c
        for c in view.concepts
        if any(b.identity and b.table == table and b.columns == [own_key(of)] for b in c.bindings)
    ]
    return {w for c in its for w in _concept_names(c)} or _table_names(view, table)


def _table_names(view: KnowledgeSnapshot, table: str) -> set[str]:
    of = view.table(table)
    forms = [w for f in of.i18n.values() for w in (f.label, *f.synonyms)]
    return _written(of.label, of.name, *forms)


def _bound(view: KnowledgeSnapshot, table: str, column: str) -> list[Concept]:
    """The concepts a column says which of."""
    return [
        c
        for c in view.concepts
        if any(b.aligned and b.table == table and b.columns == [column] for b in c.bindings)
    ]


def _names(view: KnowledgeSnapshot, table: str, column: str) -> set[str]:
    """What the thing a column says which of may be called: as its concepts are, as the rows are
    whose own key it holds, and as the column is."""
    names = {w for c in _bound(view, table, column) for w in _concept_names(c)}
    names |= {w for t in _whose_key(view, table, column) for w in _row_names(view, t)}
    return names | _column_names(view, table, column)


def _on_the_way(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> dict[str, list[str]]:
    """The tables whose rows say which thing each row gathered is of where it has no column of
    its own for that (the order of a line, of whose customer the line is), in order, each with
    the columns the thing's own key is read by from there."""
    from core.query.plan.resolve_tables import relationships

    if by.table == rows:
        return {}
    chains = [c for group in relationships(view, rows, by.table) for c in group]
    passed = {j.child_table: list[str]() for c in chains for j in c if j.child_table != rows}
    if own_key(view.table(by.table)) != by.column:
        return passed | {by.table: []}
    for last in (c[-1] for c in chains if c[-1].child_table in passed):
        passed[last.child_table] += [column for column, _ in last.pairs]
    return passed


def _gathers(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> list[tuple[str, str]]:
    """The columns that say of each of the rows gathered what `by` says: itself, or where it is
    the things' own key those that hold it, of the rows or of the row each belongs to. Of several
    of the rows, each another relation, it is the one `by` is told to be read through, or none."""
    if by.table == rows or own_key(view.table(by.table)) != by.column:
        return [(by.table, by.column)]
    if not by.via and not _alone(view, rows, by.table):
        return []
    held = {c for j in view.joins if j.id in by.via[:1] for c, _ in j.pairs}
    found = [
        (rows, c)
        for c in _refers(view, rows)
        if by.table in _whose_key(view, rows, c) and (not by.via or c in held)
    ]
    return found or [(t, c) for t, columns in _on_the_way(view, rows, by).items() for c in columns]


def _called_by(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> set[str]:
    """What the things the rows are gathered by may be called."""
    of_theirs = [_column_names(view, t, c) for t, c in _gathers(view, rows, by)]
    return _names(view, by.table, by.column).union(*of_theirs)


def _others(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> list[tuple[str, str]]:
    """The other columns that say which of something each of the rows gathered is of, theirs and
    those of the rows that say whose they are: none they are gathered by, nor the key every row
    has its own of."""
    own = _gathers(view, rows, by)
    return [
        (t, c)
        for t in (rows, *_on_the_way(view, rows, by))
        for c in _refers(view, t)
        if (t, c) not in own and not _one_a_row(view, t, c)
    ]


def _first_said(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, words: Sequence[str]
) -> set[str]:
    """What the words call the things the rows are of, in the first of `words` that names any."""
    each = [_called_by(view, rows, by)]
    return _said(view, each + [_names(view, t, c) for t, c in _others(view, rows, by)], words)


def _said(view: KnowledgeSnapshot, names: Iterable[Set[str]], words: Sequence[str]) -> set[str]:
    """Which of `names` the first of `words` says that says any."""
    from core.query.definition_choice import definitions_said

    every = sorted(set[str]().union(*names))
    said, short = definitions_said(view, every), [n for n in every if _ONE_LETTER.fullmatch(n)]
    each = ({*said(text), *(n for n in short if _letter_said(n, text))} for text in words)
    return next((found for found in each if found), set())


def _letter_said(name: str, text: str) -> bool:
    """Whether a text says a name of one letter: a word where no letter stands beside it that
    makes another of it ("窯" of 窯ごと, not of 窯業)."""
    alone = rf"(?<!{_BESIDE}){name}(?:{_PARTICLES})?(?!{_BESIDE})"
    return re.search(alone, _norm(text)) is not None


def _unsaid(
    view: KnowledgeSnapshot, each: Each, said: Set[str], words: Words
) -> list[tuple[str, str]]:
    """That the words name another thing than the one the rows are gathered by, or none where
    it is not the only one."""
    rows, by = _rows_of(each), each.by
    others = _others(view, rows, by)
    if _called_by(view, rows, by) & said:
        return []
    if not others and by.column in _refers(view, by.table):
        kept_by = [f for m in each.measures for f in m.filters]
        read = {c for f in kept_by for c in condition_columns(f)}
        read |= {c for m in each.measures for c in _made_from(m)}
        if not _said(view, _kinds(view, rows, by, read), words.nearest(words.whole)[:1]):
            return []
    named = [
        f"{view.table(t).name}.{c} ({', '.join(sorted(names))})"
        for t, c in others
        if (names := _names(view, t, c) & said)
    ]
    told = f"tell of another thing: {'; '.join(named)}" if named else "do not tell of that thing"
    return [
        (
            "thing_unsaid",
            f"EACH gathers the rows by {view.table(by.table).name}.{by.column} "
            f"({_called(view, by, said)}), and the words {told}. It begins with the column of "
            "the thing the words give the number to; where the catalog has none for it, that "
            "goes to `missing`",
        )
    ]


def _kinds(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, read: Set[tuple[str, str]]
) -> list[set[str]]:
    """What else the rows could be gathered by than the one thing they refer to is called: each
    of their columns, and of the rows they lead to, that says of what kind something is, and
    those rows themselves. None the calculation reads: it says which rows count."""
    from core.query.plan.resolve_tables import candidate_paths

    whose = {by.table, *_whose_key(view, by.table, by.column)}
    led_to = [t.id for t in view.tables if t.id != rows and candidate_paths(view, rows, t.id)]
    names = [_row_names(view, t) for t in led_to if t not in whose]
    return names + [
        _column_names(view, t, c.name)
        for t in (rows, *led_to)
        for c in view.table(t).columns
        if c.role not in ("measure", "time")
        and (t, c.name) not in {(by.table, by.column), *read}
        and not _one_a_row(view, t, c.name)
    ]


def _things(view: KnowledgeSnapshot, rows: str, by: ColumnRef, said: Set[str]) -> list[str]:
    """The tables whose rows are the things and whose own key the rows gathered hold, or the row
    each belongs to, not the table gathered itself (what its rows come to by another of its
    columns no spec has). Of several, those the words name, then those the column is named for,
    then those with one row a thing."""
    from core.query.plan.resolve_tables import candidate_paths

    if by.table != rows and not candidate_paths(view, rows, by.table):
        return []
    its_own = by.table != rows and own_key(view.table(by.table)) == by.column
    owners = [by.table] if its_own else _whose_key(view, by.table, by.column)
    found = [t for t in owners if t != rows]
    if len(found) < 2:
        return found
    found = [t for t in found if _row_names(view, t) & said] or found
    column = "\n".join(_column_names(view, by.table, by.column))
    found = [t for t in found if _said(view, [_table_names(view, t)], [column])] or found
    return [t for t in found if len(view.table(t).key_columns) == 1] or found


def _of_another(
    view: KnowledgeSnapshot, word: str, things: str, rows: Set[str]
) -> list[tuple[str, str]]:
    """That the word defined ends in what another thing is called than the ones kept, one that
    has no one of these to be told by ("a risky site", by the downtime of each machine)."""
    from core.query.plan.resolve_tables import candidate_paths

    its = _ends_in(view, word)
    if not its or any(t == things or t in rows or candidate_paths(view, t, things) for t in its):
        return []
    shown = note_names(view)
    return [
        (
            "thing_of_another",
            f"{word!r} names one of {shown[its[0]]}, and EACH keeps some of {shown[things]}, of "
            "which one of those may have many, or none. Gather the rows by the thing the word "
            "names, or ask in `missing` how it is told by these",
        )
    ]


def _ends_in(view: KnowledgeSnapshot, word: str) -> list[str]:
    """The tables a row of which is called what a word ends in, by the longest such name: a
    compound names what it is last, in each of the languages."""
    from core.query.definition_choice import word_forms

    found: dict[str, int] = {}
    for form in word_forms(word):
        for table in (t for t in view.tables if own_key(t) is not None):
            for name in _row_names(view, table.id):
                if _ONE_LETTER.fullmatch(name) and not _letter_said(name, form):
                    continue
                at = said_at(view, name, form, names={})
                if at is not None and at[1] == len(_norm(form)):
                    found[table.id] = max(found.get(table.id, 0), at[1] - at[0])
    return [t for t, length in found.items() if length == max(found.values())]


# ---- by which relation ---------------------------------------------------------------


def _alone(view: KnowledgeSnapshot, rows: str, things: str) -> bool:
    """Whether no more than one relation ties the rows to the things."""
    from core.query.plan.resolve_fields import _by_own_key

    return len(_by_own_key(view, rows, things)) < 2


def _one_relation(view: KnowledgeSnapshot, rows: str, things: str) -> bool:
    """Whether the rows are tied to the things by one relation, or by several that have all
    reached one row: what a plan ties them by (plan/resolve_fields._tied)."""
    from core.query.plan.resolve_fields import _one_of_several

    if _alone(view, rows, things):
        return True
    return _one_of_several(view, QuerySpec(answerable=True), rows, things) is not None


def _by_one_relation(view: KnowledgeSnapshot, rows: str, by: ColumnRef, things: str) -> bool:
    """Whether the rows are tied to the things by one relation (_one_relation), and it is the one
    `by` is of: where a row says by itself whose it is, a column of theirs; where only the row it
    belongs to does, the one way there is to that."""
    from core.query.plan.resolve_tables import relationships

    if _tied(view, rows, things):
        return by.table in (rows, things) and _one_relation(view, rows, things)
    ways = relationships(view, rows, things)
    if len(ways) != 1:
        return False
    told = {(chain[-1].child_table, column) for chain in ways[0] for column, _ in chain[-1].pairs}
    return by.table == things or (by.table, by.column) in told


def _tied(view: KnowledgeSnapshot, rows: str, things: str) -> bool:
    """Whether the rows themselves hold the things' own key."""
    from core.query.plan.resolve_fields import _by_own_key

    return bool(_by_own_key(view, rows, things))


def _by_name(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, things: str, words: Sequence[str]
) -> bool:
    """Whether the words tell the column the rows are gathered by from the others that refer to
    the same things, by its name (told_by_name)."""
    from core.query.plan.resolve_fields import _by_own_key

    theirs = {j.pairs[0][0] for j in _by_own_key(view, rows, things)} - {by.column}
    return told_by_name(view, rows, by.column, theirs, words)


def _relation_told(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, things: str, words: Sequence[str]
) -> ColumnRef | None:
    """The column of the rows by which each is of its thing, where several of theirs say one and
    the words tell which is meant: the one they are gathered by, or that of the relation the
    things' own key is read through."""
    if _alone(view, rows, things):
        return None
    column = by.column if by.table == rows else _goes_by(view, by.via)
    whose = ColumnRef(table=rows, column=column or "")
    return whose if column and _by_name(view, rows, whose, things, words) else None


def _goes_by(view: KnowledgeSnapshot, via: Sequence[str]) -> str | None:
    """The one column a relation of one step goes by."""
    pairs = [pair for j in view.joins if [j.id] == [*via] for pair in j.pairs]
    return pairs[0][0] if len(pairs) == 1 else None


def told_relation(view: KnowledgeSnapshot, via: Sequence[str], said: str) -> bool:
    """Whether the words quoted for a relation tell it from the others there are between the same
    two tables, by the name of the column it goes by (told_by_name)."""
    column, its = _goes_by(view, via), next((j for j in view.joins if [j.id] == [*via]), None)
    if column is None or its is None:
        return False
    between = (its.child_table, its.parent_table)
    beside = [j for j in view.joins if (j.child_table, j.parent_table) == between and j != its]
    others = {_goes_by(view, [j.id]) for j in beside} - {column}
    if not others or None in others:
        return False
    return told_by_name(view, its.child_table, column, [c for c in others if c], [said])


def told_by_name(
    view: KnowledgeSnapshot, table: str, column: str, others: Iterable[str], words: Sequence[str]
) -> bool:
    """Whether the words tell a column from `others` of its table: by a name none of those has,
    or, where they say no such name, by the one word it has where another's name has another
    ("whoever decorated it": the decorating potter, beside the shaping potter)."""
    names = {c: _column_names(view, table, c) for c in (column, *others)}
    shared = {w for a, b in permutations(names.values(), 2) for w in a & b}
    if said := _said(view, [each - shared for each in names.values()], words):
        return said <= names[column]
    apart = [_apart(names[column], theirs) for c, theirs in names.items() if c != column]
    for text in words:
        each = [
            tuple(any(_family_said(pair[side], text) for pair in pairs) for side in (0, 1))
            for pairs in apart
        ]
        if any(map(any, each)):  # (told from every other: its own word, and not theirs)
            return all(told == (True, False) for told in each)
    return False


# How many letters two words of a Latin script begin with alike to be of one family (decorated,
# decorating), and how many more either may have.
_ALIKE, _ENDING = 5, 3
_WRITTEN_TOGETHER = re.compile(r"[가-힣ぁ-ヿ々\u3400-\u9fff\uf900-\ufaff]")


def _apart(names: Set[str], others: Set[str]) -> set[tuple[str, str]]:
    """The words two columns' names are told apart by, each beside the other's: of two names alike
    in every word but one, those two, less what both begin and end with where the script writes
    words together (도착항 and 출발항: 도착 and 출발)."""
    found = set[tuple[str, str]]()
    for own, theirs in ((_norm(a).split(), _norm(b).split()) for a in names for b in others):
        if len(own) != len(theirs):
            continue
        differ = [(a, b) for a, b in zip(own, theirs, strict=True) if a != b]
        if len(differ) == 1:
            found.add(_less_alike(*differ[0]))
    return found


def _less_alike(a: str, b: str) -> tuple[str, str]:
    if not (_WRITTEN_TOGETHER.search(a) and _WRITTEN_TOGETHER.search(b)):
        return a, b
    while min(len(a), len(b)) > 2 and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    while min(len(a), len(b)) > 2 and a[0] == b[0]:
        a, b = a[1:], b[1:]
    return a, b


def _family_said(word: str, text: str) -> bool:
    """Whether a text says a word, or in a Latin script one of its family. A letter or two of
    one say nothing by themselves."""
    said = _norm(text)
    if _WRITTEN_TOGETHER.search(word):
        return len(word) > 1 and word in "".join(said.split())
    if len(word) < 3 or not word.isalpha():
        return False
    return any(_one_family(word, other) for other in re.findall(r"[^\W\d_]+", said))


def _one_family(a: str, b: str) -> bool:
    alike = len(commonprefix([a, b]))
    return a == b or (alike >= _ALIKE and max(len(a), len(b)) - alike <= _ENDING)


def _which(view: KnowledgeSnapshot, rows: str, things: str) -> CalculationLack:
    name = f"{view.table(rows).name} → {view.table(things).name}"
    return CalculationLack(name=name, why="which_join")


# ---- as a question writes it ---------------------------------------------------------


def _of_many_rows(
    view: KnowledgeSnapshot, own: Rows | None, things: str, rows: Set[str]
) -> list[tuple[str, str]]:
    """What stands beside the limits and is read on no row of the thing's own, nor on one its row
    reaches."""
    from core.query.plan.resolve_tables import candidate_paths

    many = [
        f"{view.table(t).name}.{c}"
        for t, c in dict.fromkeys([] if own is None else condition_columns(own))
        if t in rows or (t != things and not candidate_paths(view, things, t))
    ]
    if not many:
        return []
    return [
        (
            "thing_of_many_rows",
            f"beside EACH a condition is of the thing's own row, here of "
            f"{view.table(things).name}, and {', '.join(many)} is of its many rows: whether one "
            "such row is enough, all have to be so, or another way is meant is asked in "
            "`missing`",
        )
    ]


def _rows_in(
    view: KnowledgeSnapshot, limit: Limit, things: str, told_by: ColumnRef | None = None
) -> RowsIn | None:
    """The rows elsewhere a limit keeps its things by, None where no spec keeps the same. What is
    so of a thing no row is of (a number of rows under 3) is so of the things whose rows do not
    come to its opposite; a limit that only says there is any row has no number to come to, but
    where the words tell by which of their columns the rows are of it (`told_by`): how many."""
    each, rows = limit.of, _rows_of(limit.of)
    figures = [_of_rows(view, m) for m in each.figures()]
    # The rows the thing is told by are those every figure counts, by conditions of their own.
    shared = [c for c in figures[0].filters if all(c in m.filters for m in figures)]
    kept = [c for c in shared if isinstance(c, Condition) and c.table == rows]
    none = met_by_none(limit)
    if len(kept) < len(shared) and _filled(limit) != none:
        return None
    present, op = not none, _OPPOSITE[limit.op] if none else limit.op
    comes_to: dict[str, object] = {"op": op, "value": limit.value}
    [m, *more] = [x.model_copy(update={"filters": _but(x.filters, kept)}) for x in figures]
    by_itself = each.measures[-1].derive is None and _tied(view, rows, things) and not told_by
    if by_itself and m.expression is None and not m.filters and m.aggregation in _COMES_TO:
        # One aggregate of a column of theirs, as a question writes it.
        aggregation, column, any_row = m.aggregation, m.column, any_or_none(limit)
        if column is not None and (aggregation == "count" or (aggregation in _COUNTS and any_row)):
            held = Condition(table=rows, column=column, op="is not null")
            kept += [held] if held not in kept else []
        column = None if aggregation == "count" else column
        having = None if any_row else comes_to | {"aggregation": aggregation, "column": column}
    else:
        derive = each.measures[-1].derive
        having = comes_to | {
            "aggregation": "made",
            "figures": [
                x.model_dump(include={"aggregation", "column", "expression", "filters"})
                for x in (m, *more)
            ],
            "formula": None if derive is None else formula_of(derive),
            "by": told_by or (None if _tied(view, rows, things) else each.by),
        }
    return RowsIn(
        table=rows,
        subject=things,
        filters=kept,
        present=present,
        within="ever" if each.ever else "question",
        having=None if having is None else RowsHaving.model_validate(having),
    )


# What a condition of a thing, or the classes it is told by, is where there is any.
type Told = Rows | Labels


def in_place[T: Told | None](of: T, kept: Sequence[RowsIn]) -> T:
    """A condition, or classes, with the rows elsewhere its limits keep things by (`gathered`), each
    where its reader left the place of the limit (written_sql.limit_of)."""

    def held(_: str, x: Expression | Rows, __: bool) -> Rows | None:
        if not isinstance(x, ConditionTree) or x.thing_rows is None:
            return None
        return ConditionTree(thing_rows=kept[limit_of(x.thing_rows)])

    found: T = _rewritten(of, held)
    return found


def by_all(of: Told | None, kept: Sequence[RowsIn]) -> list[RowsIn]:
    """Of those rows elsewhere the ones every thing is kept by: none that has a place among other
    conditions."""
    placed = {limit_of(x) for x in things_asked(of)}
    return [rows for i, rows in enumerate(kept) if i not in placed]


def of_the_row[T: Told](of: T, table: str) -> T:
    """A condition, or classes, of the rows of `table`, with nothing of what it asks of the rows
    their things have elsewhere, to be walked for what it reads of a row."""

    def alone(_: str, x: Expression | Rows, __: bool) -> Rows | None:
        if not isinstance(x, ConditionTree) or x.thing_rows is None:
            return None
        return ConditionTree(thing_rows=RowsIn(table=table))

    found: T = _rewritten(of, alone)
    return found


def _but(filters: Sequence[Rows], kept: Sequence[Rows]) -> list[Rows]:
    return [c for c in filters if c not in kept]


def _filled(limit: Limit) -> bool | None:
    """Whether a thing passes a limit that has rows and none the figures count: a sum of none is 0
    to a spec there, as a number of them is. None: it has no such number."""
    number = of_no_row(limit.of.measures, _COUNTS | {"sum"})
    return met_by_none(limit) if number is None else passes(limit, number)


def _of_rows(view: KnowledgeSnapshot, m: Measure) -> Measure:
    """A figure of a thing's rows as what they come to is made of (spec.RowsFigure): how many keys
    of their own is how many rows, and the time between two dates of a row a number of it."""
    assert m.table is not None
    if m.aggregation in _COUNTS and m.column in one_per_row(view.table(m.table)):
        return m.model_copy(update={"aggregation": "count", "column": None})
    if m.between is not None:
        return m.model_copy(update={"between": None, "expression": _lasted(m.between)})
    return m


def _lasted(b: Between) -> Expression:
    """The time between two dates of a row as a number of the row: hours and minutes whole ones,
    as a measure counts them."""
    start, end = (
        Moment(column=ColumnRef(table=x.table, column=x.column)) for x in (b.start, b.end)
    )
    lasted = ElapsedTime(start=start, end=end, unit=b.unit, whole=b.unit != "day")
    return Expression(elapsed=lasted)


def _called(view: KnowledgeSnapshot, by: ColumnRef, said: Set[str]) -> str:
    """What the things are called where an answer says whom it counts: as the words name them,
    where the knowledge has one name for that."""
    named = [c.label for c in _bound(view, by.table, by.column) if _concept_names(c) & said]
    shown = note_names(view)
    owners = [t for t in _whose_key(view, by.table, by.column) if _row_names(view, t) & said]
    found = dict.fromkeys(named or [shown[t] for t in owners])
    return next(iter(found)) if len(found) == 1 else labelled(view, by.table, by.column)


def _labelled(view: KnowledgeSnapshot, m: Measure, word: str) -> Measure:
    """A figure of each thing by what it is made of, the rows it counts or its columns; one made
    of the others by the word defined."""
    if m.table is None:
        return m.model_copy(update={"label": word})
    names = dict.fromkeys(labelled(view, table, column) for table, column in _made_from(m))
    return m.model_copy(update={"label": ", ".join(names) or note_names(view)[m.table]})


def _made_from(m: Measure) -> list[tuple[str, str]]:
    """The columns a figure is made of, not those of the rows it counts."""
    if m.expression is not None:
        return m.expression.columns()
    return [(m.table, m.column)] if m.table is not None and m.column is not None else []


# ---- two readings of one -------------------------------------------------------------


def one_thing(view: KnowledgeSnapshot, a: InnerQuery, b: InnerQuery, rows: str) -> bool:
    """Whether two readings gather `rows` by one thing: by one column, or by two of one thing
    that the rows are tied to by one relation, not each by another the words tell."""
    one, other = (
        ColumnRef(table=x.table, column=x.column, via=x.via)
        for x in (a.dimensions[0], b.dimensions[0])
    )
    by, theirs = _relations_told(view, rows, one), _relations_told(view, rows, other)
    if by and theirs and by.isdisjoint(theirs):
        return False
    if (one.table, one.column) == (other.table, other.column):
        return True
    keys = _keys_held(view, rows, other)
    return any(t in keys and _one_relation(view, rows, t) for t in _keys_held(view, rows, one))


def _keys_held(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> list[str]:
    """The tables whose own key a column gathers `rows` by: its own, where it is another's."""
    if by.table == rows:
        return _whose_key(view, rows, by.column)
    return [by.table] if own_key(view.table(by.table)) == by.column else []


def _relations_told(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> set[str]:
    """The relations a column gathers `rows` by: those of a column of theirs, else the first of
    the ones it is told to be read through. None where it is told by none."""
    if by.table != rows:
        return {*by.via[:1]}
    return {j.id for j in view.joins if j.child_table == rows and by.column in dict(j.pairs)}


def rows_alike(
    a: Sequence[RowsIn], b: Sequence[RowsIn], days: Set[tuple[str, str]] = frozenset()
) -> bool:
    """Two readings keep the same things by their rows elsewhere, in any order. That every row
    counts whenever it is of, one of the two may leave unsaid: it takes less for the words'
    own, and a question of a period is asked."""
    return len(a) == len(b) and any(_each_alike(a, order, days) for order in permutations(b))


def _each_alike(a: Sequence[RowsIn], b: Sequence[RowsIn], days: Set[tuple[str, str]]) -> bool:
    pairs = [*zip(a, b, strict=True)]
    more = {x.within for x, y in pairs if x.within != y.within}
    return len(more) < 2 and all(_same_rows(x, y, days) for x, y in pairs)


def _same_rows(a: RowsIn, b: RowsIn, days: Set[tuple[str, str]]) -> bool:
    return a.present == b.present and _held_to(a) == _held_to(b) and _one_number(a, b, days)


def _told_by_their_own(r: RowsIn) -> str:
    """The column of the rows themselves by which each is of its thing, where the words tell it from
    others: told none, those are one relation so far."""
    by = r.having.by if r.having is not None else None
    return by.column if by is not None and by.table == r.table else ""


def _one_number(a: RowsIn, b: RowsIn, days: Set[tuple[str, str]]) -> bool:
    """Whether what a thing's rows come to is one number, whatever it is held to: how many there
    are, where only that there is one is said. Of one told anew, of each of the same."""
    if (a.table, a.subject) != (b.table, b.subject):
        return False
    if a.date != b.date or (a.date is not None and a.grain != b.grain):
        return False
    whose, theirs = _told_by_their_own(a), _told_by_their_own(b)
    if whose and theirs and whose != theirs:
        return False
    if bool(a.filters) != bool(b.filters):
        return False
    if a.filters:
        one, other = (ConditionTree(all_of=list(x.filters)) for x in (a, b))
        if not conditions_alike(one, other, days):
            return False
    one, other = (come_to(x.table, x.having) for x in (a, b))
    if any(x.having is not None and x.having.aggregation == "made" for x in (a, b)):
        return measures_alike(one, other, days)
    [m], [n] = one, other
    return (m.aggregation, m.column) == (n.aggregation, n.column)


def _held_to(rows: RowsIn) -> tuple[CompareOp, float]:
    """What the number a thing's rows come to is held to: of how many there are, in whole ones
    ("more than 3" is "4 or more", and that there is any "1 or more")."""
    if (h := rows.having) is None:
        return ">=", 1
    if come_to(rows.table, h)[-1].aggregation not in _COUNTS:
        return h.op, h.value
    if h.value == 0 and h.op in ("=", "!="):
        return ("<=", 0) if h.op == "=" else (">=", 1)
    if h.op in (">", ">="):
        return ">=", math.floor(h.value) + 1 if h.op == ">" else math.ceil(h.value)
    if h.op in ("<", "<="):
        return "<=", math.ceil(h.value) - 1 if h.op == "<" else math.floor(h.value)
    return h.op, h.value


# A column that no catalog has: what the rows of a thing come to, one for each such number.
_ITS_ROWS = "\x00its rows"


def told_by_numbers[T: BaseModel](
    a: T, b: T, days: Set[tuple[str, str]] = frozenset()
) -> tuple[T, T] | None:
    """Two readings to compare, with each number of a thing's rows that a condition of theirs holds
    to something (spec.ConditionTree.thing_rows) as a column of the thing: one column for those that
    are one, holding nothing of a thing with no such number. None where each of the two says of
    another number than the other that every row counts, whenever it is of: one of them may leave
    that unsaid (`rows_alike`)."""
    met: list[RowsIn] = []

    def told(x: T, ever: dict[int, bool]) -> T:
        def column(_: str, c: Expression | Rows, __: bool) -> Rows | None:
            if not isinstance(c, ConditionTree) or (rows := c.thing_rows) is None:
                return None
            at = next(
                (i for i, other in enumerate(met) if _one_number(rows, other, days)), len(met)
            )
            if at == len(met):
                met.append(rows)
            ever[at] = ever.get(at, False) or rows.within == "ever"
            op, value = _held_to(rows)
            there = Condition(
                table=rows.subject or "", column=f"{_ITS_ROWS} {at}", op="is not null", value=""
            )
            limit = there.model_copy(update={"op": op, "value": f"{exact(value):f}"})
            so = ConditionTree(all_of=[there, limit])
            return so if rows.present else ConditionTree(none_of=[so])

        found: T = _rewritten(x, column)
        return found

    ours: dict[int, bool] = {}
    theirs: dict[int, bool] = {}
    one, other = told(a, ours), told(b, theirs)
    more = {ours[i] for i in ours.keys() & theirs.keys() if ours[i] != theirs[i]}
    return None if len(more) > 1 else (one, other)


def come_to(rows: str, h: RowsHaving | None) -> list[Measure]:
    """What a thing's rows come to as measures of them, the last the number compared: how many there
    are, where all that is said is that there is one."""
    if h is None:
        return [Measure(label="", table=rows, aggregation="count")]
    if h.aggregation != "made":
        return [Measure(label="", table=rows, aggregation=h.aggregation, column=h.column)]
    figures = [Measure(label="", table=rows, **dict(f)) for f in h.figures]
    if h.formula is None:
        return figures
    made = Derived(op="formula", of=h.formula.reads()[0], formula=h.formula)
    return [*figures, Measure(label="", derive=made)]
