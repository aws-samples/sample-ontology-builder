"""Whose id a column shows, held against what the same words show in the other answers of a request.

SQL a model writes heads a column in the question's words and reads it by the tables' own codes.
Asked for the rank of each order, equal scores by order ID, one read the id of the delivery each
order's score was counted from: the deliveries' ids stood under "order ID", and since each delivery
was of one order, every rank and score beside them was right (2026-12-31). Nothing in those rows
tells it, nor does the reader that reviews an answer: shown the SQL, it reads the word as the SQL
did, told whose id the column holds or asked to name it itself (24 readings of 24, that day).

The other answers do tell it. The parts of one request are its own words taken apart, and a word for
an id names one thing in all of them: beside that table another listed "order ID" and "delivery ID",
each by its own column. So the ids a later path's answer shows are held to those (`of_another`): the
same heading over another thing's ids, where a table its SQL reads holds the id the others show by
it. Its writer is told which column that is, and writes once more or keeps its SQL: told so of the
one above it showed the orders' ids, and ranked by them, 11 times of 11. An answer it keeps is
refused where another shows the id it holds by a word of its own, for the two words are then of two
things, and else is what its writer says the word means.

What a column's values are the ids of, the knowledge says (`_thing`): the concept it alone names one
of, else the key a join by it alone leads to, else its own table's key. Copies of a table by region
are several things by it: an answer over one is not held to the ids of another, which it reads none
of. No word is matched to a thing here, only the answers to each other.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from sqlglot import exp

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.entity_grain import _base, _bind, _Bound, _root, _traced
from core.query.spec import QuerySpec

# A thing, told apart from the others: a concept, or a table and its key.
type _Thing = tuple[str, str]
# What an id is shown through and stays the one it is.
_THROUGH = (exp.Paren, exp.Cast, exp.TryCast)


class Shown(Protocol):
    """An answer shown of the same request, or before it: its columns and what wrote them."""

    @property
    def engine(self) -> str: ...
    @property
    def sql(self) -> str: ...
    @property
    def columns(self) -> Sequence[str]: ...
    @property
    def spec(self) -> QuerySpec | None: ...


@dataclass(frozen=True)
class ShownId:
    """A column that shows an id as it is stored: its heading, the column it is read from, and
    whose id that is, by its name."""

    heading: str
    column: str
    thing: _Thing
    whose: str


@dataclass(frozen=True)
class Mixed:
    """An answer's id under a word by which another answer shows another thing's (`meant`), the
    column its SQL could show of that thing (`instead`), and the word of its own by which another
    answer shows this id (`apart`; "": none does): the two words are then of two things."""

    shown: ShownId
    meant: ShownId
    instead: str
    apart: str

    @property
    def said(self) -> str:
        """What the writer of the answer's SQL is told of it."""
        word, own = self.shown.heading, self.shown
        beside = f" 다른 결과는 이 컬럼을 '{self.apart}'(으)로 보입니다." if self.apart else ""
        return (
            f"같은 요청의 다른 결과에서 '{word}'은(는) {self.meant.column}({self.meant.whose})"
            f"인데, 이 SQL은 그 이름으로 {own.column}({own.whose})을(를) 보입니다.{beside} "
            f"질문의 '{word}'이(가) 그것이면 {self.instead}을(를) 보이고, 그 말로 정한 순서와 "
            "동점 처리도 그 컬럼으로 하세요."
        )


type Others = Callable[[], Sequence[Shown]]
_others: ContextVar[Others | None] = ContextVar("answers_beside", default=None)


@contextmanager
def answers_beside(read: Others) -> Iterator[None]:
    """`read`: the answers there are, when it is asked, to the other parts of the request a
    question is of, and those its conversation showed before it."""
    token = _others.set(read)
    try:
        yield
    finally:
        _others.reset(token)


def of_another(
    snapshot: KnowledgeSnapshot, question: str, sql: str, columns: Sequence[str]
) -> Mixed | None:
    """The first of an answer's ids that stands under another thing's word, as the other answers
    use it (module docstring); None where none does, or there are no others. The word is one the
    question says, and one no other answer uses of this id too."""
    read = _others.get()
    bound = _bind(snapshot, sql) if read is not None else None
    if read is None or bound is None or not (own := _of_sql(snapshot, bound, columns)):
        return None
    asked = _flat(question)
    own = [i for i in own if _flat(i.heading) in asked]
    beside = [i for other in (read() if own else ()) for i in _shown(snapshot, other)]
    for shown in own:
        word = _flat(shown.heading)
        named = [i for i in beside if _flat(i.heading) == word]
        if any(i.thing == shown.thing for i in named):
            continue
        apart = next((i.heading for i in beside if i.thing == shown.thing), "")
        for meant in named:
            if instead := _held_in(snapshot, bound, meant.thing):
                return Mixed(shown, meant, instead, apart)
    return None


def _flat(text: str) -> str:
    return "".join(text.casefold().split())


def _shown(snapshot: KnowledgeSnapshot, answer: Shown) -> list[ShownId]:
    """The ids an answer shows: by its spec where one wrote it, else by its SQL."""
    if answer.engine != "queryspec" or answer.spec is None:
        bound = _bind(snapshot, answer.sql)
        return _of_sql(snapshot, bound, answer.columns) if bound is not None else []
    tables = {t.id: t for t in snapshot.tables}
    dimensions = [d for d in answer.spec.dimensions if d.time_grain is None and not d.bins]
    found = [
        _id(snapshot, d.label, table, d.column)
        for d in dimensions
        if (table := tables.get(d.table)) is not None
    ]
    return [i for i in found if i is not None]


def _of_sql(snapshot: KnowledgeSnapshot, bound: _Bound, columns: Sequence[str]) -> list[ShownId]:
    root = _root(bound)
    if root is None or len(root.expressions) != len(columns):
        return []
    found = []
    for heading, shown in zip(columns, root.expressions, strict=True):
        value = shown.unalias()
        while isinstance(value, _THROUGH):
            value = value.this
        origin = _traced(bound, bound.levels[-1], value) if isinstance(value, exp.Column) else None
        if origin is not None and (one := _id(snapshot, heading, *origin)) is not None:
            found.append(one)
    return found


def _id(
    snapshot: KnowledgeSnapshot, heading: str, table: TableKnowledge, name: str
) -> ShownId | None:
    column = _column(table, name)
    if column is None or (thing := _thing(snapshot, table, column)) is None:
        return None
    return ShownId(heading, f"{table.name}.{column.name}", *thing)


def _column(table: TableKnowledge, name: str) -> ColumnKnowledge | None:
    return next((c for c in table.columns if c.name.lower() == name.lower()), None)


def _thing(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, column: ColumnKnowledge
) -> tuple[_Thing, str] | None:
    """What a column's values are the ids of, and its name; None of no id."""
    tables, passed = {t.id: t for t in snapshot.tables}, set[str]()
    while True:
        alone = [column.name]
        for concept in snapshot.concepts:
            if any(
                b.table == table.id and b.columns == alone and b.aligned for b in concept.bindings
            ):
                return ("concept", concept.name), concept.label or concept.name
        passed.add(table.id)
        leads = (
            (parent, found)
            for join in snapshot.joins
            if join.child_table == table.id and [child for child, _ in join.pairs] == alone
            if (parent := tables.get(join.parent_table)) is not None and parent.id not in passed
            if (found := _column(parent, join.pairs[0][1])) is not None
        )
        if (step := next(leads, None)) is None:
            break
        table, column = step
    if len(passed) > 1 or table.key_columns == alone or column.role == "identifier":
        return (table.id, column.name), table.label or table.name
    return None


def _held_in(snapshot: KnowledgeSnapshot, bound: _Bound, thing: _Thing) -> str:
    """The column of a table the SQL reads that holds a thing's ids, its own table's first; ""
    where it reads none."""
    read = {t.id: t for level in bound.levels for t in _base(bound, level).values()}
    held = [
        (t.key_columns != [c.name], f"{t.name}.{c.name}")
        for t in read.values()
        for c in t.columns
        if (found := _thing(snapshot, t, c)) is not None and found[0] == thing
    ]
    return min(held)[1] if held else ""
