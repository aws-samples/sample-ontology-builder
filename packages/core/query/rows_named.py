"""Whether what a spec says of a row is said of the rows a document's rule names: those it leaves
out of every figure (core.query.uncounted_rows), those that say themselves that they repeat another
(core.query.repeated_rows).

A question of those rows is answered as its writer wrote it, and any other without them. How its
conditions are written tells nothing ("not done", where the only others are the ones called off, is
of those called off), so what they let in is told on made-up rows (core.query.same_figures), of
each column no more than the values it is known to hold. Conditions on one row are of a rule's rows
(`of`) where they let one of those in and nothing else; or where one of them names a value and, of
the rows that hold it, they let in none but those ("done or called off"). A value is named by what
lets it in by itself (`=`, `in`, `like`, or the like turned round), never by what leaves others
out: "not done" names none, and is of the rest, whoever they are.

What is not computed of a condition is taken to be as its writer wrote it: of those rows.
"""

from collections.abc import Iterable, Iterator, Sequence

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.same_figures import dates_of, met_by_some
from core.query.spec import Condition, ConditionTree, condition_leaves

type Rows = Condition | ConditionTree

# What names a value it lets in, and what does where it is not to hold.
_NAMING = frozenset({"=", "in", "like"})
_NAMING_IF_NOT = frozenset({"!=", "not in", "not like"})


class Named:
    """What conditions let in, told on made-up rows of the knowledge they are read on."""

    def __init__(self, snapshot: KnowledgeSnapshot):
        self._snapshot = snapshot
        self._met: dict[str, bool | None] = {}

    def some(self, *said: Rows) -> bool | None:
        """Whether a row may meet all of these, holding of each column one of the values it is known
        to have: None where that is not computed here."""
        whole = ConditionTree(all_of=[*said, *self._known(said)])
        key = whole.model_dump_json()
        if key not in self._met:
            self._met[key] = met_by_some(whole, dates_of(self._snapshot, whole))
        return self._met[key]

    def of(self, rows: Rows, said: Sequence[Rows]) -> bool:
        """Whether conditions on one row are of `rows` (module doc). None at all are of no rows."""
        if not said:
            return False
        others = ConditionTree(none_of=[rows])
        lets_in = self.some(*said, rows)
        if lets_in is False:
            return False
        if lets_in is None or self.some(*said, others) is not True:
            return True
        for table, name, value in self._named(rows, said):
            held = Condition(table=table, column=name, op="=", value=value)
            if self.some(*said, held, rows) and self.some(*said, held, others) is False:
                return True
        return False

    def _named(self, rows: Rows, said: Sequence[Rows]) -> Iterator[tuple[str, str, str]]:
        """Each value these conditions name of a column `rows` are told by, of those they and `rows`
        write and those the column is known to hold."""
        told = {(x.table, x.column) for x, _ in leaves([rows])}
        every = [x for x, _ in leaves([*said, rows])]
        for leaf, so in leaves(said):
            column = (leaf.table, leaf.column)
            if column not in told or leaf.op not in (_NAMING if so else _NAMING_IF_NOT):
                continue
            as_said: Rows = leaf if so else ConditionTree(none_of=[leaf])
            written = [v for x in every if (x.table, x.column) == column for v in values_of(x)]
            for value in dict.fromkeys([*written, *self._values(*column)]):
                held = Condition(table=leaf.table, column=leaf.column, op="=", value=value)
                if self.some(as_said, held):
                    yield *column, value

    def _known(self, said: Sequence[Rows]) -> Iterator[Rows]:
        """What the columns these conditions read are known to hold, where every value of one is:
        none is missing where the knowledge does not say that some are."""
        read = [x for c in said for x in condition_leaves(c) if isinstance(x, Condition)]
        for table, name in dict.fromkeys((x.table, x.column) for x in read):
            if not (known := self._values(table, name)):
                continue
            named = [
                v
                for x in read
                if (x.table, x.column) == (table, name) and x.op in ("=", "in")
                for v in values_of(x)
            ]
            held = Condition(
                table=table, column=name, op="in", value=list(dict.fromkeys([*known, *named]))
            )
            none = Condition(table=table, column=name, op="is null", value="")
            empty = self._column(table, name)
            yield ConditionTree(any_of=[held, none]) if empty and empty.empty_share else held

    def _values(self, table: str, name: str) -> list[str]:
        """Every value a column holds, where the knowledge lists all of them; else none."""
        column = self._column(table, name)
        return column.values if column is not None else []

    def _column(self, table: str, name: str) -> ColumnKnowledge | None:
        of = next((t for t in self._snapshot.tables if t.id == table), None)
        return next((c for c in of.columns if c.name == name), None) if of is not None else None


def leaves(said: Iterable[Rows], so: bool = True) -> Iterator[tuple[Condition, bool]]:
    """Each condition on a column of these, and whether it is to hold (`so`) or not."""
    for c in said:
        if isinstance(c, Condition):
            yield c, so
        else:
            yield from leaves([*c.all_of, *c.any_of], so)
            yield from leaves(c.none_of, not so)


def values_of(c: Condition) -> list[str]:
    """The values a condition writes of its column, one written alone as the list of it."""
    return [str(v) for v in (c.value if isinstance(c.value, list) else [c.value])]
