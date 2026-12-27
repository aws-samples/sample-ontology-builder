"""A state a table holds day by day, added up over its days only where the words say so.

"The litres in each tank are read every morning": a row for each tank and day, and the total of
that column over all its rows counts the same water once for every morning it stood there. It
looks as right as any total does, and two readings of "the water in all the tanks" write it
alike. Whether the state of one day is meant (the last, the one a month begins with) or each
day's added to the next one's, as a bill by the day has it, is the words' to say. A table of the
same form may hold what came about on each day alone, what a shop sold, and its total is right:
the form does not tell the two apart. A reading that adds the days up is told back, and holds
only with words that say they are, the document's or those the catalog shows of the very column
(`Record.days_added`).

That a table is kept so is the analysis's (TableKnowledge.time_character: `periodic`, a row of
each thing for each date). What a reading does with it is told by how it is made (`added_up`):

- a total of such a number grows with the days its rows are of, and so does how many rows there
  are. One divided by the other is of one day again: the average of a day, the part that one
  state is of another;
- the rows of a day a condition names, the one row `one_row` leaves of each thing, and the last
  value of each (MAX_BY) are each of one day;
- an average, the most and the least of many days are of all of them and count nothing twice, and
  how many rows there are is on how many days something was so. None of these is told back.
"""

from collections.abc import Callable, Iterator, Sequence, Set
from typing import NamedTuple

from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.spec import (
    Condition,
    ConditionTree,
    Expression,
    FigureFormula,
    Measure,
    OneRow,
    condition_columns,
)
from core.query.written_sql import OVER, Each, Limit, formula_of


class State(NamedTuple):
    """A number of each row of a table kept day by day (`of`), by the column that holds it."""

    of: str
    table: str
    column: str


class _Of(NamedTuple):
    """How a number grows with the days of the rows it is made of (`days`: once over for a total
    or a count of them, and the other way for what it is divided by), and the states it adds up."""

    days: int = 0
    added: frozenset[State] = frozenset()


def added_up(
    view: KnowledgeSnapshot,
    measures: Sequence[Measure],
    over: Each | None,
    limits: Sequence[Limit],
    one_row: OneRow | None,
) -> list[State]:
    """The states a calculation adds up over the days they are of, in order: those of its
    number, of the number of each thing that is made of (`over`), and of what things are held to
    (`limits`)."""
    dated = {t.id: days for t in view.tables if (days := days_of(t))}

    def of_rows(m: Measure) -> _Of:
        table = m.table or ""
        days = dated.get(table)
        if not days or _of_one_day(m, days, one_row):
            return _Of()
        if m.aggregation == "sum":
            numbers = [(table, m.column)] if m.column else _numbers(m.expression, table, days)
            return _Of(1, frozenset(State(table, *x) for x in numbers))
        differ = m.aggregation == "count_distinct" and m.column in days
        return _Of(1 if m.aggregation == "count" or differ else 0)

    # What is made of the number of each thing grows as that does: the things are as many.
    each = [] if over is None else _made(over.measures, of_rows)

    def of_things(m: Measure) -> _Of:
        return each[int((m.column or "")[1:])] if m.table == OVER else of_rows(m)

    numbers = [_made(measures, of_things), *(_made(x.of.measures, of_rows) for x in limits)]
    last = [of[-1] for of in numbers if of]
    return sorted({state for of in last if of.days for state in of.added})


def days_of(table: TableKnowledge) -> frozenset[str]:
    """The columns that say which day a row is of, of a table that holds the state of each thing
    once for each day; none of any other."""
    if table.time_character != "periodic":
        return frozenset()
    grain = [c.name for c in table.columns if c.role == "time" and c.name in table.grain_columns]
    return frozenset([*table.temporal_partition_keys, *grain])


def _made(measures: Sequence[Measure], one: Callable[[Measure], _Of]) -> list[_Of]:
    """What each of these figures is of: `one` of an aggregate, and of what is made of others
    what those before it make."""

    def of(e: FigureFormula) -> _Of:
        if e.measure is not None:
            return found[e.measure]
        if e.left is None or e.right is None:
            return _Of()
        a, b = of(e.left), of(e.right)
        days = max(a.days, b.days, key=abs)
        if e.op in ("*", "/"):
            days = a.days + b.days if e.op == "*" else a.days - b.days
        return _Of(days, a.added | b.added)

    found: list[_Of] = []
    for m in measures:
        found.append(one(m) if m.derive is None else of(formula_of(m.derive)))
    return found


def _of_one_day(m: Measure, days: Set[str], one_row: OneRow | None) -> bool:
    """Whether the rows a figure is made of are no state counted again for every day: the one row
    of each thing, or those of the days a condition names."""
    if one_row is not None and one_row.table == m.table and not days & {*one_row.each}:
        return True
    return any(_names_a_day(c, m.table or "", days) for c in m.filters)


def _names_a_day(c: Condition | ConditionTree, table: str, days: Set[str]) -> bool:
    """Whether the rows a condition keeps are of the days it names, one or some of them: not
    those from a day on, nor those until one."""
    if isinstance(c, Condition):
        ends = c.value if isinstance(c.value, list) else [c.value]
        named = c.op in ("=", "in") or (c.op == "between" and len({*ends}) == 1)
        return named and c.table == table and c.column in days
    if c.all_of or c.any_of:
        each = [_names_a_day(x, table, days) for x in c.items]
        return any(each) if c.all_of else all(each)
    held = c.columns or c.compared
    if held is None or held.op != "=":
        return False
    return any(of == table and column in days for of, column in condition_columns(c))


def _numbers(e: Expression | None, table: str, days: Set[str]) -> Iterator[tuple[str, str]]:
    """The columns whose own number a number of the row is made of: what a case gives, and not
    what it goes by, nor what it gives on a day it names."""
    if e is None:
        return
    if e.column is not None:
        yield e.column.table, e.column.column
    if e.case is None:
        for x in e.inside():
            yield from _numbers(x, table, days)
        return
    for b in e.case.branches:
        if not _names_a_day(b.when, table, days):
            yield from _numbers(b.then, table, days)
    yield from _numbers(e.case.otherwise, table, days)
