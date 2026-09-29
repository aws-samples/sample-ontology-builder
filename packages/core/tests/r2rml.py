"""The RDF graph an R2RML mapping defines over rows in DuckDB, built by the W3C rules and
nothing of Ontop's: what a SPARQL query over the mapping must answer, to compare Ontop's
SQL and the compiler's with.

A logical table naming a relation of the mapping reads the relation's rows view
(knowledge/ontop_rows.py), as the SQL Ontop writes does once expanded; an R2RML view over
one is expanded the same way. A subject or object whose template takes a NULL is no term
(R2RML 7.3), and a graph is a set: the same triple given twice is one.
"""

import re
from urllib.parse import quote

import duckdb
import sqlglot
from rdflib import RDF, Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.ontop_rows import (
    NEWEST,
    expand,
    relation_name,
    relation_schema,
    rows_view,
    via_joins,
    via_relation_name,
    via_view,
)
from knoria_core.sqltree import render

RR = Namespace("http://www.w3.org/ns/r2rml#")


def _duck(sql: str) -> str:
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return duck


def _rows(db: duckdb.DuckDBPyConnection, snapshot: KnowledgeSnapshot, g: Graph, tm) -> list:
    logical = g.value(tm, RR.logicalTable)
    name, query = g.value(logical, RR.tableName), g.value(logical, RR.sqlQuery)
    if name is not None:
        schema, relation = (part.strip('"') for part in str(name).split('"."'))
        assert schema == relation_schema(snapshot), name
        via = next((j for j in via_joins(snapshot) if via_relation_name(j) == relation), None)
        if via is not None:
            sql = render(via_view(snapshot, via))
        else:
            newest = relation.endswith(NEWEST)
            own = relation.removesuffix(NEWEST) if newest else relation
            table = next(t for t in snapshot.tables if relation_name(t) == own)
            sql = render(rows_view(snapshot, table, newest=newest))
    else:
        sql = expand(str(query), snapshot).sql
    found = db.execute(_duck(sql))
    columns = [d[0] for d in found.description]
    return [dict(zip(columns, row, strict=True)) for row in found.fetchall()]


def _term(template: str, row: dict) -> URIRef | None:
    out = ""
    for part in re.split(r"(\{[^}]+\})", template):
        if part.startswith("{"):
            value = row.get(part[1:-1])
            if value is None:
                return None
            out += quote(str(value), safe="")
        else:
            out += part
    return URIRef(out)


def _literal(value) -> Literal:
    if isinstance(value, bool):
        return Literal(value)
    if isinstance(value, int):
        return Literal(value, datatype=XSD.integer)
    if isinstance(value, float):
        return Literal(value, datatype=XSD.double)
    return Literal(str(value))


def materialize(
    db: duckdb.DuckDBPyConnection, snapshot: KnowledgeSnapshot, mapping: Graph
) -> Graph:
    out = Graph()
    maps = list(mapping.subjects(RDF.type, RR.TriplesMap))
    rows = {tm: _rows(db, snapshot, mapping, tm) for tm in maps}
    subject = {tm: str(mapping.value(mapping.value(tm, RR.subjectMap), RR.template)) for tm in maps}
    for tm in maps:
        kind = mapping.value(mapping.value(tm, RR.subjectMap), RR["class"])
        for row in rows[tm]:
            s = _term(subject[tm], row)
            if s is None:
                continue
            if kind is not None:
                out.add((s, RDF.type, kind))
            for pom in mapping.objects(tm, RR.predicateObjectMap):
                p, om = mapping.value(pom, RR.predicate), mapping.value(pom, RR.objectMap)
                column = mapping.value(om, RR.column)
                template = mapping.value(om, RR.template)
                parent = mapping.value(om, RR.parentTriplesMap)
                if column is not None:
                    value = row.get(str(column).strip('"'))
                    if value is not None:
                        out.add((s, p, _literal(value)))
                elif template is not None:
                    if (o := _term(str(template), row)) is not None:
                        out.add((s, p, o))
                elif parent is not None:
                    on = [
                        (
                            str(mapping.value(c, RR.child)).strip('"'),
                            str(mapping.value(c, RR.parent)).strip('"'),
                        )
                        for c in mapping.objects(om, RR.joinCondition)
                    ]
                    for other in rows[parent]:
                        met = all(row[c] is not None and row[c] == other[pc] for c, pc in on)
                        if met and (o := _term(subject[parent], other)) is not None:
                            out.add((s, p, o))
    return out
