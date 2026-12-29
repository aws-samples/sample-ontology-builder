"""The conditions the QuerySpec path read in a question that the SQL of the path after it reads
nowhere.

The QuerySpec path writes down how it reads a question before it passes the question on: the
conditions of its spec, and, where a spec cannot say the question, the question's words that
narrow the rows with the columns that keep them (restricting_words). Ontop's writer reads the
question anew, never told of them. Where its SQL tests no column of such a condition, at no step,
it counts the rows the question leaves out (the cancelled orders, every region of a follow-up
about one), and the path after it answers instead (answer._cascade).

What is held to is the last spec written, as it stands once it was mended: a condition its writer
or the code took out is in it no more. And of that spec, never:
- one its review found no one asked for (Fallthrough.column of a condition_extra);
- a word also recorded for the answer a follow-up edits: it may be what the follow-up takes out;
- a test for NULL, which every column Ontop reads is given, and a partition's column, the
  writer's way to keep a time (a period is its own check's);
- a column the knowledge read does not hold: one out of the person's view is no condition here,
  and nothing is said of it.

And a condition kept another way is not said to be lost. It is read wherever the SQL tests a
column of its name, of any table, at any step and by any value (which value is right is other
checks': code_values, like_named), and where the rows of its table are kept by the key a
relationship reaches them by (a region's code, where the spec compared its name), the whole of
it: a shop's number alone, where shops are numbered in each region, is of every region's. A
join's keys, two columns held equal, keep no value and read none."""

from collections.abc import Callable, Iterator, Sequence

import sqlglot
from sqlglot import exp

from core.knowledge.json_columns import field_of, with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.path import Fallthrough
from core.query.previous_answer import previous_answer
from core.query.restricting_words import Restricting, _named
from core.query.review import same_column
from core.query.spec import QuerySpec
from core.query.untold_values import (
    Given,
    columns_read,
    sparql_conditions,
    spec_conditions,
    sql_conditions,
)

# Why an answer is passed on: its SQL reads a condition of the question nowhere.
CONDITION_UNREAD = "answer.condition_unread"
# What is said of it: that there is one, never which.
UNREAD_SAID = "질문에서 읽은 조건 가운데 이 경로의 SQL에 없는 것이 있어 이 답을 쓰지 않았습니다."

# A column of the knowledge: (its table's id, its name).
type Place = tuple[str, str]


def unread(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    fell: Fallthrough,
    given: Callable[[], Given],
    sql: str,
    source: str = "",
) -> list[str]:
    """The conditions of the question, as `spec` read it before it was passed on (`fell`), that
    `sql` tests nowhere, each by its first column (table.column); [] where the SQL is not read.
    `given`: what the spec's writer was given, asked for only where a word of it is held to.
    `source`: the SPARQL the SQL was made of, whose own conditions count as read."""
    tested = _tested(snapshot, sql, source)
    if tested is None:
        return []
    names = {column.casefold() for _, column in tested}
    called = {t.id: t.name for t in snapshot.tables}
    asked = [*_written(snapshot, spec), *_recorded(snapshot, _own_words(spec), given)]
    lost = [
        [f"{called[table]}.{column}" for table, column in places]
        for places in asked
        if not any(
            column.casefold() in names or _by_its_key(snapshot, table, tested)
            for table, column in places
        )
    ]
    if fell.difference == "condition_extra":
        # Named by no column, any of them may be the one no one asked for.
        lost = [
            columns
            for columns in lost
            if fell.column and not any(same_column(fell.column, column) for column in columns)
        ]
    return [columns[0] for columns in lost]


def _written(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[list[Place]]:
    """The columns of each condition a spec holds a column to: of a field of a JSON text, that
    field's and the column's holding it, read by an SQL as either."""
    found = []
    for kept in spec_conditions(with_field_columns(snapshot), spec):
        if not kept.direct or "null" in kept.op or any(c.partition_key for _, c in kept.columns):
            continue
        read = [(t.id, c.name) for t, c in kept.columns]
        fields = [(t.id, field_of(t, c.name)) for t, c in kept.columns]
        found.append([*read, *((table, field[0].name) for table, field in fields if field)])
    return found


def _own_words(spec: QuerySpec) -> list[Restricting]:
    """The words a spec that cannot say the question recorded as narrowing its rows, but those of
    the answer a follow-up edits. One that can say it holds them by its conditions."""
    if spec.answerable:
        return []
    before = previous_answer()
    shown = before.spec if before is not None else None
    carried = {r.words for r in shown.restricting} if shown is not None else set()
    return [r for r in spec.restricting if r.words not in carried]


def _recorded(
    snapshot: KnowledgeSnapshot, records: Sequence[Restricting], given: Callable[[], Given]
) -> list[list[Place]]:
    """The catalog columns each recorded word is kept by, of those that are the question's words."""
    found = []
    for record in records:
        ends = {by.strip().rsplit(".", 1)[-1].casefold() for by in record.by}
        places = [
            (t.id, c.name)
            for t in snapshot.tables
            for c in t.columns
            if c.name.casefold() in ends and any(_named(snapshot, by, t, c) for by in record.by)
        ]
        if places and given().quotes(record.words):
            found.append(places)
    return found


def _by_its_key(snapshot: KnowledgeSnapshot, table: str, tested: set[Place]) -> bool:
    """Whether the rows of `table` are kept by the key a relationship of it is by: by each of its
    columns, tested on either side."""
    return any(
        j.pairs
        and all(
            (j.child_table, child) in tested or (j.parent_table, parent) in tested
            for child, parent in j.pairs
        )
        for j in snapshot.joins
        if table in (j.child_table, j.parent_table)
    )


def _tested(snapshot: KnowledgeSnapshot, sql: str, source: str) -> set[Place] | None:
    """The columns the conditions of the SQL test, a step's own output read through to the columns
    it is made of, and those the SPARQL compares with a value; None where the SQL is not read."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError, RecursionError:
        return None
    resolved = columns_read(snapshot, tree)
    made: dict[str, list[exp.Expr]] = {}
    for item in tree.find_all(exp.Alias):
        made.setdefault(item.alias.casefold(), []).append(item.this)
    found: set[Place] = set()
    through: set[str] = set()
    left = [c for condition in _conditions(tree) for c in _compared(condition)]
    while left:
        column = left.pop()
        held = {(t.id, c.name) for t, c in resolved(column)}
        found |= held
        name = column.name.casefold()
        if name in through or (held and column.table):
            continue
        through.add(name)
        left += [c for value in made.get(name, ()) for c in value.find_all(exp.Column)]
    for kept in (*sql_conditions(snapshot, sql), *sparql_conditions(snapshot, source)):
        if kept.texts or kept.numbers:
            found |= {(t.id, c.name) for t, c in kept.columns}
    return found


def _conditions(tree: exp.Expr) -> Iterator[exp.Expr]:
    """What an SQL keeps or counts rows by: its WHERE (a FILTER's too), HAVING and ON, a CASE's or
    an IF's condition, and every comparison written anywhere else."""
    for clause in tree.find_all(exp.Where, exp.Having, exp.If, exp.Predicate):
        yield clause if isinstance(clause, exp.Predicate) else clause.this
    for join in tree.find_all(exp.Join):
        if (on := join.args.get("on")) is not None:
            yield on


def _compared(condition: exp.Expr) -> Iterator[exp.Column]:
    """The columns a condition tests: none of a test for NULL, nor of two columns held equal."""
    left = [condition]
    while left:
        node = left.pop()
        if isinstance(node, exp.Column):
            yield node
        elif not (
            (isinstance(node, exp.Is) and isinstance(node.expression, exp.Null))
            or (
                isinstance(node, exp.EQ | exp.NullSafeEQ) and _bare(node.left) and _bare(node.right)
            )
        ):
            left += list(node.iter_expressions())


def _bare(node: exp.Expr) -> bool:
    while isinstance(node, exp.Paren | exp.Cast | exp.TryCast):
        node = node.this
    return isinstance(node, exp.Column)
