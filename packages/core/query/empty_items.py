"""A sum of what a row holds, such as a base fee, fuel and extras, is empty where any one of
them is: SQL then leaves the whole row out of the total, the average or the comparison made of it,
and says nothing. An empty item often means there was none to add; sometimes it is not known yet,
and the row is rightly left out. Which of the two the question, its documents or the person says:
the code counts what is left out and never fills it in.

Read off the SQL an answer ran, on the rows it reads (rows_read):

- a sum is an addition or a subtraction of two items or more that read the row (`_sums`): not one
  of aggregates, which leave their own empty values out, nor of moments (what has not ended has no
  length yet), nor one a scale with a gap in it is an item of (value_gaps asks of that), nor one
  tested for being empty or given another number by a COALESCE; nor one of a figure that has no
  value by its place, such as the change from the month before of the first month (`_columns`,
  `_apart`), or of an average, which of no row is no number and not a nought;
- one whose items are there on every row, as the analysis measured their columns
  (ColumnKnowledge.empty_share), loses none, and nothing is asked of the data (`_held`);
- a row is lost where the sum is empty and an item of it is not, counted by one query a level,
  with the items that are empty there (`emptied`).

The writer of the query is told once where many of the rows are lost (`SENT_SHARE`), and writes
it again or keeps it (`sent_back`); the answer says how many rows it left out (`said`).
"""

import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from core.analysis.json_text import JsonField
from core.knowledge.labels import table_label
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import is_number, is_time
from core.query import value_mappings
from core.query.entity_grain import _base, _bind, _Bound, _edges, _traced
from core.query.notes import Note, note
from core.query.rows_read import over_rows, reached, with_read
from core.query.sql_reads import _conjuncts
from core.query.untold_values import _field, _json_field

log = logging.getLogger(__name__)

# The writer is told of sums that lose at least this share of the rows they are read on.
SENT_SHARE = 0.01
# The query levels one answer's sums are counted on, at most, and the sums of one level.
LEVELS_COUNTED = 3
_SUMS = 12
# The sums told of, or said, at most.
_TOLD = 2
# How many queries a column is followed through to those that read it.
_DEEP = 32
# What a number is written through and stays the one it was: brackets, a cast, its sign.
_THROUGH = (exp.Paren, exp.Cast, exp.TryCast, exp.Neg)
# What gives a value wherever all it reads have one.
_KEEPS = (
    *(exp.Paren, exp.Neg, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod),
    *(exp.Abs, exp.Sign, exp.Round, exp.Floor, exp.Ceil, exp.Trunc, exp.Sqrt, exp.Pow),
    *(exp.Ln, exp.Log, exp.Exp, exp.Least, exp.Greatest),
)
_FIGURES = (exp.Sum, exp.Avg, exp.Min, exp.Max)
# What is of many rows, or of another query's: no item of a row's own.
_OF_MANY = (exp.AggFunc, exp.Window, exp.Query)
# What gives a value whatever it reads.
_COUNTS = (exp.Count, exp.CountIf, exp.ApproxDistinct)
# The figures of a group that are added to others': one of no row is none of it.
_ADDED = (exp.Sum, exp.Min, exp.Max, *_COUNTS)

type _Column = tuple[TableKnowledge, ColumnKnowledge]


@dataclass(frozen=True)
class Item:
    """One item of a sum as its query writes it, by the columns of the catalog it reads (those
    empty where it is, else all of them: what is computed of them is empty) and, reading none
    (a count of rows), their tables; and how many of the rows lost lack it."""

    written: str
    columns: tuple[_Column, ...]
    tables: tuple[TableKnowledge, ...]
    rows: int


@dataclass(frozen=True)
class Emptied:
    """A sum that is empty in `rows` of the `of` rows it is read on though they hold a value of
    another item, and the items empty there, the one of the most rows first."""

    items: tuple[Item, ...]
    rows: int
    of: int

    @property
    def share(self) -> float:
        return self.rows / self.of


def emptied(
    snapshot: KnowledgeSnapshot,
    sql: str,
    run_sql: Callable[..., Any] | None,
    scanned: int = 0,
    *,
    grouped: bool = False,
) -> list[Emptied]:
    """The sums of `sql` that lose rows, the largest share first; none of what cannot be
    counted (refused, stopped, failed). Counting them reads the rows the answer read, fewer
    columns: it is stopped past what that `scanned`. `grouped`: those of figures a query below
    computed of many rows too, one of which its group has none of (parts and labour, summed
    apart)."""
    from core.query.row_policy import protect_row_policies

    if run_sql is None:
        return []
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree is None or not any(True for s in tree.find_all(exp.Select) for _ in _sums(s)):
        return []
    bound = _bind(snapshot, sql)
    if bound is None:
        return []
    limit = {"max_scanned_bytes": scanned} if scanned else {}
    found: dict[tuple[str, int], Emptied] = {}
    counted = 0
    for level in bound.levels:
        if counted == LEVELS_COUNTED:
            break
        if not isinstance(level.expression, exp.Select):
            continue
        each = {
            (s.sum, s.conditions): s
            for node in _sums(level.expression)
            if (s := _read(bound, level, node, grouped)) is not None
        }
        sums = [*each.values()][:_SUMS]
        counting = _counting(level, sums) if sums else None
        if counting is None:
            continue
        counted += 1
        base = next(t.id for s in sums for i in s.items for t in i.tables)
        try:
            [row] = run_sql(base, protect_row_policies(snapshot, counting), **limit).rows
            numbers = [int(Decimal(str(n))) for n in row]
        except Exception as error:  # what cannot be counted is not said, nor is the answer lost
            log.info("empty_items.uncounted %s", type(error).__name__)
            continue
        for s in sums:
            taken, numbers = numbers[: s.width], numbers[s.width :]
            if (one := s.lost(taken)) is not None:
                found.setdefault((s.sum.sql(), one.of), one)
    return sorted(found.values(), key=lambda e: -e.share)


# The sums of a query, and what each reads.


def _within(node: exp.Expr) -> exp.Expr:
    """What is written within brackets, a cast or a sign."""
    while isinstance(node, _THROUGH) and node.this is not None:
        node = node.this
    return node


def _items(node: exp.Expr) -> list[exp.Expr]:
    """What an addition or a subtraction adds up, in the order written: each as it is read, a
    cast that fails to nothing with it."""
    within = _within(node)
    if isinstance(within, exp.Add | exp.Sub):
        return [*_items(within.this), *_items(within.expression)]
    while isinstance(node, _THROUGH) and not isinstance(node, exp.TryCast):
        node = node.this
    return [node]


def _reads(node: exp.Expr) -> bool:
    return node.find(exp.Column) is not None


def _sums(select: exp.Select) -> Iterator[exp.Expr]:
    """The additions and subtractions of two items or more of a row that a select writes, each
    the outermost: in what it shows and computes and in its WHERE. None of aggregates, of a
    window's figures or of another query's within it, nor of what those are ordered by."""

    def within(node: exp.Expr) -> Iterator[exp.Expr]:
        if isinstance(node, exp.Query | exp.Is | exp.Order):
            return  # another query's own; tested for being empty; no figure of the row's
        added = isinstance(node, exp.Add | exp.Sub) and node.find(*_OF_MANY) is None
        if added and sum(_reads(i) for i in _items(node)) > 1:
            yield node
            return
        for child in node.iter_expressions():
            yield from within(child)

    where = select.args.get("where")
    for part in [*select.expressions, *([where] if where is not None else [])]:
        yield from within(part)


@dataclass(frozen=True)
class _Part:
    """An item as the query writes it, the columns of the catalog it reads and their tables."""

    written: exp.Expr
    columns: tuple[_Column, ...]
    tables: tuple[TableKnowledge, ...]
    # Its columns as the query writes them, of the level it stands in.
    names: tuple[tuple[exp.Expr, tuple[_Column, ...]], ...]


@dataclass(frozen=True)
class _Sum:
    sum: exp.Expr
    conditions: tuple[exp.Expr, ...]
    items: tuple[_Part, ...]

    @property
    def width(self) -> int:
        """How many numbers its counting reads: the rows it is read on, those lost, and, of
        those, the ones each item and each of its columns is empty on."""
        return 2 + sum(1 + len(i.names) for i in self.items)

    def lost(self, numbers: Sequence[int]) -> Emptied | None:
        of, rows, *rest = numbers
        if not rows:
            return None
        items: list[Item] = []
        for i in self.items:
            empty, *each = rest[: 1 + len(i.names)]
            rest = rest[1 + len(i.names) :]
            if not empty:
                continue
            bare = [c for (_, columns), n in zip(i.names, each, strict=True) if n for c in columns]
            columns = _once(bare) if bare else i.columns
            items.append(Item(i.written.sql(dialect="trino"), columns, i.tables, empty))
        items.sort(key=lambda i: -i.rows)
        return Emptied(tuple(items), rows, of)


def _read(bound: _Bound, level: Scope, node: exp.Expr, grouped: bool) -> _Sum | None:
    """A sum with what it reads. None of one that reads no rows of the catalog's tables, one
    every item of which is there on each of them, one of moments, one with an item that has no
    value by its place, one whose rows are not told apart, and one of a scale that may have a gap
    in it (value_gaps asks of that)."""
    conditions = reached(node)
    if conditions is None or _gap_in(bound, level, node):
        return None
    items: list[_Part] = []
    for item in (i for i in _items(node) if _reads(i)):
        names: dict[exp.Expr, tuple[_Column, ...]] = {}
        tables: dict[str, TableKnowledge] = {}
        for column in item.find_all(exp.Column):
            field = _field_read(column)
            if (found := _columns(bound, level, column, grouped)) is None:
                return None
            read, of = found
            tables |= {t.id: t for t in of}
            if of:
                names.setdefault(field if field is not None else column, read)
        columns = _once(c for read in names.values() for c in read)
        items.append(_Part(item, columns, tuple(tables.values()), tuple(names.items())))
    if not any(i.tables for i in items) or any(is_time(c) for i in items for _, c in i.columns):
        return None
    if _apart(bound, level, [i.written for i in items]):
        return None
    if all(_held(bound, level, i.written) for i in items):
        return None
    return _Sum(node, tuple(conditions), tuple(items))


def _gap_in(bound: _Bound, level: Scope, node: exp.Expr) -> bool:
    """Whether what is written reads a scale that may leave a value without a number."""
    scales = (_scale(case) for case in node.find_all(exp.Case))
    return any(s is not None and not _covers(bound, level, *s) for s in scales)


def _scale(case: exp.Case) -> tuple[exp.Expr, value_mappings.Mapping] | None:
    """What a CASE reads as numbers and how, where the rows of every other value get none."""
    from core.query.value_gaps import _open

    read = value_mappings.compared(case)
    return read if read is not None and _open(read[1]) else None


def _covers(bound: _Bound, level: Scope, read: exp.Expr, scale: value_mappings.Mapping) -> bool:
    """Whether a scale gives a number to each of the values its column is listed with."""
    from core.query.value_gaps import _source, _uncovered

    source = _source(bound, level, read)
    if source is None or not (values := source[1].values):
        return False
    return not _uncovered(source[1], scale, values)


def _field_read(column: exp.Column) -> exp.Expr | None:
    """What reads one field of a column's JSON text, where the column is read so."""
    at = column.parent
    return at if at is not None and _json_field(at) is not None else None


def _once(columns: Iterable[_Column]) -> tuple[_Column, ...]:
    return tuple({(table.id, column.name): (table, column) for table, column in columns}.values())


def _columns(
    bound: _Bound, level: Scope, column: exp.Column, grouped: bool
) -> tuple[tuple[_Column, ...], tuple[TableKnowledge, ...]] | None:
    """The columns of the catalog one written in a query reads: itself, or those a query it is
    selected from computes it of; and their tables, or that of the rows it counts. No column of
    an aggregate's but `grouped`: that is of many rows. None where a query below computes it of
    the rows around it (a window's: the row before of the first), as an average, or by a scale
    with a gap in it."""
    found: list[_Column] = []
    tables: dict[str, TableKnowledge] = {}
    reading: list[tuple[Scope, exp.Column]] = [(level, column)]
    for _ in range(_DEEP):
        if not reading:
            break
        at, one = reading.pop(0)
        if (traced := _traced(bound, at, one)) is not None:
            table, name = traced
            read = next((c for c in table.columns if c.name.lower() == name), None)
            if read is not None:
                field = _field_read(one)
                keys = _json_field(field) if field is not None else None
                found.append((table, _field(read, keys[1]) if keys is not None else read))
                tables[table.id] = table
            continue
        shown = _selected(at, one)
        if shown is None:
            continue
        within, written = shown
        if written.find(exp.Window) is not None or _gap_in(bound, within, written):
            return None
        if (figures := [*written.find_all(exp.AggFunc)]) and not grouped:
            continue
        if any(not isinstance(f, _ADDED) for f in figures):
            return None
        if figures:
            tables |= {t.id: t for t in _base(bound, within).values()}
        reading += [(within, c) for c in written.find_all(exp.Column)]
    return _once(found), tuple(tables.values())


def _selected(level: Scope, column: exp.Column) -> tuple[Scope, exp.Expr] | None:
    """The select a column is one of the shown of, and what is shown as it there; None of a
    table's own, or one read from no single select."""
    within = level.sources.get(column.table)
    if not isinstance(within, Scope) or not isinstance(within.expression, exp.Select):
        return None
    shown = (p for p in within.expression.expressions if p.alias_or_name == column.name)
    written = next(shown, None)
    return (within, written.unalias()) if written is not None else None


def _apart(bound: _Bound, level: Scope, items: Sequence[exp.Expr]) -> bool:
    """Whether two items are one figure at two places of an order: a query (or a table) joined to
    itself by more than what is equal, each month to the month before it. The first has none
    before it, and its change is no number."""
    read: dict[object, set[str]] = {}
    for item in items:
        if not isinstance(item := _within(item), exp.Column):
            continue
        if (traced := _traced(bound, level, item)) is not None:
            read.setdefault((traced[0].id, traced[1]), set()).add(item.table)
        elif (shown := _selected(level, item)) is not None:
            read.setdefault(id(shown[1]), set()).add(item.table)
    for join in level.expression.args.get("joins") or []:
        for part in _conjuncts(join.args.get("on")):
            sides = {c.table for c in part.find_all(exp.Column)}
            same = isinstance(part, exp.EQ) and all(
                isinstance(_within(side), exp.Column) for side in (part.this, part.expression)
            )
            if not same and any(len(sides & names) > 1 for names in read.values()):
                return True
    return False


# What every row holds, as the analysis measured it.


def _held(
    bound: _Bound,
    level: Scope,
    node: exp.Expr,
    there: frozenset[exp.Expr] | None = None,
    deep: int = _DEEP,
) -> bool:
    """Whether a part of a query has a value on every row it is read on: a number written out,
    a column measured to hold one on every row of a table read whole by its sample (`_whole`),
    `there` (what the rows read are kept, or branched, to have a value of; None: what the level
    keeps them to), or what steps that never lose one make of those. False where it cannot be
    told."""
    if deep == 0:
        return False
    if there is None:
        there = _kept_to(level)

    def held(part: exp.Expr | None, there: frozenset[exp.Expr] = there) -> bool:
        return part is not None and _held(bound, level, part, there, deep - 1)

    if isinstance(node, (exp.Literal, *_COUNTS)) or node in there:
        return True
    if isinstance(node, exp.Column):
        return _column_held(bound, level, node, deep)
    if isinstance(node, exp.Coalesce):
        return any(held(part) for part in [node.this, *node.expressions])
    if isinstance(node, exp.Case | exp.If):
        return _case_held(bound, level, node, held, there)
    if isinstance(node, exp.Nullif):  # what divides by a number written out
        number = value_mappings._number(node.this)
        return number is not None and number != value_mappings._number(node.expression)
    if isinstance(node, exp.TryCast):
        return _reads_number(bound, level, node.this) and held(node.this)
    if isinstance(node, exp.Cast):
        return held(node.this)
    if isinstance(node, _FIGURES):  # of a group: at least a row
        return level.expression.args.get("group") is not None and held(node.this)
    if isinstance(node, _KEEPS):
        return all(held(part) for part in node.iter_expressions())
    if (read := _json_field(node)) is not None:
        field = _field_known(bound, level, *read)
        full = field is not None and field.empty_share == 0
        return full and _joined(bound, level, read[0].table, deep)
    return False


def _case_held(
    bound: _Bound,
    level: Scope,
    node: exp.Case | exp.If,
    held: Callable[..., bool],
    there: frozenset[exp.Expr],
) -> bool:
    """Whether a CASE (or an IF) gives every row a value: a scale (each here has a number for
    each value, _gap_in) wherever what it reads has one; or one each result of which has one on
    the rows it is given to: past a branch that takes those empty of something (CASE WHEN fee IS
    NULL THEN 0 ELSE fee END), the rest have it."""
    if isinstance(node, exp.Case) and (scale := _scale(node)) is not None:
        return held(scale[0])
    branches = [node] if isinstance(node, exp.If) else node.args.get("ifs") or []
    default = node.args.get("false" if isinstance(node, exp.If) else "default")
    for branch in branches:
        if not held(branch.args.get("true"), there):
            return False
        there = there | frozenset(_tested_empty(branch.this))
    return held(default, there)


def _tested_empty(condition: exp.Expr) -> list[exp.Expr]:
    """What has a value wherever a condition does not hold: each part it tests for being empty
    (a compiled one in a COALESCE, false where it is not known)."""
    while isinstance(condition, exp.Paren | exp.Coalesce):
        condition = condition.this
    if isinstance(condition, exp.Or):
        return [*_tested_empty(condition.left), *_tested_empty(condition.right)]
    if isinstance(condition, exp.Is) and isinstance(condition.expression, exp.Null):
        return [condition.this.unnest()]
    return []


def _kept_to(level: Scope) -> frozenset[exp.Expr]:
    """What each row a level reads has a value of by its own WHERE (IS NOT NULL)."""
    where = level.expression.args.get("where")
    kept = _conjuncts(where.this if where is not None else None)
    return frozenset(part for c in kept if isinstance(c, exp.Not) for part in _tested_empty(c.this))


def _column_held(bound: _Bound, level: Scope, column: exp.Column, deep: int) -> bool:
    if deep == 0 or not _joined(bound, level, column.table, deep):
        return False
    if (table := _base(bound, level).get(column.table)) is not None:
        name = column.name.lower()
        return any(c.name.lower() == name and c.empty_share == 0 for c in _whole(table))
    shown = _selected(level, column)
    return shown is not None and _held(bound, *shown, None, deep - 1)


def _whole(table: TableKnowledge) -> list[ColumnKnowledge]:
    """The columns of a table whose sample speaks for all its rows: none of a partitioned one,
    whose sample is of its newest partition (a column added since is empty in those before)."""
    return [] if any(c.partition_key for c in table.columns) else table.columns


def _field_known(
    bound: _Bound, level: Scope, column: exp.Column, keys: tuple[str, ...]
) -> JsonField | None:
    table = _base(bound, level).get(column.table)
    name = column.name.lower()
    read = [c for c in _whole(table) if c.name.lower() == name] if table is not None else []
    return next((f for c in read for f in c.json_fields if tuple(f.path) == keys), None)


def _reads_number(bound: _Bound, level: Scope, node: exp.Expr) -> bool:
    """Whether what is cast is a number already: a cast that fails to nothing never does."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Coalesce):
        return all(_reads_number(bound, level, n) for n in [node.this, *node.expressions])
    if isinstance(node, exp.Literal):  # 0, or '0' for want of a text
        return value_mappings._number(exp.cast(node.copy(), "DOUBLE")) is not None
    if (read := _json_field(node)) is not None:
        field = _field_known(bound, level, *read)
        return field is not None and field.kind == "number"
    if not isinstance(node, exp.Column) or (traced := _traced(bound, level, node)) is None:
        return False
    table, name = traced
    return any(c.name.lower() == name and is_number(c.type) for c in table.columns)


def _joined(bound: _Bound, level: Scope, alias: str, deep: int) -> bool:
    """Whether a source of a level has a row in each it reads: none an outer join may leave
    out (the one joined LEFT, those before one joined RIGHT, any side of a FULL one), but for
    the row each is measured to refer to (`_refers`)."""
    source = level.expression.args.get("from_")
    joins = level.expression.args.get("joins") or []
    names = [source.this.alias_or_name if source is not None else ""]
    names += [join.this.alias_or_name for join in joins]
    if alias not in names:
        return False
    at = names.index(alias)
    for i, join in enumerate(joins, start=1):
        side = join.side.upper()
        if (side == "FULL" and at <= i) or (side == "RIGHT" and at < i):
            return False
        if side == "LEFT" and at == i and not _refers(bound, level, alias, join, deep):
            return False
    return True


def _refers(bound: _Bound, level: Scope, alias: str, join: exp.Join, deep: int) -> bool:
    """Whether each row a table is joined to finds one of it: joined by a listed relationship
    alone, every child row of which was measured to find its parent, from a key every row has."""
    asked = {
        frozenset((c.table, c.name.lower()) for c in part.find_all(exp.Column))
        for part in _conjuncts(join.args.get("on"))
        if isinstance(part, exp.EQ)
    }
    if len(asked) != len(_conjuncts(join.args.get("on"))):
        return False
    for edge in _edges(bound, level, _base(bound, level)):
        read = edge.join
        if edge.parent != alias or read.coverage != 1 or read.parent_conditions:
            continue
        pairs = {
            frozenset({(edge.child, c.lower()), (alias, parent.lower())})
            for c, parent in read.pairs
        }
        keys = [exp.column(c, table=edge.child) for c, _ in read.pairs]
        if asked == pairs and all(_column_held(bound, level, k, deep - 1) for k in keys):
            return True
    return False


# Counting the rows lost.


def _empty(node: exp.Expr) -> exp.Expr:
    return exp.Is(this=exp.Paren(this=node.copy()), expression=exp.Null())


def _value(item: exp.Expr) -> exp.Expr:
    """What says whether an item has a value of its own: a COALESCE's columns, or the rest of a
    CASE, never the number written for want of one."""
    if isinstance(within := _within(item), exp.Case | exp.Coalesce):
        item = within
    if isinstance(item, exp.Case) and item.this is None and item.args.get("default"):
        branches = item.args.get("ifs") or []
        own = [b for b in branches if _reads(b.args["true"]) or not _tested_empty(b.this)]
        default = item.args["default"]
        if not own:
            return default
        return exp.Case(ifs=[b.copy() for b in own], default=default.copy())
    if not isinstance(item, exp.Coalesce):
        return item
    own = [part for part in [item.this, *item.expressions] if _reads(part)]
    return exp.Coalesce(this=own[0], expressions=own[1:]) if len(own) > 1 else own[0]


def _counting(level: Scope, sums: Sequence[_Sum]) -> str | None:
    """The query counting, of each sum, the rows it is read on, those it is empty on though an
    item has a value, and those among them each item and each column of it is empty on. What a
    row holds is told once, in a select of its own, and counted over it."""
    where = level.expression.args.get("where")
    kept = _conjuncts(where.this if where is not None else None)
    holding = [c for c in kept if any(n is s.sum for s in sums for n in c.walk())]
    told: dict[exp.Expr, exp.Expr] = {}

    def held(condition: exp.Expr) -> exp.Expr:
        name = exp.to_identifier(f"f{len(told)}", quoted=True)
        return told.setdefault(condition, exp.Column(this=name)).copy()

    def rows(*conditions: exp.Expr) -> exp.Expr:
        if not conditions:
            return exp.Count(this=exp.Star())
        held_all = exp.and_(*(c.copy() for c in conditions))
        return exp.Count(this=exp.Case(ifs=[exp.If(this=held_all, true=exp.Literal.number(1))]))

    counts: list[exp.Expr] = []
    for s in sums:
        others = [c for c in holding if all(n is not s.sum for n in c.walk())]
        read = [held(c) for c in (*s.conditions, *others)]
        some = exp.or_(*(exp.Not(this=held(_empty(_value(i.written)))) for i in s.items))
        lost = [*read, held(_empty(s.sum)), some]
        counts += [rows(*read), rows(*lost)]
        for i in s.items:
            counts.append(rows(*lost, held(_empty(i.written))))
            counts += [rows(*lost, held(_empty(column))) for column, _ in i.names]
    each = over_rows(
        level,
        [exp.alias_(c, name.name, quoted=True) for c, name in told.items()],
        [c for c in kept if not any(c is h for h in holding)],
    )
    if each is None:
        return None
    named = [exp.alias_(part, f"n{k}", quoted=True) for k, part in enumerate(counts)]
    return with_read(exp.select(*named).from_(each.subquery("read")), level.expression)


# What is said of them: to the writer once, and to the reader.

# What the writer of a query that ran is told of it opens so.
LOST_SAID = "실행은 됐지만, 더하거나 빼는 값 가운데 하나가 비어 있는 행은 그 식 전체가 비어"
_LOST = (
    f"{LOST_SAID} 합계·평균·비교에서 말없이 빠졌습니다.\n{{lines}}\n"
    "질문, 사용자가 알려 준 답, document_rules, 컬럼 설명에 비추어 그 빈 값의 뜻을 정하세요. "
    "'더할 것이 없음'이라는 뜻이면 {zero} 다시 답하세요. 아직 모르는 값이라 그 행을 빼는 것이 "
    "맞으면 {same} 그대로 다시 답하세요."
)
_ZERO_SPEC = "0으로 읽도록 그 컬럼을 case로 적어(그 컬럼이 is null이면 0, 그 밖은 그 컬럼의 값)"
_ZERO_SQL = "COALESCE(그 값, 0)으로 고쳐"


def _told(lost: Sequence[Emptied]) -> list[Emptied]:
    """Those told of or said: the most lost of each set of empty items, the largest first."""
    found: dict[tuple[str, ...], Emptied] = {}
    for one in lost:
        found.setdefault(tuple(sorted(i.written for i in one.items)), one)
    return [*found.values()][:_TOLD]


def sent_back(snapshot: KnowledgeSnapshot, lost: Sequence[Emptied], *, sql: bool = False) -> str:
    """What the writer of the query is told of the sums that lose many of the rows they are read
    on: how many, which values are empty there, and what to write whichever of the two an empty
    one means; "" of fewer. `sql`: one that writes SQL reads its own items; one that writes a
    spec, the columns."""
    lines = []
    for one in _told([e for e in lost if e.share >= SENT_SHARE]):
        items = []
        for item in one.items:
            read = ", ".join(f"{t.id}.{c.name} ({c.label or c.name})" for t, c in item.columns)
            read = read or ", ".join(f"{t.id} ({table_label(snapshot, t.id)})" for t in item.tables)
            written = f"{item.written} = {read}" if sql and read else read or item.written
            items.append(f"{written} {item.rows:,}행")
        lines.append(f"- 읽은 {one.of:,}행 중 {one.rows:,}행. 비어 있는 값: {'; '.join(items)}")
    if not lines:
        return ""
    zero, same = (_ZERO_SQL, "같은 SQL을") if sql else (_ZERO_SPEC, "같은 스펙을")
    return _LOST.format(lines="\n".join(lines), zero=zero, same=same)


def said(snapshot: KnowledgeSnapshot, lost: Sequence[Emptied]) -> list[Note]:
    """What an answer says of the rows its sums leave out: how many of those read, and which
    values are empty there."""
    found = []
    for one in _told(lost):
        names: list[str] = []
        for item in one.items:
            names += [c.label or c.name for _, c in item.columns] or [
                table_label(snapshot, t.id) for t in item.tables
            ]
        items = ", ".join(dict.fromkeys(names))
        found.append(
            note("figure.rows_left_out", items=items, rows=f"{one.rows:,}", of=f"{one.of:,}")
        )
    return found
