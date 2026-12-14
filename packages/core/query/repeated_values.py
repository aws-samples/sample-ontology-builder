"""A figure of one table's values that the SPARQL computes over rows repeating them.

A join property reads a child row's parent: each parent row is met once per child row the
pattern holds beside it. An average, a sum or a count of the parent's own values over that
pattern weighs each parent by its children, and, with the children required, leaves out a
parent with none ("the average of each site's reading" read over its devices' rows: a site
of three devices counted three times, one of none not at all). Which tables a figure reads
and which rows repeat them is the pattern's structure and the measured joins' cardinality,
not the question's words: the writer is told once, and the question may still mean it.
"""

from collections.abc import Iterable, Iterator

from rdflib import RDF, URIRef, Variable
from rdflib.plugins.sparql.parserutils import CompValue

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import mapped_joins, mapped_tables
from core.knowledge.rdf import column_property, join_property, table_class
from core.query.sparql import Unreadable, _nodes, _triple_patterns, _variables, parse

# The aggregates a row met twice changes; a distinct one, a lowest or a highest it does not.
_REPEATED = ("Aggregate_Sum", "Aggregate_Avg", "Aggregate_Count")

Triple = tuple[object, object, object]


def repeated_values(snapshot: KnowledgeSnapshot, sparql: str) -> list[str]:
    """For each aggregate of a group (the query's and each subquery's) that reads the
    values of some rows alone, the other tables whose rows repeat them: rows the joins tie
    to them that they do not meet once each (a child of theirs, or a child of a parent of
    theirs), which no group key holds still. Said for the writer, in the order found.
    Unreadable when the algebra cannot be read."""
    try:
        algebra = parse(sparql).algebra
    except Exception as error:  # the parser raises several kinds
        raise Unreadable(str(error)[:200]) from error
    tables = {t.id: t for t in mapped_tables(snapshot)}
    classes = {table_class(snapshot, t.id): t for t in tables.values()}
    columns = {
        column_property(snapshot, t.id, c.name): t for t in tables.values() for c in t.columns
    }
    joins = {
        join_property(snapshot, j.id): j
        for j in mapped_joins(snapshot)
        if j.child_table in tables and j.parent_table in tables
    }
    said: list[str] = []
    for node in _nodes(algebra):
        if node.name != "AggregateJoin":
            continue
        group = node["p"]
        pattern = _Pattern(list(_triples(group["p"], False)), classes, columns, joins, tables)
        keys = {pattern.row_of(v) for k in group.get("expr") or [] for v in _variables(k)}
        for aggregate in node.get("A") or []:
            if (
                aggregate.name not in _REPEATED
                or str(aggregate.get("distinct")).upper() == "DISTINCT"
            ):
                continue
            if aggregate["vars"] == "*":
                continue
            read = [pattern.row_of(v) for v in _read(aggregate["vars"], group["p"])]
            rows = {r for r in read if r is not None}
            if not rows or None in read:
                continue  # a value the pattern ties to no row of a table: not judged here
            held = pattern.held(rows | {k for k in keys if k is not None})
            repeating = pattern.reached(held) - held
            if repeating and (line := pattern.said(rows, repeating)) not in said:
                said.append(line)
    return said


class _Pattern:
    """A group's triple patterns read as rows of tables: a row variable is the subject of
    its class or of a column's property, either end of a join's; a value variable is the
    object of a column's property, its row the subject."""

    def __init__(
        self,
        triples: list[tuple[Triple, bool]],
        classes: dict[URIRef, TableKnowledge],
        columns: dict[URIRef, TableKnowledge],
        joins: dict[URIRef, JoinKnowledge],
        tables: dict[str, TableKnowledge],
    ):
        self.rows: dict[Variable, TableKnowledge] = {}
        self.values: dict[Variable, Variable] = {}
        # (child row, parent row, join), and whether the pattern requires it.
        self.edges: list[tuple[Variable, Variable, JoinKnowledge, bool]] = []
        self.required: set[Variable] = set()
        for (s, p, o), optional in triples:
            if not isinstance(s, Variable) or not isinstance(p, URIRef):
                continue
            if p == RDF.type and isinstance(o, URIRef) and o in classes:
                self.rows.setdefault(s, classes[o])
            elif p in columns:
                self.rows.setdefault(s, columns[p])
                if isinstance(o, Variable):
                    self.values.setdefault(o, s)
            elif p in joins and isinstance(o, Variable):
                join = joins[p]
                self.rows.setdefault(s, tables[join.child_table])
                self.rows.setdefault(o, tables[join.parent_table])
                self.edges.append((s, o, join, not optional))
            else:
                continue
            if not optional:
                self.required.add(s)
                if p in joins and isinstance(o, Variable):
                    self.required.add(o)

    def row_of(self, variable: Variable) -> Variable | None:
        if variable in self.rows:
            return variable
        return self.values.get(variable)

    def held(self, rows: set[Variable]) -> set[Variable]:
        """The rows one of `rows` meets once at most: its parents (a child has one), and
        through a one-to-one join its child too, again from those."""
        held = set(rows)
        grown = True
        while grown:
            grown = False
            for child, parent, join, _ in self.edges:
                if child in held and parent not in held:
                    held.add(parent)
                    grown = True
                elif parent in held and child not in held and join.cardinality == "1:1":
                    held.add(child)
                    grown = True
        return held

    def reached(self, rows: set[Variable]) -> set[Variable]:
        """Every row the joins tie to `rows`, either way."""
        reached = set(rows)
        grown = True
        while grown:
            grown = False
            for child, parent, _, _ in self.edges:
                if (child in reached) != (parent in reached):
                    reached |= {child, parent}
                    grown = True
        return reached

    def said(self, rows: set[Variable], repeating: set[Variable]) -> str:
        own = _names(self.rows[r] for r in sorted(rows))
        others = _names(self.rows[r] for r in sorted(repeating))
        lost = (
            f" {others} 행이 없는 {own} 행은 빠집니다."
            if any(r in self.required for r in repeating)
            else ""
        )
        return (
            f"{own}의 값만 집계하는데, 패턴이 {own}의 행 하나를 {others}의 행마다 되풀이합니다: "
            f"{own}의 행이 {others} 행 수만큼 세어집니다.{lost} 질문이 {own}마다 묻는 값이면 "
            f"{own}의 값은 {own}의 행에서 한 번씩 집계하고, {others}의 값은 {own}마다 묶은 "
            "하위 SELECT로 계산해 OPTIONAL로 이으세요(없으면 0)."
        )


def _names(tables: Iterable[TableKnowledge]) -> str:
    return ", ".join(sorted({t.label or t.name for t in tables}))


def _triples(node: object, optional: bool) -> Iterator[tuple[Triple, bool]]:
    """The group's triple patterns, each with whether it sits on an OPTIONAL's side: not
    a subquery's (its rows are its own group's), a MINUS's other side or a FILTER's own
    pattern (NOT EXISTS), which keep or drop rows and repeat none."""
    if isinstance(node, list | tuple):
        for value in node:
            yield from _triples(value, optional)
        return
    if not isinstance(node, CompValue):
        return
    name = node.name
    if name in ("BGP", "TriplesBlock"):
        for triple in _triple_patterns(node):
            yield triple, optional
    elif name == "LeftJoin":
        yield from _triples(node["p1"], optional)
        yield from _triples(node["p2"], True)
    elif name == "Minus":
        yield from _triples(node["p1"], optional)
    elif name == "Filter":
        yield from _triples(node["p"], optional)
    elif name == "ToMultiSet":
        return
    else:
        for key, value in node.items():
            if not key.startswith("_"):
                yield from _triples(value, optional)


def _read(expression: object, pattern: object) -> set[Variable]:
    """The variables an aggregate's expression reads, through the BINDs of its group (not
    a subquery's): the variables they are bound from in their place."""
    derived: dict[Variable, set[Variable]] = {}
    for node in _group_nodes(pattern):
        if node.name == "Extend":
            derived.setdefault(node["var"], set()).update(_variables(node["expr"]))
    found: set[Variable] = set()
    seen: set[Variable] = set()
    todo = list(_variables(expression))
    while todo:
        variable = todo.pop()
        if variable in seen:
            continue
        seen.add(variable)
        if variable in derived:
            todo.extend(derived[variable])
        else:
            found.add(variable)
    return found


def _group_nodes(node: object) -> Iterator[CompValue]:
    """Every algebra node of the group's own pattern, not inside a subquery."""
    if isinstance(node, list | tuple):
        for value in node:
            yield from _group_nodes(value)
    elif isinstance(node, CompValue) and node.name != "ToMultiSet":
        yield node
        for key, value in node.items():
            if not key.startswith("_"):
                yield from _group_nodes(value)
