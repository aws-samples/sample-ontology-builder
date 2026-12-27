"""A column read by no named relationship, of a table the same rows are read to by a named one.

Trips counted by the owner of their car name a path for the owner's id (trip to car, car to its
owner) and may name none for the day that owner joined. Unsaid, that column is read by the nearest
relationship, the trip's own driver: another person's day (2026-12-27: an answer so read was
doubted, rightly, and refused). The writer said the role once and took it to hold for the table.
Whether it did only it can say: told once how each is read, it writes the path of both.

Compared over each level of a spec by itself (the question's rows, its inner question's), for each
table its figures count. A part with rows of its own (a condition of rows in another table, a
window's anchor) starts from those and is not compared, nor is a table reached by several nearest
relationships: the compiler asks which (path.ambiguous). Nor are the columns of the rows counted
themselves, beside another row of their table (staff, by their boss's name): no relationship reads
them. What a definition placed in it reads is read as its owner said, and no path is the writer's
to write there: it is only what others are read beside.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass

from pydantic import BaseModel

from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.query.join_choice import route_description
from core.query.plan.resolve_tables import relationships
from core.query.plan.same_rows import as_read
from core.query.spec import (
    Between,
    ColumnRef,
    Condition,
    Dimension,
    InnerQuery,
    Mapped,
    OneRow,
    QuerySpec,
    RowsIn,
    Window,
)

type _Path = tuple[str, ...]
type _Reference = Condition | Dimension | ColumnRef | Mapped

# A part of a figure, a breakdown or a condition that reads rows of a table of its own: what it
# names starts from those rows.
_OF_ITS_OWN = (RowsIn, Window, Between, OneRow)


# What marks a part of a spec the code wrote where a definition was named.
_PLACED = ("held", "narrowed")


@dataclass(frozen=True)
class Apart:
    """Columns of one table the same rows are read to by two relationships: `unsaid` by the
    `nearest`, no path named, and `said` by the path `named`."""

    table: str
    unsaid: tuple[str, ...]
    nearest: _Path
    said: tuple[str, ...]
    named: _Path


def paths_apart(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Apart]:
    """The tables `spec` reads some columns of by a named relationship and others by none,
    where the two reach other rows. Not one of which it reads one column both ways: those are
    two roles told apart."""
    read = canonical_tables(spec, snapshot.table_aliases)
    levels = (read, read.over) if read.over is not None else (read,)
    return [found for level in levels for found in _of_level(snapshot, level)]


def _of_level(snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery) -> Iterator[Apart]:
    joins = {join.id: join for join in snapshot.joins}
    for start, references in _by_start(snapshot, level).items():
        named: dict[str, dict[_Path, list[str]]] = {}
        unsaid: dict[str, list[str]] = {}
        for ref, placed in references:
            if not ref.via:
                if not placed:
                    unsaid.setdefault(ref.table, []).append(ref.column)
            elif (first := joins.get(ref.via[0])) is not None and first.child_table == start:
                named.setdefault(ref.table, {}).setdefault(tuple(ref.via), []).append(ref.column)
        for table, paths in named.items():
            nearest = relationships(snapshot, start, table)
            if len(nearest) != 1 or table not in unsaid or table == start:
                continue
            alike = [tuple(join.id for join in chain) for chain in nearest[0]]
            alike += _further(snapshot, alike[0])
            for path, said in paths.items():
                if path not in alike and not {*said} & {*unsaid[table]}:
                    columns = (tuple(dict.fromkeys(names)) for names in (unsaid[table], said))
                    left_out, beside = columns
                    yield Apart(table, left_out, alike[0], beside, path)


def _further(snapshot: KnowledgeSnapshot, nearest: _Path) -> list[_Path]:
    """The ways of more joins that reach the row the nearest does from every row, as the analysis
    read them (KnowledgeSnapshot.same_rows)."""
    read = [
        [tuple(join.id for join in chain) for chain in as_read(snapshot, fact)]
        for fact in snapshot.same_rows
    ]
    return [path for paths in read if nearest in paths for path in paths]


def _by_start(
    snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery
) -> dict[str, list[tuple[_Reference, bool]]]:
    """Of each table whose rows a level counts or lists, what is read from them (_read): what each
    of its figures reads of its own, and what is said of all of them."""
    on = {metric.id: metric.table for metric in snapshot.metrics}
    # An inner query a definition is, the code wrote whole.
    placed = isinstance(level, InnerQuery) and level.narrowed is not None
    shared = list(_read([level.dimensions, level.filters, level.period], placed))
    found: dict[str, list[tuple[_Reference, bool]]] = {}
    for measure in level.measures:
        if table := on.get(measure.metric) if measure.metric else measure.table:
            found.setdefault(table, [*shared]).extend(_read(measure, placed))
    if isinstance(level, QuerySpec) and level.records_from is not None:
        found.setdefault(level.records_from.table, [*shared])
    return found


def _read(value: object, placed: bool = False) -> Iterator[tuple[_Reference, bool]]:
    """Every column `value` reads from the rows it is said of, and whether a definition placed in
    it does (plan/held.placed)."""
    if isinstance(value, list | tuple):
        for item in value:
            yield from _read(item, placed)
    elif isinstance(value, Condition | Dimension | ColumnRef | Mapped) and value.column:
        # One of a membership is reached by its bridge.
        if not (isinstance(value, Dimension) and value.membership is not None):
            yield value, placed
    elif isinstance(value, BaseModel) and not isinstance(value, _OF_ITS_OWN):
        placed = placed or any(getattr(value, tag, None) is not None for tag in _PLACED)
        for name in type(value).model_fields:
            yield from _read(getattr(value, name), placed)


def repair(snapshot: KnowledgeSnapshot, apart: list[Apart]) -> str:
    """What the writer is told of each: how both are read, and to say which it means."""
    return "\n".join(
        f"{_columns(snapshot, one.table, one.unsaid)}에는 via가 없어서 가장 가까운 관계 "
        f"{_path(snapshot, one.nearest)}로 읽힙니다. 같은 표의 "
        f"{_columns(snapshot, one.table, one.said)}은 via {_path(snapshot, one.named)}로 "
        "읽었으므로 서로 다른 행입니다. 같은 행을 말한 것이면 앞의 컬럼에도 뒤의 via를 적고, "
        "다른 행을 말한 것이면 앞의 관계를 via로 적으세요. 나머지는 그대로 두세요."
        for one in apart
    )


def _path(snapshot: KnowledgeSnapshot, via: _Path) -> str:
    return f"{json.dumps(via)}({route_description(snapshot, via)[0]})"


def _columns(snapshot: KnowledgeSnapshot, table: str, columns: tuple[str, ...]) -> str:
    return ", ".join(f"{table}.{name}({labelled(snapshot, table, name)})" for name in columns)
