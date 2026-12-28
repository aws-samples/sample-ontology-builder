"""What the rows of a table that a document calls one thing written again are alike in, read of the
data once (core.query.document_repeats).

A document says that two rows of one number are one, and seldom which of them is taken in a way a
column tells. Where the two hold the same in everything a number reads, it does not matter: any of
them gives that number. So of all the things that have more than one row, each column is counted
by how many of them it differs in (`apart`; `alike`: in none), a value one row holds and another
lacks being a difference. A column whose type has no comparison is alike in none that is known.

And it is counted how many of them have rows alike throughout (`same`). What was written twice
is, nearly always, the same twice; rows of which each records something of its own never are,
however much they share of what they belong to. That tells the one from the other, whatever a
document was read to say.

The rows of another table that belong to those rows are another matter (`Hung`): a form typed in
twice has its lines twice, and a complaint about it was made of one of the two. Of each table whose
rows name these by their key, it is read whether every row of a thing has the same rows there
(`along`: they were written again with it), or no more than one of them has any (`own`: they are
rows of their own, whichever of the two they were tied to). Neither for all the things there are,
nothing says which of those rows count (`mixed`).

One query of the table and one of each other, under what may be scanned: past it, or with no time
left, or where one fails, that is what is kept (`outcome`), and nothing is known to be alike.
"""

import math
from collections.abc import Callable, Sequence
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.read_budget import ReadBudget
from core.query.join_contract import comparison_supported, equalities
from core.query.plan.periods import today
from core.query.scan_estimate import upper_bound
from core.sqltree import aliased, all_of, any_of, column, fragment, render, select, subquery
from core.sqltree import table as table_ref

Outcome = Literal["read", "over_bound", "over_budget", "over_time", "failed"]

# The types whose least and largest value tell whether all are one, and those read by how many
# there are: no column of another has its values compared.
_ORDERED = {"string", "varchar", "char", "tinyint", "smallint", "int", "integer", "bigint"}
_ORDERED |= {"decimal", "boolean", "date", "timestamp", "time"}
_FLOATING = {"double", "float", "real"}
_COUNTED = {"array", "map", "struct", "row", "json", "binary", "varbinary"}


class Hung(BaseModel):
    """The rows of another table that name the rows of these things by their key."""

    join: str
    table: str
    how: Literal["along", "own", "mixed", "none"]
    # The things that any such row belongs to.
    things: int = 0


class RowsAlike(BaseModel):
    """What the rows of one thing are alike in, of all the things that have several."""

    outcome: Outcome = "read"
    reason: str = Field(default="", exclude_if=lambda v: not v)
    # The things that have more than one row, and how many rows they have.
    things: int = 0
    rows: int = 0
    # Those of them whose rows are alike in every column but the ones they are put in order by.
    same: int = 0
    # The columns no two rows of one thing differ in, and those some do, each with the number of
    # things it differs in: what says that they are one, and the table's key, in neither.
    alike: list[str] = []
    apart: dict[str, int] = {}
    hung: list[Hung] = []
    scanned_bytes: int | None = None
    read_on: date | None = None

    @property
    def read(self) -> bool:
        return self.outcome == "read"

    @property
    def written_again(self) -> bool:
        """Whether the data bears out that such rows are one thing written again: more of the
        things than not have rows alike throughout. Of no thing that has several rows, it says
        nothing."""
        return 2 * self.same > self.things


def read_alike(
    snapshot: KnowledgeSnapshot,
    table: str,
    each: Sequence[str],
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    *,
    order: Sequence[str] = (),
    time_left: Callable[[], float] = lambda: math.inf,
    read_on: date | None = None,
) -> RowsAlike:
    """What the rows of `table` alike in every column of `each` are alike in besides. `order`:
    the columns that put them in order, which are to differ."""
    of = snapshot.table(table)
    budget = ReadBudget(budget_bytes, query_within)
    day = read_on or today()
    others = [c.name for c in of.columns if c.name not in {*each, *_ids(of)}]
    compared = [n for n in others if _comparison(of, n) is not None]
    got = _ask(snapshot, of, alike_query(of, each, compared, order), budget, time_left)
    if isinstance(got, RowsAlike):
        return got.model_copy(update={"read_on": day})
    [things, rows, same, *differing] = got
    known = dict(zip(compared, differing, strict=True))
    apart = {n: count for n in others if (count := known.get(n, things))}
    found = RowsAlike(
        things=things,
        rows=rows,
        same=same,
        alike=[n for n in others if n not in apart],
        apart=apart,
        scanned_bytes=budget_bytes - budget.left,
        read_on=day,
    )
    if not things:
        return found
    for join in hanging(snapshot, of):
        got = _ask(snapshot, of, hung_query(snapshot, join, each), budget, time_left)
        if isinstance(got, RowsAlike):
            return got.model_copy(update={"read_on": day})
        found.hung.append(Hung(join=join.id, table=join.child_table, how=_how(*got), things=got[0]))
    return found.model_copy(update={"scanned_bytes": budget_bytes - budget.left})


def _how(things: int, along: int, alone: int) -> Literal["along", "own", "mixed", "none"]:
    if not things:
        return "none"
    if along == things:
        return "along"
    return "own" if alone == things else "mixed"


def _ids(table: TableKnowledge) -> set[str]:
    """The columns each row has its own value of: they tell the rows of one thing apart, and say
    nothing else of them."""
    keys = [table.key_columns] if table.key_verified else []
    return {*(name for key in keys for name in key)} | {
        name for unique in table.unique_sets if len(unique) == 1 for name in unique
    }


def _ask(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    sql: str,
    budget: ReadBudget,
    time_left: Callable[[], float],
) -> list[int] | RowsAlike:
    """The numbers of one query's row, or why there are none."""
    if time_left() <= 0:
        return RowsAlike(outcome="over_time")
    if budget.spent:
        return RowsAlike(outcome="over_budget")
    if table.temporal_partition_keys and budget.note(upper_bound(snapshot, sql)):
        return RowsAlike(outcome="over_bound")
    try:
        result = budget.run(sql)
    except QueryFailed as error:
        return RowsAlike(
            outcome="failed", reason=str(error)[:300], scanned_bytes=error.scanned_bytes or None
        )
    return [int(v or 0) for v in result.rows[0]]


def _comparison(table: TableKnowledge, name: str) -> Literal["ordered", "float", "counted"] | None:
    kind = next(c.type for c in table.columns if c.name == name).casefold()
    base = kind.split("(")[0].split("<")[0].split(" ")[0]
    if base in _ORDERED:
        return "ordered"
    if base in _FLOATING:
        return "float"
    return "counted" if base in _COUNTED else None


def _differs(table: TableKnowledge, name: str) -> exp.Expr:
    """Whether the rows of a group hold more than one value of a column, none being one: true or
    false, of rows that all lack it too."""
    ref = column(None, name)
    some_lack_it = fragment("count(:c) NOT IN (0, count(*))", c=ref)
    match _comparison(table, name):
        case "counted":
            several = fragment("count(DISTINCT :c) > 1", c=ref)
        case "float":  # what is no number equals nothing, itself among it
            several = fragment(
                "CASE WHEN count_if(is_nan(:c)) = 0 THEN min(:c) <> max(:c) "
                "ELSE count_if(is_nan(:c)) < count(*) END",
                c=ref,
            )
        case _:
            several = fragment("min(:c) <> max(:c)", c=ref)
    return any_of([fragment("coalesce(:s, FALSE)", s=several), some_lack_it])


def _things(table: TableKnowledge, each: Sequence[str], *read: exp.Expr) -> exp.Select:
    """The things of more than one row, each a row: how many rows it has, and what is `read` of
    them. A row that lacks what says which thing it is of is of none."""
    keys = [column(None, name) for name in each]
    told = [fragment("NOT :k IS NULL", k=k) for k in keys]
    query = select(aliased(fragment("count(*)"), "n"), *read)
    query = query.from_(table_ref(table.database, table.name)).where(all_of(told))
    return query.group_by(*keys).having(fragment("count(*) > 1"))


def alike_query(
    table: TableKnowledge, each: Sequence[str], compared: Sequence[str], order: Sequence[str] = ()
) -> str:
    """How many things have more than one row, how many rows they have, how many of them differ
    in none of `compared` but what puts their rows in `order`, and how many in each."""
    read = [aliased(_differs(table, name), f"apart_{i}") for i, name in enumerate(compared)]
    differs: list[exp.Expr] = [column(None, f"apart_{i}") for i in range(len(compared))]
    least = [c for c, name in zip(differs, compared, strict=True) if name not in order]
    alike = fragment("count_if(NOT (:any))", any=any_of(least)) if least else fragment("count(*)")
    counts = [aliased(fragment("count(*)"), "things"), aliased(fragment("sum(n)"), "of_rows")]
    counts.append(aliased(alike, "same"))
    counts += [aliased(fragment("count_if(:c)", c=c), f"c{i}") for i, c in enumerate(differs)]
    return render(select(*counts).from_(subquery(_things(table, each, *read), "t")))


def hanging(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[JoinKnowledge]:
    """The relations by which rows of other tables name a row of this one by its counted key, and
    by nothing else."""
    if not table.key_verified:
        return []
    types = {(t.id, c.name): c.type for t in snapshot.tables for c in t.columns}
    source = {t.id: t.source_id for t in snapshot.tables}
    return [
        j
        for j in snapshot.joins
        if j.parent_table == table.id
        and j.child_table != table.id
        and source.get(j.child_table) == table.source_id
        and {parent for _, parent in j.pairs} == {*table.key_columns}
        and not (j.parent_conditions or j.aligned_on or j.parent_repeats)
        and all(
            comparison_supported(types.get((j.child_table, c), ""), types.get((table.id, p), ""))
            for c, p in j.pairs
        )
    ]


def hung_query(snapshot: KnowledgeSnapshot, join: JoinKnowledge, each: Sequence[str]) -> str:
    """Of the things of more than one row: how many any row of the other table belongs to, of how
    many every row has the same rows there, and of how many no more than one row has any."""
    table, other = snapshot.table(join.parent_table), snapshot.table(join.child_table)
    keys = [p for _, p in join.pairs]
    of_each = [f"e{i}" for i in range(len(each))]
    of_key = [f"k{i}" for i in range(len(keys))]
    # The rows of the things of several rows, each by its key.
    named = [aliased(column(None, name), e) for name, e in zip(each, of_each, strict=True)]
    rows = select(
        *(aliased(column("p", name), k) for name, k in zip(keys, of_key, strict=True)),
        *(column("t", e) for e in of_each),
        column("t", "n"),
    ).from_(table_ref(table.database, table.name, "p"))
    same: list[exp.Expr] = [
        exp.EQ(this=column("p", name), expression=column("t", e))
        for name, e in zip(each, of_each, strict=True)
    ]
    rows = rows.join(subquery(_things(table, each, *named), "t"), on=all_of(same))
    # What a row there says, but for what it is known by and which of these it names.
    mine = {c for c, _ in join.pairs} | _ids(other)
    said = [c.name for c in other.columns if c.name not in mine and _comparison(other, c.name)]
    of_said = [f"s{i}" for i in range(len(said))]
    by = [column("r", x) for x in (*of_each, "n", *of_key)]
    told = [column("c", name) for name in said]
    on = equalities([(c, k) for (c, _), k in zip(join.pairs, of_key, strict=True)], "c", "r")
    lines = (
        select(
            *by,
            *(aliased(c, s) for c, s in zip(told, of_said, strict=True)),
            aliased(fragment("count(*)"), "m"),
        )
        .from_(table_ref(other.database, other.name, "c"))
        .join(subquery(rows, "r"), on=all_of(on))
        .group_by(*by, *told)
    )
    # Each of those said once: by how many rows of the thing, as often by each or not.
    whose = [column(None, x) for x in (*of_each, "n")]
    once = (
        select(
            *whose,
            aliased(fragment("count(*) < :n OR min(m) <> max(m)", n=column(None, "n")), "unlike"),
            *(aliased(fragment("min(:k)", k=column(None, k)), f"least_{k}") for k in of_key),
            *(aliased(fragment("max(:k)", k=column(None, k)), f"most_{k}") for k in of_key),
        )
        .from_(subquery(lines, "l"))
        .group_by(*whose, *(column(None, s) for s in of_said))
    )
    one_row: list[exp.Expr] = [
        fragment("min(:a) = max(:b)", a=column(None, f"least_{k}"), b=column(None, f"most_{k}"))
        for k in of_key
    ]
    things = (
        select(
            aliased(fragment("count_if(:u) = 0", u=column(None, "unlike")), "along"),
            aliased(exp.and_(*one_row), "alone"),
        )
        .from_(subquery(once, "o"))
        .group_by(*(column(None, e) for e in of_each))
    )
    counts = [
        aliased(fragment("count(*)"), "things"),
        aliased(fragment("count_if(:c)", c=column(None, "along")), "of_along"),
        aliased(fragment("count_if(:c)", c=column(None, "alone")), "of_alone"),
    ]
    return render(select(*counts).from_(subquery(things, "h")))
