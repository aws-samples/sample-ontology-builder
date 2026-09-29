"""The rows each table's class holds in the Ontop mapping: those its rules keep, each one
subject named by its counted key. One definition, read by the mapping, by the database
metadata Ontop translates with, and by the step that makes Ontop's SQL runnable.

Ontop reads R2RML under RDF set semantics: a subject IRI is one row, and whatever the
mapping gives it is merged. Two rows sharing an IRI become one (a sum counts them
once), and a row whose IRI takes a NULL is no row at all. So a table is in the mapping
only when its key was counted unique (`key_verified`), and the IRI is built from the
key's parts as the count read them (a NULL part as ''): rows the count told apart, the
IRI tells apart. A table whose key was not counted is left out: no SQL on Athena names
one of its rows twice alike.

The rules no figure counts (a table's own exclusions, those it inherits from what its
rows belong to) are the compiler's, knowledge/sql.py: here they are the rows view each
class reads, so an answer through Ontop leaves out what the compiler's does, whatever
SPARQL the model writes.

Ontop cannot take such a view as it is: it translates offline (no database to ask a
view's columns), and it unfolds a view it parses into its base table, losing any key
declared on a column the view computes (it then joins the table to itself for each
property read). So each table is declared to Ontop as a relation of its own, in a
schema naming the knowledge version (`relation_schema`), with the view's columns and
the key on them; Ontop's SQL reads those relations, and `expand` puts each view in the
place of its relation before the SQL runs.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from knoria_core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from knoria_core.knowledge.sql import (
    JoinDayMismatch,
    aligned_days,
    exclusions,
    inherited_exclusion_conditions,
    newest_partition,
)
from knoria_core.sqltree import DIALECT, Names, all_of, cast, fragment, render
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

log = logging.getLogger(__name__)

# The mapping's form, published beside it (MAPPING_FORMAT_FILE; none: form 1): 1, each
# class reads its table as it is; 2, each reads its table's rows view, a relation of its
# own that `expand` replaces; 3, joins aligned by date meet on the views' day columns
# and others into a dated parent its newest relation. A release answers through Ontop
# the forms it reads; one rolled back to must read every active version's
# (scripts/rollback_to.py checks).
MAPPING_FORMAT = 3
READS_MAPPING_FORMATS = (1, 2, 3)
MAPPING_FORMAT_FILE = "mapping-format.json"


class ExpandError(ValueError):
    """Ontop's SQL names a relation this knowledge does not declare: written for another
    version of it, or not by this mapping."""


def relation_schema(snapshot: KnowledgeSnapshot) -> str:
    return f"knoria_rows_v{snapshot.version:04d}"


def relation_name(table: TableKnowledge) -> str:
    return table.id.replace(".", "__")


def mapped(table: TableKnowledge) -> bool:
    """Whether the table is in the mapping: its rows can each be named by a counted key."""
    return table.key_verified and bool(table.key_columns)


def mapped_tables(snapshot: KnowledgeSnapshot) -> list[TableKnowledge]:
    return [t for t in snapshot.tables if mapped(t)]


def _named_apart(prefix: str, parts: list[str], taken: set[str]) -> list[tuple[str, str]]:
    found = []
    for index, part in enumerate(parts):
        name = f"{prefix}_{index}"
        while name in taken:
            name = f"_{name}"
        taken.add(name)
        found.append((name, part))
    return found


def key_columns(table: TableKnowledge) -> list[tuple[str, str]]:
    """(the view's column, the key column it is made of) for each part of the table's
    key: named apart from every column the table has."""
    return _named_apart(
        "knoria_key", list(table.key_columns), {c.name.lower() for c in table.columns}
    )


def mapped_joins(snapshot: KnowledgeSnapshot) -> list[JoinKnowledge]:
    """The joins the mapping holds: between mapped tables, and, aligned by date, only
    with both days written alike (knowledge/sql.py aligned_days); one that is not would
    meet no row, so it is left out, said with its code."""
    mapped = {t.id: t for t in mapped_tables(snapshot)}
    kept = []
    for join in snapshot.joins:
        child, parent = mapped.get(join.child_table), mapped.get(join.parent_table)
        if child is None or parent is None:
            continue
        if join.aligned_on:
            try:
                aligned_days(join, child, parent)
            except JoinDayMismatch as error:
                log.warning("%s join=%s", error.code, join.id)
                continue
        kept.append(join)
    return kept


def day_columns(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[tuple[str, str]]:
    """(the view's column, the date column it is made of) for each column a join aligned
    by date (JoinKnowledge.aligned_on) reads of the table, as text: the compiler joins a
    child row to its own day's parent row comparing the two as text too (knowledge/sql.py
    _joined). Named apart from the table's columns and its key's."""
    days = sorted(
        {
            j.aligned_on[0]
            for j in mapped_joins(snapshot)
            if j.aligned_on and j.child_table == table.id
        }
        | {
            j.aligned_on[1]
            for j in mapped_joins(snapshot)
            if j.aligned_on and j.parent_table == table.id
        }
    )
    taken = {c.name.lower() for c in table.columns} | {n for n, _ in key_columns(table)}
    return _named_apart("knoria_day", days, taken)


def day_column(snapshot: KnowledgeSnapshot, table: TableKnowledge, column: str) -> str:
    return next(name for name, day in day_columns(snapshot, table) if day == column)


# A relation of a dated table read on its newest partition alone: what a join into it
# not aligned by date meets, as the compiler's does. "$" is in no catalog name.
NEWEST = "$newest"


def newest_relation_name(table: TableKnowledge) -> str:
    return relation_name(table) + NEWEST


def met_on_newest(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> bool:
    """Whether the join meets its parent on the parent's newest partition: a dated parent,
    not aligned by date (as the compiler joins it, knowledge/sql.py _joined)."""
    return bool(snapshot.table(join.parent_table).temporal_partition_keys) and not join.aligned_on


def newest_tables(snapshot: KnowledgeSnapshot) -> list[TableKnowledge]:
    """The mapped tables some join meets on their newest partition."""
    met = {j.parent_table for j in mapped_joins(snapshot) if met_on_newest(snapshot, j)}
    return [t for t in mapped_tables(snapshot) if t.id in met]


def _key_value(ref: exp.Expression) -> exp.Expression:
    """A key part as the count read it (verify._unique, link.key_sql): text, NULL as ''."""
    return fragment("COALESCE(CAST(:k AS VARCHAR), '')", k=ref)


def _computed(snapshot: KnowledgeSnapshot, table: TableKnowledge, alias: str):
    """The view's columns made of the table's: its key's parts, its aligned dates."""
    made = {name: _key_value(col(alias, key)) for name, key in key_columns(table)}
    made |= {name: cast(col(alias, day), "VARCHAR") for name, day in day_columns(snapshot, table)}
    return made


def view_columns(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> list[str]:
    """Every column of the table's rows view: the table's own, then those made of them."""
    return [
        *(c.name for c in table.columns),
        *(n for n, _ in key_columns(table)),
        *(n for n, _ in day_columns(snapshot, table)),
    ]


def rows_view(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    columns: Iterable[str] | None = None,
    names: Names | None = None,
    newest: bool = False,
) -> exp.Select:
    """The rows of the table's class: the table's rows its rules keep, with its key's
    parts as the IRI reads them. `columns`: the view's columns a query reads (default
    every one); `names`: the aliases of the query it goes into; `newest`: its newest
    partition alone (as the knowledge says it now)."""
    names = names or Names()
    alias = names("t")
    made = _computed(snapshot, table, alias)
    wanted = list(columns) if columns is not None else view_columns(snapshot, table)
    select: list[exp.Expression] = []
    for name in dict.fromkeys(wanted):
        value = made[name] if name in made else col(alias, name)
        select.append(exp.alias_(value, name, quoted=True))
    # A query reading no column of it (a count of its rows) still reads its rows.
    view = exp.select(*(select or [exp.alias_(exp.Literal.number(1), "one")])).from_(
        table_ref(table.database, table.name, alias)
    )
    kept = all_of(
        [
            *exclusions(snapshot, table, alias),
            *inherited_exclusion_conditions(snapshot, table, alias, names),
            *(newest_partition(table, alias) if newest else []),
        ]
    )
    return view.where(kept) if kept is not None else view


class _Fresh(Names):
    """Aliases none of `taken` (the names Ontop's query already uses)."""

    def __init__(self, taken: set[str]) -> None:
        super().__init__()
        self._taken = taken

    def __call__(self, prefix: str) -> str:
        while True:
            name = super().__call__(prefix)
            if name.lower() not in self._taken:
                self._taken.add(name.lower())
                return name


@dataclass(frozen=True)
class Expanded:
    """Ontop's SQL made runnable, and the tables whose rows views it reads."""

    sql: str
    tables: tuple[TableKnowledge, ...] = ()


def expand(sql: str, snapshot: KnowledgeSnapshot) -> Expanded:
    """Ontop's SQL with each relation of the mapping replaced by its rows view, reading
    only the columns the query reads of it; ExpandError when it names a relation of
    another version, or one this knowledge does not map. SQL naming none is as it was."""
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    ours = relation_schema(snapshot).lower()
    tables = {relation_name(t).lower(): (t, False) for t in mapped_tables(snapshot)}
    tables |= {newest_relation_name(t).lower(): (t, True) for t in newest_tables(snapshot)}
    found = [t for t in tree.find_all(exp.Table) if t.db.lower().startswith("knoria_rows_v")]
    if not found:
        return Expanded(sql)
    taken = {i.name.lower() for i in tree.find_all(exp.Identifier)}
    names = _Fresh(taken)
    read_tables: dict[str, TableKnowledge] = {}
    for relation in found:
        if relation.db.lower() != ours:
            raise ExpandError(
                f"Ontop의 SQL이 지식 v{snapshot.version}이 아닌 {relation.db}의 매핑으로 "
                "번역됐습니다."
            )
        if relation.name.lower() not in tables:
            raise ExpandError(f"Ontop의 SQL이 매핑에 없는 {relation.name}을(를) 읽습니다.")
        table, newest = tables[relation.name.lower()]
        alias = relation.alias_or_name
        scope = relation.parent_select
        read = [
            c.name
            for c in (scope.find_all(exp.Column) if scope is not None else [])
            if c.table.lower() == alias.lower()
        ]
        known = set(view_columns(snapshot, table))
        if unknown := sorted(set(read) - known):
            raise ExpandError(
                f"Ontop의 SQL이 {table.id}에 없는 컬럼을 읽습니다: {', '.join(unknown)}"
            )
        view = rows_view(snapshot, table, read, names, newest=newest)
        named = exp.TableAlias(this=exp.to_identifier(alias))
        relation.replace(exp.Subquery(this=view, alias=named))
        read_tables[table.id] = table
    return Expanded(render(tree), tuple(read_tables.values()))
