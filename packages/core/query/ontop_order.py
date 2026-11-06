"""Default ordering of ordinary Ontop results, before their SQL row limit.

The SPARQL algebra identifies measures and group keys; numeric-looking columns are
not assumed to be measures. Explicit orders remain the translator's. Computed
groups, nested selections, temporal keys and unknown RDF types keep their existing
semantics rather than borrowing the ordinary aggregate default.
"""

from collections.abc import Iterator
from typing import Any

from rdflib import Variable
from rdflib.plugins.sparql.parserutils import CompValue
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import column_property
from core.knowledge.sql import is_time
from core.query.ontop_head import Head, Term
from core.query.ontop_head import parse as parse_head
from core.query.sparql import parse

_AGGREGATES = {
    "Aggregate_Sum",
    "Aggregate_Avg",
    "Aggregate_Count",
    "Aggregate_Min",
    "Aggregate_Max",
}
_SCALARS = {
    "string",
    "anyURI",
    "boolean",
    "decimal",
    "double",
    "float",
    "integer",
    "int",
    "long",
    "short",
    "byte",
    "nonPositiveInteger",
    "negativeInteger",
    "nonNegativeInteger",
    "positiveInteger",
    "unsignedLong",
    "unsignedInt",
    "unsignedShort",
    "unsignedByte",
}


def _nodes(value: Any) -> Iterator[CompValue]:
    if isinstance(value, CompValue):
        yield value
        for key, child in value.items():
            if not key.startswith("_"):
                yield from _nodes(child)
    elif isinstance(value, list | tuple):
        for child in value:
            yield from _nodes(child)


def _types(term: Term) -> set[str] | None:
    """All possible non-NULL datatypes, or None when any branch is unknown."""
    if term.leaf:
        if term.name == "NULL":
            return set()
        return {term.name.removeprefix("xsd:")} if term.name.startswith("xsd:") else None
    args = term.args
    if term.name == "IF_ELSE_NULL" and len(args) == 2:
        return _types(args[1])
    branches: tuple[Term, ...]
    if term.name == "IF_THEN_ELSE" and len(args) == 3:
        branches = args[1:]
    elif term.name.startswith("CASE") and term.name.endswith("_UNORDERED") and len(args) % 2:
        branches = (*args[1:-1:2], args[-1])
    elif term.name.startswith("RDF_TYPE{") and term.name.endswith("}") and len(args) == 1:
        names = [entry.partition("=")[2] for entry in term.name[9:-1].split(",")]
        return (
            {name.removeprefix("xsd:") for name in names}
            if names and all(name.startswith("xsd:") for name in names)
            else None
        )
    else:
        return None
    found: set[str] = set()
    for branch in branches:
        types = _types(branch)
        if types is None:
            return None
        found |= types
    return found


def _orderable(head: Head, variables: list[str]) -> bool:
    for variable in variables:
        term = head.terms.get(variable)
        if term is None or term.name != "RDF" or len(term.args) != 2:
            return False
        types = _types(term.args[1])
        if not types or not types <= _SCALARS:
            return False
    return True


def _ordinary(body: Any, keys: set[Variable], snapshot: KnowledgeSnapshot) -> bool:
    columns = {
        str(column_property(snapshot, table.id, column.name)): column
        for table in snapshot.tables
        for column in table.columns
    }
    for node in _nodes(body):
        if node.name in {"ToMultiSet", "AggregateJoin", "Group", "Slice", "OrderBy", "Union"}:
            return False
        if node.name == "Extend" and node["var"] in keys:
            # Dates, bins and other computed keys have their own display rules.
            return False
        if node.name == "BGP":
            for _, predicate, value in node["triples"]:
                if value not in keys:
                    continue
                column = columns.get(str(predicate))
                if column is not None and (
                    is_time(column)
                    or column.type.lower().startswith(("array", "map", "row", "json"))
                ):
                    return False
    return True


def _keys(sparql: str, snapshot: KnowledgeSnapshot) -> tuple[list[str], str | None]:
    try:
        algebra = parse(sparql).algebra
    except Exception:
        # The path checks syntax separately. Never invent order on an unread form.
        return [], None
    if algebra.name != "SelectQuery":
        return [], None
    node = algebra["p"]
    variables: list[Variable] = []
    aliases: dict[Variable, Variable] = {}
    while isinstance(node, CompValue):
        if node.name == "Project":
            if variables:
                return [], None
            variables = list(node["PV"])
        elif node.name == "Extend":
            if not isinstance(node["expr"], Variable):
                return [], None
            aliases[node["var"]] = node["expr"]
        elif node.name not in {"Slice", "Distinct", "Reduced"}:
            break
        node = node["p"]
    if (
        not variables
        or not all(isinstance(v, Variable) for v in variables)
        or len(set(variables)) != len(variables)
        or not isinstance(node, CompValue)
    ):
        return [], None

    def source(variable: Variable) -> Variable:
        seen = set()
        while variable in aliases and variable not in seen:
            seen.add(variable)
            variable = aliases[variable]
        return variable

    if node.name != "AggregateJoin":
        keys = {source(v) for v in variables}
        return (
            ([str(v) for v in variables], None) if _ordinary(node, keys, snapshot) else ([], None)
        )
    group = node["p"]
    if not isinstance(group, CompValue) or group.name != "Group":
        return [], None
    raw_keys = group["expr"] or []
    if not raw_keys or not all(isinstance(key, Variable) for key in raw_keys):
        return [], None
    keys = set(raw_keys)
    if not _ordinary(group["p"], keys, snapshot):
        return [], None
    aggregates = {aggregate["res"]: aggregate for aggregate in node["A"]}
    dimensions, measures, covered = [], [], set()
    for variable in variables:
        aggregate = aggregates.get(source(variable))
        if aggregate is None:
            return [], None
        if aggregate.name == "Aggregate_Sample" and aggregate["vars"] in keys:
            dimensions.append(str(variable))
            covered.add(aggregate["vars"])
        elif aggregate.name in _AGGREGATES:
            measures.append(str(variable))
        else:
            return [], None
    if covered != keys or not measures:
        return [], None
    return dimensions, measures[0]


def ordinary_keys(
    sparql: str, head: str, snapshot: KnowledgeSnapshot
) -> tuple[tuple[str, bool], ...]:
    """Read once for the executed SQL and its visible-rule counterpart."""
    try:
        dimensions, measure = _keys(sparql, snapshot)
        names = ([measure] if measure is not None else []) + dimensions
        read = parse_head(head)
        if not names or not set(names) <= set(read.variables) or not _orderable(read, names):
            return ()
    except ValueError:
        return ()
    return tuple((name, name == measure) for name in names)


def default_order(query: exp.Select, keys: tuple[tuple[str, bool], ...]) -> exp.Select:
    """Return a copy ordered by first measure descending, then all group keys.

    The head projection is pointwise: its native query's top-level slice can move
    above that projection so the new order precedes it. Nested slices never move.
    The caller's existing SQL cap is applied later, on this same outer SELECT.
    """
    if query.args.get("order") is not None or not keys:
        return query
    source = query.args.get("from_")
    inner = (
        source.this.this if source is not None and isinstance(source.this, exp.Subquery) else None
    )
    if not isinstance(inner, exp.Select):
        return query
    result = query.copy()
    native = result.args["from_"].this.this
    for key in ("limit", "offset"):
        if native.args.get(key) is not None:
            result.set(key, native.args[key].copy())
            native.set(key, None)
    result.set(
        "order",
        exp.Order(
            expressions=[
                exp.Ordered(
                    this=exp.column(name, quoted=True),
                    desc=desc,
                    nulls_first=False,
                )
                for name, desc in keys
            ]
        ),
    )
    return result
