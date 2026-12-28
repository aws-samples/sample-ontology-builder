"""The one row a document counts of each thing, held to its words (definition table cond.one_row).

"A card that is wrong is written again, and the last one counts", "the same ringing is now and
then noted twice": every figure of such a table is of one row of each thing, and of all its rows
it is another number that looks as right. A reading tells that row apart from what it computes
(`OneRowSaid`) and writes the rest as if the table held no other row of the thing, so that no
part of it can forget the row, or pick it another way. Code holds what it told to the words, and
writes it into the calculation:

- the clause that says one of them counts stands in the words the calculation is written by;
- what says which thing a row is of is told by the words as what gathers the rows of a thing is
  (core.query.document_things): each key or code the rows are alike in is of a thing they name,
  the clause and what it stands in before the rest of them, or of the one thing the rows are of
  at all. Where every row is a thing by itself there is nothing to pick (`astray`);
- a size tells no thing by itself, and may all the same be among what the rows of one thing are
  alike in: "notes of one tower, one day and one number of strokes are one ringing noted twice".
  Left out, two ringings that differ in it would be one; put in where the words say no such
  thing, one ringing would be two. That they name it tells neither, for they may name it for what
  is added up once ("its strokes are added once"): a reading that has one beside what tells the
  thing is asked of it, and means what it then writes again (`BY_SIZE`);
- a date the clause names is what the rows are put in order by, where it names one. Which column
  says the order the clause seldom names otherwise ("the last one"), nor by which day two rows
  are of one day: two readings agree on that, as on the rest;
- the rows that cannot be the one at all (`among`) are told by columns of the same table, and a
  clause of the words says that they cannot. What the row has to be once it is picked is a
  condition like any other, and gives another number: an older row that is so counts for none;
- it is written into every figure of the rows of that table, and of rows that each belong to one
  of its, as a condition a question computes (`placed`). A figure of rows that belong to them,
  beside one of theirs, that says nothing of them, may be of all its rows: that is not computed;
- where no order is said, "a belt looked at twice on one day was looked at once", any of the rows
  is the one. What is asked of it is then asked of each of them, before it is picked: a day of
  which one look found the belt torn is a day it was torn. Asked of the row of the least key alone
  that day is lost wherever the first look found nothing. A case, or a class, by what those rows
  may differ in is told back (`undecided`). A number of another thing they are of each its own,
  or of what belongs to each of them, is not computed: another look has its own.

Two readings pick one row where they say the same things are told apart, the same order, and
rows that are the same can be it (`told_by_columns`): that a row is picked is no more to a row
made up for the two (core.query.same_figures) than that a column holds something.

A word made of one that is counted so is counted of that row too (`misses`): each is read by
itself, and the clause may be said of the other alone.
"""

import re
from collections.abc import Iterator, Sequence, Set
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from core.knowledge.model import KnowledgeSnapshot
from core.query.document_things import (
    Words,
    _called_by,
    _column,
    _column_names,
    _kinds,
    _names,
    _one_a_row,
    _refers,
    _said,
)
from core.query.held import HeldDefinition, only_where
from core.query.plan.held import _rewritten, _walk
from core.query.same_figures import conditions_alike
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    LabelBranch,
    Measure,
    OneRow,
    RowOrder,
    condition_columns,
)
from core.query.written_sql import NotComputed, NotRead, Reader

type Rows = Condition | ConditionTree


class OneRowSaid(BaseModel):
    """The one row that counts of several rows of one thing."""

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="the clause that says one of them counts, copied exactly")
    each: list[str] = Field(
        min_length=1,
        max_length=4,
        description="what the rows of one thing are alike in, each table.column: every column "
        "that says which thing a row is of",
    )
    order: list[str] = Field(
        default=[],
        max_length=5,
        description="what tells which of them counts, the deciding column first: "
        "`table.column DESC` for the last, `table.column ASC` for the first. Empty only where the "
        "words say no more than that the same is written several times",
    )
    among: str | None = Field(
        default=None,
        description="only where the words say that some rows cannot be the one: those that can, "
        "one SQL condition on that table's own columns",
    )
    among_said: str | None = Field(
        default=None,
        description="of `among`: the clause that says the other rows cannot be it, copied exactly",
    )


# A column with the way it is read in. (A row of no value comes last, whichever way.)
_ORDERED = re.compile(r"(?is)(?P<column>.+?)\s+(?P<way>ASC|DESC)(?P<first>\s+NULLS\s+\w+)?")


# The conditions a row has to meet to be the one, at most (spec.OneRow).
_MOST_CONDITIONS = 16


def read(reader: Reader, said: OneRowSaid) -> OneRow:
    """The row a reading tells, as a question keeps it. Raises what of it is not read, or what
    no question picks a row by."""
    each = [reader.column(x) for x in said.each]
    order = [_ordered(reader, x) for x in said.order]
    table = each[0].table
    if any(c.table != table for c in (*each, *(c for c, _ in order))):
        raise NotRead(
            "`each` and `order` of `one_row` are columns of one table: the one that holds the "
            "several rows"
        )
    among: list[Rows] = []
    if (said.among or "").strip():
        among = _each_of(reader.rows(said.among or ""))
        elsewhere = any(of != table for c in among for of, _ in condition_columns(c))
        if elsewhere or len(among) > _MOST_CONDITIONS:
            raise NotComputed(said.among or "")
    (by, earliest), *then = order or [(None, False)]
    return OneRow(
        table=table,
        each=list(dict.fromkeys(c.column for c in each)),
        by=by and by.column,
        earliest=earliest,
        then=[RowOrder(column=c.column, earliest=least) for c, least in then if c],
        among=among,
    )


def _ordered(reader: Reader, said: str) -> tuple[ColumnRef | None, bool]:
    told = _ORDERED.fullmatch(said.strip())
    if told is None:
        raise NotRead(
            f"{said.strip()[:200]!r} in `order` of `one_row` says no way: a column with DESC is "
            "the last by it, with ASC the first"
        )
    if (told["first"] or "").upper().split()[-1:] == ["FIRST"]:
        raise NotComputed(said.strip())
    return reader.column(told["column"]), told["way"].upper() == "ASC"


# ---- held to the words ---------------------------------------------------------------


# What is asked once of a size the rows of one thing are said to be alike in, and the code of it.
BY_SIZE = "one_row_by_size"


def astray(
    view: KnowledgeSnapshot,
    row: OneRow,
    told: Sequence[str],
    words: Words,
    read_: Set[tuple[str, str]],
    answered: Set[str] | None = None,
) -> list[tuple[str, str]]:
    """What of the row does not hold to the words, each by its code. `told`: the clause that says
    it, then the statements and rules it stands in; `read_`: the columns the calculation reads;
    `answered`: what was asked of it before (BY_SIZE), and is written again since. None where
    nothing is asked, and a size tells no thing whatever stands beside it."""
    table = view.table(row.table)
    keys = [table.key_columns] if table.key_verified else []
    if any(key and {*key} <= {*row.each} for key in (*keys, *table.unique_sets)):
        return [
            (
                "one_row_of_one",
                f"no two rows of {table.name} are alike in {', '.join(row.each)}, so there is "
                "nothing to pick: `each` of `one_row` is what the several rows of one thing are "
                "alike in. Where each row is a thing by itself, `one_row` is omitted",
            )
        ]
    return _of_no_thing(view, row, asked=answered is not None) or [
        *_of_another(view, row, told, words, read_),
        *_by_another_day(view, row, told[0]),
        *([] if BY_SIZE in (answered or ()) else _by_size(view, row)),
    ]


def sizes_among(view: KnowledgeSnapshot, row: OneRow) -> list[str]:
    """The sizes among what the rows are said to be alike in."""
    return [n for n in row.each if (c := _column(view, row.table, n)) and c.role == "measure"]


def _of_no_thing(view: KnowledgeSnapshot, row: OneRow, *, asked: bool) -> list[tuple[str, str]]:
    """That what the rows are said to be alike in is no thing: a size alone, or a day of rows that
    are of some thing, with a size or without. `asked`: a size beside what tells it is asked of."""
    table = view.table(row.table)
    roles = {c.role for name in row.each if (c := _column(view, row.table, name))}
    sizes = sizes_among(view, row)
    if roles - {"measure", "time"} and (asked or not sizes):
        return []
    others = [c for c in _refers(view, row.table) if not _one_a_row(view, row.table, c)]
    # Of rows that are of nothing else, their day tells which are one.
    if "time" in roles and not others and (asked or not sizes):
        return []
    told = f"{', '.join(sizes)} is a size" if sizes else "a day alone is none"
    return [
        (
            "one_row_of_no_thing",
            f"`each` of `one_row` is what says which thing a row of {table.name} is of, and "
            f"{told}: the rows of one thing are alike in a key or a code, and with it in a day "
            "where the words say so. Where they do not say which rows are of one thing, that "
            "goes to `missing`",
        )
    ]


def _by_size(view: KnowledgeSnapshot, row: OneRow) -> list[tuple[str, str]]:
    """That a size is among what says that rows are of one thing, for the reading to say whether
    the words do (module doc)."""
    if not (sizes := sizes_among(view, row)):
        return []
    name = view.table(row.table).name
    return [
        (
            BY_SIZE,
            f"`each` of `one_row` has {', '.join(f'{name}.{n}' for n in sizes)} in it, a size. "
            "Where the words say that rows of one thing are the same in it too, as in the rest "
            "of `each`, the record is right as it stands: write the same again. Where they do "
            "not, it is left out of `each`: rows of one thing that differ in it would each count",
        )
    ]


class ThingSaid(NamedTuple):
    """How the words tell which thing the rows are of, by the names the knowledge has."""

    # The columns of `each` whose thing they do not name; and of the other columns that say which
    # of something a row is of, those they do name, each with what they call it.
    untold: list[str]
    others: dict[str, set[str]]


def thing_said(
    view: KnowledgeSnapshot,
    row: OneRow,
    told: Sequence[str],
    words: Words,
    read_: Set[tuple[str, str]],
) -> ThingSaid:
    """Which thing the words say the rows are of. The clause itself is asked first, then what it
    stands in, then the definition, then all that is said (`astray`, for the arguments)."""
    of = row.table
    each = [
        n for n in row.each if (c := _column(view, of, n)) and c.role not in ("time", "measure")
    ]
    names = {n: _called_by(view, of, ColumnRef(table=of, column=n)) for n in each}
    others = {
        c: _names(view, of, c)
        for c in _refers(view, of)
        if c not in row.each and not _one_a_row(view, of, c)
    }
    texts = [*told, *words.nearest(words.own)]
    said = _said(view, [*names.values(), *others.values()], texts)
    untold = [n for n in each if not names[n] & said]
    if len(untold) < len(each):  # of several columns, one may be said in another place
        untold = [n for n in untold if not _said(view, [names[n]], texts)]
    elif not said and not others and len(each) == 1:
        by = ColumnRef(table=of, column=each[0])
        if not _said(view, _kinds(view, of, by, read_), told[:1]):
            untold = []  # the one thing these rows are of
    return ThingSaid(untold, {c: x & said for c, x in others.items() if x & said})


def _of_another(
    view: KnowledgeSnapshot,
    row: OneRow,
    told: Sequence[str],
    words: Words,
    read_: Set[tuple[str, str]],
) -> list[tuple[str, str]]:
    """That the words tell of another thing than the rows are said to be of, or of none where
    these rows are of several."""
    name = view.table(row.table).name
    untold, others = thing_said(view, row, told, words, read_)
    if not untold:
        return []
    named = [f"{name}.{c} ({', '.join(sorted(x))})" for c, x in others.items()]
    how = f"tell of another thing: {'; '.join(named)}" if named else "do not tell of that thing"
    return [
        (
            "one_row_unsaid",
            "`each` of `one_row` says that the rows of one thing are alike in "
            f"{', '.join(f'{name}.{n}' for n in untold)}, and the words {how}. It holds the "
            "columns of what the words say has several rows; where they do not say what that is, "
            "it goes to `missing`",
        )
    ]


def _by_another_day(view: KnowledgeSnapshot, row: OneRow, quote: str) -> list[tuple[str, str]]:
    """That the clause names a date of the rows, and they are put in order by nothing it names."""
    table, order = view.table(row.table), [name for name, _ in row.order()]
    called = {c.name: _column_names(view, row.table, c.name) for c in table.columns}
    dates = [c.name for c in table.columns if c.role == "time" and c.name not in row.each]
    said = _said(view, [called[c] for c in {*dates, *order}], [quote])
    named = [c for c in dates if called[c] & said]
    if not order or not named or any(called[c] & said for c in order):
        return []
    return [
        (
            "one_row_by_another",
            f"`order` of `one_row` puts the rows in order by {table.name}.{order[0]}, and its "
            f"clause names {', '.join(f'{table.name}.{c}' for c in named)}. The first of `order` "
            "is what the words tell the last, or the first, by; a clause that names a date in "
            "passing is quoted without it",
        )
    ]


def undecided(
    view: KnowledgeSnapshot, row: OneRow, parts: Sequence[BaseModel]
) -> list[tuple[str, str]]:
    """That nothing says which of a thing's rows counts, and a case or a class of the calculation
    goes by what they may differ in: another of them would give another number."""
    if row.by is not None:
        return []
    walked = [_of_its_rows(p).then if isinstance(p, Expression) else p for p in parts]
    whens = [m.when for p in walked for _, m in _walk(p) if isinstance(m, CaseBranch | LabelBranch)]
    read_ = [c for when in whens if when is not None for c in condition_columns(when)]
    by = dict.fromkeys(c for table, c in read_ if table == row.table and c not in row.each)
    if not by:
        return []
    name = view.table(row.table).name
    return [
        (
            "one_row_undecided",
            f"`order` of `one_row` is empty, so that any row of {name} alike in "
            f"{', '.join(row.each)} may be the one, and a case or a class of the calculation goes "
            f"by {', '.join(f'{name}.{c}' for c in by)}, in which they may differ. What a row has "
            "to be to count at all is told in `among`, with its clause in `among_said`; which of "
            "them counts, where the words say it, in `order`; and where they do not, it goes to "
            "`missing`",
        )
    ]


# ---- written into the calculation ----------------------------------------------------


def placed(view: KnowledgeSnapshot, held: HeldDefinition, row: OneRow) -> HeldDefinition | None:
    """`held` of that row of each thing alone, wherever it reads those rows, or rows that each
    belong to one of them; None where it reads none. Raises where whether a figure is of the
    rows that count is not told."""
    if held.condition == ConditionTree(one_row=row):  # those rows, and nothing asked of them
        return held
    if held.kind != "measures":
        parts = [x for x in (held.figure, held.condition, held.labels) if x is not None]
        kept = _kept(view, row, held.table, parts)
        if kept is None:
            return None
        held, first = _asked_first(view, row, held)
        rows = _among(view, kept, first)
        return only_where(held, lambda _: rows)
    measures = held.measures if held.over is None else held.over.measures
    each = [m for m in measures if m.derive is None and m.table is not None]
    found = [_kept(view, row, m.table or "", [m]) for m in each]
    theirs = [m.table == row.table or _reads(m, row.table) for m in each]
    if any(theirs) and any(x is not None and not own for x, own in zip(found, theirs, strict=True)):
        raise NotComputed(f"one row of each: {view.table(row.table).name}")
    if not any(found):
        return None
    if held.over is not None and any(_apart(view, row, d) for d in held.over.dimensions):
        raise NotComputed(f"one row of each: {view.table(row.table).name}")
    counted: list[tuple[Measure, ConditionTree | None]] = []
    for m in measures:
        kept = next((rows for x, rows in zip(each, found, strict=True) if x is m), None)
        if kept is not None:
            first, others = _parted(view, row, m.table or "", m.filters)
            m, kept = m.model_copy(update={"filters": others}), _among(view, kept, first)
        counted.append((m, kept))
    now: dict[str, Any] = {"measures": [m for m, _ in counted]}
    if held.over is not None:
        now = {"over": held.over.model_copy(update=now)}

    def of(m: Measure | None) -> ConditionTree | None:
        return next((rows for x, rows in counted if x is m), None)

    return only_where(held.model_copy(update=now), of)


def _asked_first(
    view: KnowledgeSnapshot, row: OneRow, held: HeldDefinition
) -> tuple[HeldDefinition, list[Rows]]:
    """What a condition, or a number of the rows one holds on, asks of a row before it can be
    the one (`_parted`), and the calculation without it."""
    if held.condition is not None:
        first, others = _parted(view, row, held.table, _each_of(held.condition))
        rest = _all(others) if others else None
        return held.model_copy(update={"condition": rest}), first
    if held.figure is None or (of := _of_its_rows(held.figure)).when is None:
        return held, []
    first, others = _parted(view, row, held.table, _each_of(of.when))
    figure = of.then
    if others:
        figure = Expression(case=Case(branches=[CaseBranch(when=_all(others), then=of.then)]))
    return held.model_copy(update={"figure": figure}), first


class _OfRows(NamedTuple):
    """A number of the rows a condition holds on, no other row having one."""

    when: Rows | None
    then: Expression


def _of_its_rows(e: Expression) -> _OfRows:
    if e.case is None or len(e.case.branches) != 1 or e.case.otherwise is not None:
        return _OfRows(None, e)
    [only] = e.case.branches
    return _OfRows(only.when, only.then)


def _parted(
    view: KnowledgeSnapshot, row: OneRow, root: str, asked: Sequence[Rows]
) -> tuple[list[Rows], list[Rows]]:
    """Of the conditions of a calculation, those asked of a thing's rows before one is picked,
    and those asked of the one: all of these where the words say which it is. Where any of them
    may be, what is asked of their own columns is asked first, and what they all reach alike is
    the same of each. Raises where another of them may meet one that `among` cannot hold."""
    if row.by is not None:
        return [], [*asked]
    first: list[Rows] = []
    others: list[Rows] = []
    for c in asked:
        tables = {table for table, _ in condition_columns(c)}
        if tables == {row.table} and not any(getattr(m, "via", None) for _, m in _walk(c)):
            first.append(c)
        elif row.table in tables or any(_may_differ(view, row, t) for t in tables - {root}):
            raise NotComputed(f"one row of each: {view.table(row.table).name}")
        else:
            others.append(c)
    return first, others


def _apart(view: KnowledgeSnapshot, row: OneRow, by: Dimension) -> bool:
    """Whether the rows of one thing may be of different things of those numbers are made of,
    where any of the rows is the one: of the ringers of a day, it would count for one alone."""
    if row.by is not None or by.table is None:
        return False
    if by.table == row.table:
        return by.column not in row.each
    return _may_differ(view, row, by.table)


def _may_differ(view: KnowledgeSnapshot, row: OneRow, table: str) -> bool:
    """Whether the rows of one thing may reach different rows of `table`: by a column they are
    not said to be alike in."""
    from core.query.plan.resolve_tables import candidate_paths

    joins = {j.id: j for j in view.joins}
    ways = candidate_paths(view, row.table, table)
    return any(not {child for child, _ in joins[way[0]].pairs} <= {*row.each} for way in ways)


def _among(view: KnowledgeSnapshot, kept: ConditionTree, first: Sequence[Rows]) -> ConditionTree:
    row = kept.one_row
    assert row is not None
    among = [*row.among, *(c for c in first if c not in row.among)]
    if len(among) > _MOST_CONDITIONS:
        raise NotComputed(f"one row of each: {view.table(row.table).name}")
    return ConditionTree(one_row=row.model_copy(update={"among": among}))


def _kept(
    view: KnowledgeSnapshot, row: OneRow, root: str, parts: Sequence[BaseModel]
) -> ConditionTree | None:
    """The condition as a row of `root` meets it, by the relation its parts read that table
    through; None where a row of it is of none of its rows."""
    from core.query.plan.resolve_tables import candidate_paths

    if root == row.table:
        return ConditionTree(one_row=row)
    if not candidate_paths(view, root, row.table):
        return None
    if row.by is None:
        raise NotComputed(f"one row of each: {view.table(row.table).name}")
    read_ = [m for p in parts for _, m in _walk(p) if getattr(m, "table", None) == row.table]
    ways = {tuple(via) for m in read_ if (via := getattr(m, "via", None))}
    if len(ways) > 1:
        raise NotComputed(f"one row of each: {view.table(row.table).name}")
    via = next(iter(ways), ())
    return ConditionTree(one_row=row.model_copy(update={"via": [*via]}))


def _reads(part: BaseModel, table: str) -> bool:
    return any(getattr(x, "table", None) == table for _, x in _walk(part))


# ---- two readings of one -------------------------------------------------------------

# A column that no catalog has: whether a row is the one picked, for each way of picking it.
_PICKED = "\x00the one row"


def told_by_columns[T: BaseModel](
    of: Sequence[T], days: Set[tuple[str, str]] = frozenset()
) -> list[T]:
    """`of`, readings to compare, with each row picked told by a column that holds something of
    that row alone: one column for the picks that are one."""
    met: list[OneRow] = []

    def column(_: str, x: Expression | Rows, __: bool) -> Rows | None:
        if not isinstance(x, ConditionTree) or (row := x.one_row) is None:
            return None
        at = next((i for i, other in enumerate(met) if one_pick(row, other, days)), len(met))
        if at == len(met):
            met.append(row)
        name = f"{_PICKED} {at}"
        picked = Condition(table=row.table, column=name, op="is not null", value="")
        filled = [c for c in row.among if _holds_the_order(row, c)]
        return ConditionTree(all_of=[picked, *filled]) if filled else picked

    return [_rewritten(x, column) for x in of]


def one_pick(a: OneRow, b: OneRow, days: Set[tuple[str, str]]) -> bool:
    """Whether two readings pick the same row of the same things, whichever way the rows that can
    be it are written."""
    if (a.table, {*a.each}, a.order()) != (b.table, {*b.each}, b.order()):
        return False
    one, other = ([c for c in x.among if not _holds_the_order(x, c)] for x in (a, b))
    if not one or not other:
        return one == other
    return conditions_alike(_all(one), _all(other), days)


def _holds_the_order(row: OneRow, c: Rows) -> bool:
    """Whether what a row has to be to be picked is that it holds what the rows are put in order
    by. One that does not is picked only where none does: the same is asked of the row picked."""
    return isinstance(c, Condition) and (c.op, c.column) == ("is not null", row.by)


def _each_of(rows: Rows) -> list[Rows]:
    """The conditions that all have to hold."""
    return [*rows.all_of] if isinstance(rows, ConditionTree) and rows.all_of else [rows]


def _all(rows: Sequence[Rows]) -> Rows:
    return rows[0] if len(rows) == 1 else ConditionTree(all_of=[*rows])


# ---- a word made of another -----------------------------------------------------------


def misses(held: HeldDefinition, other: HeldDefinition, days: Set[tuple[str, str]]) -> bool:
    """Whether `held` reads of every row what `other`, a word it is made of, reads of the one
    row of each thing that counts: "a plot is as moist as its last reading says; a dry plot is
    under 30", read as the readings under 30. One that reads something else of those rows is made
    of other words of its own; and of a word that is no more than the rows that count, whatever
    reads the table is made."""
    own = [m for _, m in _walk(held) if isinstance(m, OneRow)]
    for _, row in _walk(other):
        if not isinstance(row, OneRow) or any(_of_that_row(x, row, days) for x in own):
            continue
        theirs, its = ({*_columns(x, row.table)} for x in (other, held))
        if theirs & its or (not theirs and _reads(held, row.table)):
            return True
    return False


def _of_that_row(own: OneRow, other: OneRow, days: Set[tuple[str, str]]) -> bool:
    """Whether a calculation is of the row another word is counted by: where any of a thing's rows
    is that one, of a row that can be it for the other word, whatever more it asks of it."""
    if own.by is not None or other.by is not None:
        return one_pick(own, other, days)
    return (own.table, {*own.each}) == (other.table, {*other.each}) and all(
        any(conditions_alike(c, x, days) for x in own.among) for c in other.among
    )


def _columns(value: Any, table: str) -> Iterator[str]:
    """The columns of a table that a calculation reads, but for what tells which row counts."""
    if isinstance(value, OneRow):
        return
    if isinstance(value, BaseModel):
        column = getattr(value, "column", None)
        if isinstance(column, str) and getattr(value, "table", None) == table:
            yield column
        for name in type(value).model_fields:
            yield from _columns(getattr(value, name), table)
    elif isinstance(value, list):
        for item in value:
            yield from _columns(item, table)
