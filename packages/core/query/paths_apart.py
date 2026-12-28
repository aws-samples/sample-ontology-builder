"""A column read by no named relationship, of a table the same rows are read to by a named one.

Trips counted by the owner of their car name a path for the owner's id (trip to car, car to its
owner) and may name none for the day that owner joined. Unsaid, that column is read by the nearest
relationship, the trip's own driver: another person's day (2026-12-27: an answer so read was
doubted, rightly, and refused). The writer said the role once and took it to hold for the table.
Whether it did only it can say: told once how each is read, it writes the path of both.

A follow-up says it once too, in the answer it edits: the trips by the car's owner, and then "only
those who joined this year". Where that answer read the people by one relationship alone and what is
new names none, the writer is told so. Several may be as near (the orders' buyer and receiver): the
person was asked again there of whom they had just been answered (2026-12-27). They are asked still
where the writer, told, names none.

So with one spec: the orders by the receiver's country, "only those of gold customers", the path
written for the country and none for the grade. The person was asked of whom, who had just said it.
Its writer is told first of the one it named, and what it leaves unsaid then is asked. Where it
named two, or reads one column both ways, which is meant is the person's to say. Nor is it told
where another table counted beside reads the column too: with none named, the plan may know it in
each by the code its rows name the thing by, and a path written there would be of both (across.via).

Compared over each level of a spec by itself (the question's rows, its inner question's), for each
table its figures count. A part with rows of its own (a condition of rows in another table, a
window's anchor) starts from those and is not compared. Nor are the columns of the rows counted
themselves, beside another row of their table (staff, by their boss's name): no relationship reads
them. What a definition placed in it reads is read as its owner said, and no path is the writer's
to write there: it is only what others are read beside.
"""

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass

from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.query.join_choice import Read, levels, read_from, route_description, starts_at
from core.query.plan.resolve_tables import relationships
from core.query.plan.same_rows import as_read
from core.query.spec import InnerQuery, QuerySpec

type _Path = tuple[str, ...]


@dataclass(frozen=True)
class Apart:
    """Columns of one table the same rows are read to by two relationships: `unsaid` by the
    `nearest`, no path named (none where several are as near), and `said` by the path `named`,
    beside them or, `before`, in the answer a follow-up edits."""

    table: str
    unsaid: tuple[str, ...]
    nearest: _Path
    said: tuple[str, ...]
    named: _Path
    before: bool = False


# Of the rows an answer counted, each table it read by one relationship throughout, with that one
# (empty where it named none) and the columns it read so.
type _Went = Mapping[tuple[str, str], tuple[_Path, tuple[str, ...]]]


def paths_apart(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, before: QuerySpec | None = None
) -> list[Apart]:
    """The tables `spec` reads some columns of by a named relationship and others by none,
    where the two reach other rows; and those it reads by none that `before`, the spec of the
    answer a follow-up edits, read by one alone. Not one of which it reads one column both ways:
    those are two roles told apart."""
    went = _went(snapshot, before) if before is not None else {}
    read = canonical_tables(spec, snapshot.table_aliases)
    return [found for level in levels(read) for found in _of_level(snapshot, level, went)]


def _went(snapshot: KnowledgeSnapshot, before: QuerySpec) -> _Went:
    ways: dict[tuple[str, str], dict[_Path, list[str]]] = {}
    for level in levels(canonical_tables(before, snapshot.table_aliases)):
        for start, references in read_from(snapshot, level).items():
            for path, table, column in _named(snapshot, start, references):
                ways.setdefault((start, table), {}).setdefault(path, []).append(column)
    return {
        at: (path, tuple(dict.fromkeys(said)))
        for at, by in ways.items()
        if len(by) == 1
        for path, said in by.items()
    }


def _named(
    snapshot: KnowledgeSnapshot, start: str, references: Iterable[Read]
) -> Iterator[tuple[_Path, str, str]]:
    """The path each column is read by from the rows of `start` (empty where none is named), with
    its table and its name; none where it starts from other rows."""
    joins = {join.id: join for join in snapshot.joins}
    for ref in (read.ref for read in references):
        if starts_at(joins, ref.via, start):
            yield tuple(ref.via), ref.table, ref.column


def _of_level(
    snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery, went: _Went
) -> Iterator[Apart]:
    counted = read_from(snapshot, level)
    for start, references in counted.items():
        named: dict[str, dict[_Path, list[str]]] = {}
        for path, table, column in _named(snapshot, start, references):
            if path:
                named.setdefault(table, {}).setdefault(path, []).append(column)
        unsaid: dict[str, list[str]] = {}
        for read in references:
            if not read.ref.via and not read.placed and read.ref.table != start:
                unsaid.setdefault(read.ref.table, []).append(read.ref.column)
        for table, left_out in unsaid.items():
            nearest = relationships(snapshot, start, table)
            one = nearest[0] if len(nearest) == 1 else ()
            alike = [tuple(join.id for join in chain) for chain in one]
            alike += _further(snapshot, alike[0]) if alike else []
            columns = tuple(dict.fromkeys(left_out))
            by, told = named.get(table, {}), False
            for path, said in by.items() if alike else ():
                if path not in alike and not {*said} & {*left_out}:
                    told = True
                    beside = tuple(dict.fromkeys(said))
                    yield Apart(table, columns, alike[0], beside, path)
            if told or not nearest:
                continue
            path, before = went.get((start, table), ((), ()))
            if path and path not in alike and not by.keys() - {path}:
                if not {*by.get(path, ())} & {*left_out}:
                    near = alike[0] if alike else ()
                    yield Apart(table, columns, near, before, path, before=True)
            elif not alike and len(by) == 1 and not _elsewhere(counted, start, table, columns):
                [(path, said)] = by.items()
                if not {*said} & {*left_out}:
                    yield Apart(table, columns, (), tuple(dict.fromkeys(said)), path)


def _elsewhere(
    counted: Mapping[str, Iterable[Read]], start: str, table: str, columns: tuple[str, ...]
) -> bool:
    """Whether the rows of another table counted than `start` read one of these columns too."""
    return any(
        read.ref.table == table and read.ref.column in columns
        for other, reads in counted.items()
        if other != start
        for read in reads
    )


def _further(snapshot: KnowledgeSnapshot, nearest: _Path) -> list[_Path]:
    """The ways of more joins that reach the row the nearest does from every row, as the analysis
    read them (KnowledgeSnapshot.same_rows)."""
    read = [
        [tuple(join.id for join in chain) for chain in as_read(snapshot, fact)]
        for fact in snapshot.same_rows
    ]
    return [path for paths in read if nearest in paths for path in paths]


def repair(snapshot: KnowledgeSnapshot, apart: list[Apart]) -> str:
    """What the writer is told of each: how both are read, and to say which it means."""
    return "\n".join(_told(snapshot, one) for one in apart)


def _told(snapshot: KnowledgeSnapshot, one: Apart) -> str:
    unsaid = _columns(snapshot, one.table, one.unsaid)
    whose = "이 질문이 고치는 앞 답은 같은 표의" if one.before else "같은 표의"
    said = f"{whose} {_columns(snapshot, one.table, one.said)}은 via {_path(snapshot, one.named)}로"
    if not one.nearest:
        rows = "앞 답의 그 행을" if one.before else "같은 행을"
        return (
            f"{unsaid}에는 via가 없는데, 그 표로 가는 관계는 여럿입니다. {said} 읽었습니다. "
            f"{rows} 두고 한 말이면 같은 via를 적고, 질문이 다른 관계를 말했으면 그 관계를 "
            "via로 적으세요. 어느 쪽인지 알 수 없으면 비워 두세요. 그러면 사람에게 묻습니다. "
            "나머지는 그대로 두세요."
        )
    return (
        f"{unsaid}에는 via가 없어서 가장 가까운 관계 {_path(snapshot, one.nearest)}로 읽힙니다. "
        f"{said} 읽었으므로 서로 다른 행입니다. 같은 행을 말한 것이면 앞의 컬럼에도 뒤의 via를 "
        "적고, 다른 행을 말한 것이면 앞의 관계를 via로 적으세요. 나머지는 그대로 두세요."
    )


def _path(snapshot: KnowledgeSnapshot, via: _Path) -> str:
    return f"{json.dumps(via)}({route_description(snapshot, via)[0]})"


def _columns(snapshot: KnowledgeSnapshot, table: str, columns: tuple[str, ...]) -> str:
    return ", ".join(f"{table}.{name}({labelled(snapshot, table, name)})" for name in columns)
