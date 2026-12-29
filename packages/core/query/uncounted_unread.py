"""Whether the query a later path wrote says nothing of the rows a document leaves out of every
figure (core.query.uncounted_rows). Its writer is told so once, with what else it is sent back for.

A spec is held to such a rule by code. SQL and SPARQL are their writers' own: each is given the
rule's words among all it reads, and code changes nothing of what it wrote. What it reads is seen,
though, and it says nothing of a rule (`_unread`) where it makes a figure of a table whose rows the
calculations count without those (Uncounted.tables), and reads no column that tells them, nor one
that none but they have a value in. So of each SELECT by itself, for a figure may be made of what
one inside it found.

What it reads such a column for is its own to know, so one that reads it is told nothing. Neither
is one that names a row by its key (what that row holds is asked), nor one that counts the rows of
another table that hang on those: the calculations never counted them without.

Told of it, its writer leaves them out or writes the same again: whether the question is of those
rows themselves is for it to say, and it is not told twice.
"""

import json
from collections.abc import Collection, Iterable
from typing import NamedTuple

import sqlglot
from rdflib import RDF
from sqlglot import exp

from core.knowledge.identifiers import physical_ids
from core.knowledge.json_columns import field_of
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import column_property, join_property, table_class
from core.prompts import text
from core.query.repeated_rows import _belong_to
from core.query.uncounted_rows import Column, LeftOut, carried, keys_of, told_here
from core.query.untold_values import Kept, columns_read, sparql_conditions, sql_conditions

# What holds a column to a value in what was read of a query's conditions (untold_values.Kept.op).
_NAMES = frozenset({"=", "IN"})


class _Read(NamedTuple):
    """What a query reads: the tables of each SELECT of it, every column, and its conditions."""

    tables: Iterable[Collection[str]]
    columns: set[Column]
    conditions: list[Kept]


def in_sql(snapshot: KnowledgeSnapshot, sql: str) -> list[LeftOut]:
    """The rules an SQL says nothing of (module doc); none where it does not parse, or makes no
    figure."""
    rules = _rules(snapshot)
    if not rules:
        return []
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.SqlglotError:
        return []
    if tree.find(exp.AggFunc) is None:
        return []
    known, resolved = physical_ids(snapshot), columns_read(snapshot, tree)
    tables: dict[int, set[str]] = {}
    for x in tree.find_all(exp.Table):
        if (table := known.get(f"{x.db}.{x.name}".lower())) is not None:
            tables.setdefault(id(x.find_ancestor(exp.Select)), set()).add(table)
    columns = {(t.id, c.name) for x in tree.find_all(exp.Column) for t, c in resolved(x)}
    read = _Read(tables.values(), columns, sql_conditions(snapshot, sql))
    return [x for x in rules if _unread(snapshot, x, read)]


def in_sparql(snapshot: KnowledgeSnapshot, sparql: str) -> list[LeftOut]:
    """The same of a SPARQL query, read as one SELECT."""
    from core.query.sparql import _nodes, _triple_patterns, parse

    rules = _rules(snapshot)
    if not rules:
        return []
    try:
        nodes = list(_nodes(parse(sparql).algebra))
    except Exception:  # the parser raises several kinds; the parse check says it
        return []
    if not any(n.name.startswith("Aggregate_") for n in nodes):
        return []
    held = {
        str(column_property(snapshot, t.id, c.name)): (t.id, c.name)
        for t in snapshot.tables
        for c in t.columns
    }
    of_class = {str(table_class(snapshot, t.id)): t.id for t in snapshot.tables}
    joined = {str(join_property(snapshot, j.id)): j for j in snapshot.joins}
    tables, columns = set[str](), set[Column]()
    for node in nodes:
        for _, p, o in _triple_patterns(node) if node.name in ("BGP", "TriplesBlock") else ():
            if (column := held.get(str(p))) is not None:
                columns.add(column)
                tables.add(column[0])
            elif (join := joined.get(str(p))) is not None:
                tables |= {join.child_table, join.parent_table}
            elif p == RDF.type and str(o) in of_class:
                tables.add(of_class[str(o)])
    read = _Read([tables], columns, sparql_conditions(snapshot, sparql))
    return [x for x in rules if _unread(snapshot, x, read)]


def _rules(snapshot: KnowledgeSnapshot) -> list[LeftOut]:
    """Those a query may be told of: each told by columns its writer is given."""
    return [x for x in carried(snapshot) if told_here(snapshot, x)]


def _unread(snapshot: KnowledgeSnapshot, rule: LeftOut, read: _Read) -> bool:
    """Whether what is read is counted with a rule's rows in it, and says nothing of them."""
    if (rule.own | rule.only | _holding(snapshot, rule)) & read.columns:
        return False
    keys = _naming(snapshot, rule)
    if any(keys & {(t.id, c.name) for t, c in k.columns} for k in read.conditions if _names(k)):
        return False
    counted = {t.table for t in rule.rule.tables}
    return any(
        counted & {*tables}
        and not any(rule.table in _belong_to(snapshot, t) for t in {*tables} - counted)
        for tables in read.tables
    )


def _names(k: Kept) -> bool:
    """Whether a condition holds its column to values it writes (not to what a query found)."""
    return k.direct and k.op in _NAMES and bool(k.texts or k.numbers)


def _naming(snapshot: KnowledgeSnapshot, rule: LeftOut) -> set[Column]:
    """The columns that name one row of a rule's table: its keys, and those of the rows of other
    tables that name theirs."""
    own = keys_of(snapshot, rule.table)
    of_others = {
        (j.child_table, child)
        for j in snapshot.joins
        if j.parent_table == rule.table and len(j.pairs) == 1
        for child, parent in j.pairs
        if parent in own
    }
    return {(rule.table, name) for name in own} | of_others


def _holding(snapshot: KnowledgeSnapshot, rule: LeftOut) -> set[Column]:
    """The columns that hold the objects whose fields tell a rule's rows: SQL reads a field from
    the one that holds it."""
    table = snapshot.table(rule.table)
    fields = (field_of(table, name) for _, name in rule.own | rule.only)
    return {(rule.table, held[0].name) for held in fields if held is not None}


def told(rules: Iterable[LeftOut]) -> str:
    """What the writer of a query is told of the rules it says nothing of."""
    said = [
        {
            "document": x.document,
            "says": x.rule.quote,
            "rows": json.loads(x.rule.out.model_dump_json(exclude_defaults=True)),
            "counted_without_them": [t.table for t in x.rule.tables],
        }
        for x in rules
    ]
    return text("query/direct/uncounted-rows") + "\n" + json.dumps(said, ensure_ascii=False)
