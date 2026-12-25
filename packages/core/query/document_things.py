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
  tell. A number made of each is told by the column's own name ("of each payer"); things kept
  by what their rows come to are not, since rows elsewhere name no relation (spec.RowsIn).
  Those that have reached one row so far (plan/same_rows.py) are one, and the number is of the
  thing by its own key: once they part, which is meant is asked.

What is held is what a question writes for it (core.query.held.HeldDefinition): rows elsewhere
that the things are kept by, and a query of one row for each thing for a number made of theirs.
Of a number of rows, what is so of none (never checked, fewer than three) is so of a thing no
row is of: it is one whose rows do not come to the opposite.

What stands beside such a limit is of the thing's own row. Of a value each of its many rows has
its own of, whether one such row is enough or all have to be so is asked.
"""

import math
import re
from collections.abc import Iterable, Sequence, Set
from dataclasses import dataclass
from itertools import permutations
from typing import NamedTuple

from core.knowledge.counted import one_per_row
from core.knowledge.document_definitions import _PARTICLES, CalculationLack, said_at
from core.knowledge.labels import labelled, name_words, note_names
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot
from core.knowledge.semantics import _norm
from core.query.same_figures import conditions_alike
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    RowsHaving,
    RowsIn,
    condition_columns,
)
from core.query.subjects import own_key
from core.query.written_sql import (
    _COUNTS,
    _HOLDS,
    _OPPOSITE,
    OVER,
    Each,
    Limit,
    any_or_none,
    met_by_a_count,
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


@dataclass(frozen=True)
class Gathered:
    """A calculation of the rows of each thing as a question writes it: the rows elsewhere its
    things are kept by (`table`: whose rows the things are), or the query of each a number is
    made over (`table`: whose rows it gathers). Where it is none there is no table, and either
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
) -> Gathered:
    """What a reading of the rows of each thing is: the `limits` its things pass and the
    condition of their `own` row beside them, or the measures `made` of the number of each
    (`over`)."""
    if over is not None:
        return _made(view, over, made, words)
    return _kept(view, limits, own, words)


def _kept(
    view: KnowledgeSnapshot, limits: Sequence[Limit], own: Rows | None, words: Words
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
    for rows in many:
        if more or not _one_relation(view, rows, table):
            return Gathered(lacks=_which(view, rows, table))
    told = _of_another(view, words.word, table, many)
    if told := [*told, *_of_many_rows(view, own, table, many)]:
        return Gathered(told=tuple(told))
    return Gathered(table=table, rows_in=tuple(_rows_in(view, x, table) for x in limits))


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
    return _written(of.label, of.name)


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


def _gathers(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> list[str]:
    """The columns of the rows gathered that say of each what `by` says: itself, or where it is
    the things' own key those that hold it. Of several, each another relation, it is the one
    `by` is told to be read through, or none."""
    if by.table == rows:
        return [by.column]
    if own_key(view.table(by.table)) != by.column:
        return []
    if not by.via and not _alone(view, rows, by.table):
        return []
    held = {c for j in view.joins if j.id in by.via[:1] for c, _ in j.pairs}
    return [
        c
        for c in _refers(view, rows)
        if by.table in _whose_key(view, rows, c) and (not by.via or c in held)
    ]


def _called_by(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> set[str]:
    """What the things the rows are gathered by may be called."""
    of_theirs = [_column_names(view, rows, c) for c in _gathers(view, rows, by)]
    return _names(view, by.table, by.column).union(*of_theirs)


def _others(view: KnowledgeSnapshot, rows: str, by: ColumnRef) -> list[str]:
    """The other columns of the rows gathered that say which of something each is of: none the
    rows are gathered by, nor the key every row has its own of."""
    own = _gathers(view, rows, by)
    return [c for c in _refers(view, rows) if c not in own and not _one_a_row(view, rows, c)]


def _first_said(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, words: Sequence[str]
) -> set[str]:
    """What the words call the things the rows are of, in the first of `words` that names any."""
    each = [_called_by(view, rows, by)]
    return _said(view, each + [_names(view, rows, c) for c in _others(view, rows, by)], words)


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
    table = view.table(rows).name
    named = [
        f"{table}.{c} ({', '.join(sorted(names))})"
        for c in others
        if (names := _names(view, rows, c) & said)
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
    """The tables whose rows are the things and whose own key the rows gathered hold, not the
    table gathered itself (what its rows come to by another of its columns no spec has). Of
    several, those the words name, then those the column is named for, then those with one row
    a thing."""
    from core.query.plan.resolve_fields import _by_own_key

    if by.table != rows and own_key(view.table(by.table)) == by.column:
        owners = [by.table]
    else:
        owners = _whose_key(view, rows, by.column) if by.table == rows else []
    found = [t for t in owners if t != rows and _by_own_key(view, rows, t)]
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


def _by_name(
    view: KnowledgeSnapshot, rows: str, by: ColumnRef, things: str, words: Sequence[str]
) -> bool:
    """Whether the words tell the column the rows are gathered by from the others that refer to
    the same things, by a name none of those has ("of each payer")."""
    from core.query.plan.resolve_fields import _by_own_key

    theirs = {j.pairs[0][0] for j in _by_own_key(view, rows, things)} - {by.column}
    names = {c: _column_names(view, rows, c) for c in (by.column, *theirs)}
    shared = {w for a, b in permutations(names.values(), 2) for w in a & b}
    said = _said(view, [each - shared for each in names.values()], words)
    return bool(said) and said <= names[by.column]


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


def _rows_in(view: KnowledgeSnapshot, limit: Limit, things: str) -> RowsIn:
    """The rows elsewhere a limit keeps its things by. A number of rows that is so of none is of
    the things whose rows do not come to its opposite; one that only says there is any has no
    number to come to."""
    [m] = limit.of.measures
    assert m.table is not None
    filters = [c for c in m.filters if isinstance(c, Condition)]
    aggregation, column, op, present = m.aggregation, m.column, limit.op, True
    any_row = any_or_none(limit)
    if aggregation in _COUNTS:
        if met_by_a_count(op, limit.value)[0]:
            op, present = _OPPOSITE[op], False
        if column in one_per_row(view.table(m.table)):
            aggregation, column = "count", None
        if column is not None and (any_row or aggregation == "count"):
            held = Condition(table=m.table, column=column, op="is not null")
            filters += [held] if held not in filters else []
        if aggregation == "count":
            column = None
    comes_to = {"aggregation": aggregation, "column": column, "op": op, "value": limit.value}
    return RowsIn(
        table=m.table,
        subject=things,
        filters=filters,
        present=present,
        within="ever" if limit.of.ever else "question",
        having=None if any_row else RowsHaving.model_validate(comes_to),
    )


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
    if (a.table, a.subject, a.present) != (b.table, b.subject, b.present):
        return False
    if bool(a.filters) != bool(b.filters):
        return False
    if a.filters:
        one, other = (ConditionTree(all_of=list(x.filters)) for x in (a, b))
        if not conditions_alike(one, other, days):
            return False
    x, y = a.having, b.having
    if x is None or y is None:
        return x is y
    if (x.aggregation, x.column) != (y.aggregation, y.column):
        return False
    if x.aggregation not in _COUNTS:
        return (x.op, x.value) == (y.op, y.value)
    # "more than 3" of a number of rows is "4 or more".
    about = {0, *(max(0, math.floor(v) + n) for v in (x.value, y.value) for n in (-1, 0, 1, 2))}
    return all(_HOLDS[x.op](n, x.value) == _HOLDS[y.op](n, y.value) for n in about)
