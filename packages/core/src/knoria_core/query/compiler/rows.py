"""The rows one table's figures are counted over: the table, the parents its columns are
read from, and how a column is named in the query.

Other tables are reached through measured N:1 joins only (child -> parent), so a join
never multiplies the counted rows. A join into one code group carries that group's
condition; a daily parent is read on the child row's own day when the join is aligned
by date, otherwise on its newest partition.
"""

from dataclasses import dataclass, field

from sqlglot import exp

from knoria_core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.sql import aligned_days, column_type, newest_partition, typed
from knoria_core.query.compiler.knowledge import has_column, join_path
from knoria_core.sqltree import Names, all_of, cast
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref


@dataclass
class Rows:
    snapshot: KnowledgeSnapshot
    base: TableKnowledge
    names: Names
    alias: str = ""
    # Joins beside the rows, in order: the parents, and the other tables a stage adds.
    joins: list[exp.Join] = field(default_factory=list)
    # One alias per join, not per table: a user's first and last country are two joins
    # into the same country table.
    _joined: dict[str, str] = field(default_factory=dict)
    # A table whose rows are joined beside each counted row (the periods it falls in),
    # read through its own alias.
    beside: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.alias = self.alias or self.names("t")

    def via(self, path: list[JoinKnowledge]) -> str:
        """The alias the last table of `path` is read through, joining what is missing."""
        current = self.alias
        for join in path:
            if join.id in self._joined:
                current = self._joined[join.id]
                continue
            child, parent = current, self.names("t")
            self._joined[join.id] = current = parent
            parent_table = self.snapshot.table(join.parent_table)
            on: list[exp.Expression] = [
                exp.EQ(this=col(child, c), expression=col(parent, p)) for c, p in join.pairs
            ]
            on += [
                exp.EQ(
                    this=col(parent, c),
                    expression=typed(column_type(parent_table, c), v),
                )
                for c, v in join.parent_conditions
            ]
            if join.aligned_on:
                # Both daily: each child row meets its own day's parent row.
                day_child, day_parent = aligned_days(
                    join, self.snapshot.table(join.child_table), parent_table
                )
                on.append(
                    exp.EQ(
                        this=cast(col(child, day_child), "VARCHAR"),
                        expression=cast(col(parent, day_parent), "VARCHAR"),
                    )
                )
            else:
                on += newest_partition(parent_table, parent)
            self.join(table_ref(parent_table.database, parent_table.name, parent), on, "LEFT")
        return current

    def join(self, source: exp.Expression, on: list[exp.Expression], side: str = "") -> None:
        self.joins.append(exp.Join(this=source, on=all_of(on), **({"side": side} if side else {})))

    def column(
        self, table_id: str, column: str, path: list[JoinKnowledge] | None = None
    ) -> exp.Column:
        """How the query names `column` of `table_id`: the counted table's own, a parent's
        through its joins, or a table joined beside."""
        has_column(self.snapshot, table_id, column)
        if table_id in self.beside and table_id != self.base.id and not path:
            return col(self.beside[table_id], column)
        if path is None:
            path = join_path(self.snapshot, self.base.id, table_id)
        return col(self.via(path), column)

    def source(self) -> exp.Table:
        return table_ref(self.base.database, self.base.name, self.alias)
