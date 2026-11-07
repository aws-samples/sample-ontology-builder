"""Default ordering of ordinary Ontop results, before their SQL row limit.

The SPARQL algebra identifies measures and group keys; numeric-looking columns are
not assumed to be measures. Explicit orders remain the translator's. A separately
proved native calendar axis uses a latest-window contract. Computed groups, nested
selections and unknown RDF types do not borrow the ordinary aggregate default.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from typing import Any, Literal

from rdflib import Literal as RdfLiteral
from rdflib import Variable
from rdflib.plugins.sparql.parserutils import CompValue
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rdf import column_property
from core.knowledge.sql import is_time
from core.query.ontop_head import Head, Term
from core.query.ontop_head import parse as parse_head
from core.query.result_types import proven_temporal_output
from core.query.result_window import (
    ResultOrder,
    TimeAxisUnproved,
    WindowedSql,
    apply_window,
)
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
_TEMPORAL = {"date", "dateTime", "dateTimeStamp"}


@dataclass(frozen=True)
class ProjectionAnalysis:
    """One SPARQL reading shared by projection roles and the existing sort policy.

    Invalid metadata is not an unsupported query shape: coverage must count that
    failure rather than silently removing the query from its eligible set.
    """

    outputs: tuple[tuple[str, Literal["dimension", "measure", "unknown"]], ...] = ()
    default_order_keys: tuple[tuple[str, bool], ...] = ()
    status: Literal["supported", "unsupported", "invalid"] = "supported"
    unsupported_reason: str = ""
    invalid_reason: str = ""
    # An additional, private contract for a proved calendar axis. Public roles and
    # the historical ordinary ordering API stay independent of this window.
    time_order: ResultOrder | None = None
    # A writer's explicit semantic request, never inferred from a date datatype.
    time_axis: str | None = None
    native_time_keys: tuple[str, ...] = ()


def _unsupported(reason: str) -> ProjectionAnalysis:
    return ProjectionAnalysis(status="unsupported", unsupported_reason=reason)


def _invalid(reason: str) -> ProjectionAnalysis:
    return ProjectionAnalysis(status="invalid", invalid_reason=reason)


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


def _orderable(head: Head, variables: list[str], *, dates: bool = False) -> bool:
    for variable in variables:
        term = head.terms.get(variable)
        if term is None or term.name != "RDF" or len(term.args) != 2:
            return False
        types = _types(term.args[1])
        if not types or not types <= (_SCALARS | _TEMPORAL if dates else _SCALARS):
            return False
    return True


def _body_reason(body: Any, keys: set[Variable], snapshot: KnowledgeSnapshot) -> str:
    ordering_only = ""
    columns = {
        str(column_property(snapshot, table.id, column.name)): column
        for table in snapshot.tables
        for column in table.columns
    }
    for node in _nodes(body):
        if node.name == "Union":
            return "union"
        if node.name in {"ToMultiSet", "AggregateJoin", "Group", "Slice", "OrderBy"}:
            return "nested_select"
        if node.name == "Extend" and node["var"] in keys:
            # Dates, bins and other computed keys have their own display rules.
            return "computed_group"
        if node.name == "BGP":
            for _, predicate, value in node["triples"]:
                if value not in keys:
                    continue
                column = columns.get(str(predicate))
                if column is not None and is_time(column):
                    ordering_only = "temporal_group"
                if column is not None and column.type.lower().startswith(
                    ("array", "map", "row", "json")
                ):
                    ordering_only = "non_scalar_group"
    return ordering_only


def _temporal_key(body: Any, key: Variable, snapshot: KnowledgeSnapshot) -> bool:
    """The declared calendar group's native type, not a choice of calendar axis."""
    columns = {
        str(column_property(snapshot, table.id, column.name)): column
        for table in snapshot.tables
        for column in table.columns
    }
    bindings: list[bool] = []
    for node in _nodes(body):
        if node.name != "BGP":
            continue
        for _, predicate, value in node["triples"]:
            if value != key:
                continue
            column = columns.get(str(predicate))
            if column is not None:
                bindings.append(column.type.lower().startswith(("date", "timestamp")))
    return bool(bindings) and all(bindings)


def _scaled_source(expression: Any) -> Variable | None:
    """A variable multiplied/divided by finite numeric literals, never another value.

    This reads only the expression shape. The caller must prove that the variable
    is a supported aggregate result; a scaled raw value is not a measure.
    """
    if not isinstance(expression, CompValue) or expression.name != "MultiplicativeExpression":
        return None
    base = expression["expr"]
    source = base if isinstance(base, Variable) else _scaled_source(base)
    operators, factors = expression["op"], expression["other"]
    if source is None or not operators or len(operators) != len(factors):
        return None
    for operator, factor in zip(operators, factors, strict=True):
        while isinstance(factor, CompValue) and factor.name in {"UnaryPlus", "UnaryMinus"}:
            factor = factor["expr"]
        if operator not in {"*", "/"} or not isinstance(factor, RdfLiteral):
            return None
        number = factor.toPython()
        if type(number) not in {int, float, Decimal}:
            return None
        if isinstance(number, float) and not isfinite(number):
            return None
        if isinstance(number, Decimal) and not number.is_finite():
            return None
        if operator == "/" and number == 0:
            return None
    return source


def _keys(sparql: str, snapshot: KnowledgeSnapshot, time_axis: str | None) -> ProjectionAnalysis:
    try:
        algebra = parse(sparql).algebra
    except Exception:
        # The path checks syntax separately. Never invent order on an unread form.
        return _invalid("parse_failed")
    if algebra.name != "SelectQuery":
        return _invalid("non_select")
    node = algebra["p"]
    variables: list[Variable] = []
    aliases: dict[Variable, Variable] = {}
    scaled: dict[Variable, Variable] = {}
    explicit_order = False
    explicit_slice = False
    while isinstance(node, CompValue):
        if node.name == "Project":
            if variables:
                return _unsupported("nested_select")
            variables = list(node["PV"])
        elif node.name == "Extend":
            if isinstance(node["expr"], Variable):
                aliases[node["var"]] = node["expr"]
            elif (base := _scaled_source(node["expr"])) is not None:
                scaled[node["var"]] = base
            else:
                return _unsupported("computed_projection")
        elif node.name == "OrderBy":
            # An explicit order does not hide the roles. It still prevents the
            # default order, exactly as before this shared analysis existed.
            explicit_order = True
        elif node.name == "Slice":
            explicit_slice = True
        elif node.name not in {"Slice", "Distinct", "Reduced"}:
            break
        node = node["p"]
    if (
        not variables
        or not all(isinstance(v, Variable) for v in variables)
        or len(set(variables)) != len(variables)
        or not isinstance(node, CompValue)
    ):
        return _invalid("invalid_projection")

    def source(variable: Variable) -> Variable:
        seen = set()
        while variable in aliases and variable not in seen:
            seen.add(variable)
            variable = aliases[variable]
        return variable

    if node.name != "AggregateJoin":
        if time_axis is not None:
            raise TimeAxisUnproved("not_group_output")
        if scaled:
            return _unsupported("computed_projection")
        if node.name == "Filter" and any(n.name == "AggregateJoin" for n in _nodes(node)):
            return _unsupported("having")
        keys = {source(v) for v in variables}
        reason = _body_reason(node, keys, snapshot)
        if reason not in {"", "temporal_group", "non_scalar_group"}:
            return _unsupported(reason)
        # Projection alone does not establish a group key: a row listing can mix
        # identifiers, names and raw amounts. Keep its historical sort separately,
        # but do not certify every listed value as a dimension (including DISTINCT).
        plain_outputs: tuple[tuple[str, Literal["dimension", "measure", "unknown"]], ...] = tuple(
            (str(v), "unknown") for v in variables
        )
        return ProjectionAnalysis(
            outputs=plain_outputs,
            default_order_keys=tuple((str(v), False) for v in variables)
            if not explicit_order and not reason
            else (),
        )
    group = node["p"]
    if not isinstance(group, CompValue) or group.name != "Group":
        return _invalid("invalid_group")
    raw_keys = group["expr"] or []
    if not all(isinstance(key, Variable) for key in raw_keys):
        return _unsupported("computed_group")
    keys = set(raw_keys)
    reason = _body_reason(group["p"], keys, snapshot)
    if reason not in {"", "temporal_group", "non_scalar_group"}:
        return _unsupported(reason)
    aggregates = {aggregate["res"]: aggregate for aggregate in node["A"]}
    if any(
        (aggregate := aggregates.get(source(base))) is None or aggregate.name not in _AGGREGATES
        for base in scaled.values()
    ):
        return _unsupported("computed_projection")
    dimensions, measures, covered = [], [], set()
    dimension_sources: dict[str, Variable] = {}
    outputs: list[tuple[str, Literal["dimension", "measure", "unknown"]]] = []
    for variable in variables:
        origin = source(variable)
        if origin in scaled:
            measures.append(str(variable))
            outputs.append((str(variable), "measure"))
            continue
        aggregate = aggregates.get(origin)
        if aggregate is None:
            return _invalid("unbound_projection")
        if aggregate.name == "Aggregate_Sample" and aggregate["vars"] in keys:
            dimensions.append(str(variable))
            dimension_sources[str(variable)] = aggregate["vars"]
            covered.add(aggregate["vars"])
            outputs.append((str(variable), "dimension"))
        elif aggregate.name in _AGGREGATES:
            measures.append(str(variable))
            outputs.append((str(variable), "measure"))
        else:
            return _unsupported("unsupported_aggregate")
    # Keep the historical default policy: scalar aggregates, an unshown key and
    # an explicit order get no new sort. Newly recognized scaled aggregates never
    # add a default either: those projections previously ran without one.
    default: tuple[tuple[str, bool], ...] = (
        ((measures[0], True), *((name, False) for name in dimensions))
        if keys
        and covered == keys
        and measures
        and not explicit_order
        and not (time_axis is not None and explicit_slice)
        and reason in {"", "temporal_group"}
        and not scaled
        else ()
    )
    time_order = None
    if time_axis is not None:
        if time_axis not in dimension_sources or covered != keys or not measures:
            raise TimeAxisUnproved("not_group_output")
        if not _temporal_key(group["p"], dimension_sources[time_axis], snapshot):
            raise TimeAxisUnproved("not_native_time")
        if reason not in {"", "temporal_group"}:
            raise TimeAxisUnproved("unproved_group")
        if not explicit_order and not explicit_slice:
            time_order = ResultOrder(tuple(dimensions), measures[0], time_axis)
    return ProjectionAnalysis(
        outputs=tuple(outputs),
        default_order_keys=default,
        time_order=time_order,
        time_axis=time_axis,
    )


def analyze_projection(
    sparql: str,
    head: str,
    snapshot: KnowledgeSnapshot,
    *,
    time_axis: str | None = None,
) -> ProjectionAnalysis:
    """Bind all output roles to the head, independently of default sort eligibility."""
    analysis = _keys(sparql, snapshot, time_axis)
    if time_axis is not None and analysis.status != "supported":
        raise TimeAxisUnproved("unproved_projection")
    if not head:
        if time_axis is not None:
            raise TimeAxisUnproved("missing_head")
        return _invalid("missing_head")
    try:
        read = parse_head(head)
    except ValueError:
        if time_axis is not None:
            raise TimeAxisUnproved("invalid_head") from None
        return _invalid("invalid_head")
    keys = analysis.default_order_keys
    names = [name for name, _ in keys]
    # The sort uses exactly its former subset/type tests. A role contract may be
    # stricter without changing any previously generated ORDER BY or LIMIT.
    if (
        not names
        or not set(names) <= set(read.variables)
        or not _orderable(read, names, dates=True)
    ):
        keys = ()
    native_time_keys = tuple(
        name
        for name, _ in keys
        if (term := read.terms.get(name)) is not None
        and term.name == "RDF"
        and len(term.args) == 2
        and bool((_types(term.args[1]) or set()) & _TEMPORAL)
    )
    if analysis.status != "supported":
        return analysis
    if tuple(name for name, _ in analysis.outputs) != read.variables or len(
        set(read.variables)
    ) != len(read.variables):
        if time_axis is not None:
            raise TimeAxisUnproved("projection_mismatch")
        return ProjectionAnalysis(
            status="invalid",
            invalid_reason="projection_mismatch",
            default_order_keys=keys,
            native_time_keys=native_time_keys,
        )
    time_order = analysis.time_order
    if time_axis is not None:
        temporal = read.terms.get(time_axis)
        types = (
            _types(temporal.args[1])
            if temporal is not None and temporal.name == "RDF" and len(temporal.args) == 2
            else None
        )
        ordinary = [
            name for name, role in analysis.outputs if role == "dimension" and name != time_axis
        ]
        if not types or not types <= _TEMPORAL or not _orderable(read, ordinary, dates=True):
            raise TimeAxisUnproved("unproved_head_type")
    return ProjectionAnalysis(
        outputs=analysis.outputs,
        default_order_keys=keys,
        time_order=time_order,
        time_axis=time_axis,
        native_time_keys=native_time_keys,
    )


def checked_ordinary_keys(
    query: exp.Select, analysis: ProjectionAnalysis, snapshot: KnowledgeSnapshot
) -> tuple[tuple[str, bool], ...]:
    """Date categories retain ordinary ranking only on proved native temporal values."""
    if analysis.time_axis is not None and any(
        node.args.get("limit") is not None or node.args.get("offset") is not None
        for node in query.find_all(exp.Query)
    ):
        # Rejecting a default calendar window must not fall back to a different
        # ordinary rank that would select another population through this slice.
        return ()
    if any(not proven_temporal_output(query, name, snapshot) for name in analysis.native_time_keys):
        return ()
    return analysis.default_order_keys


def calendar_window(
    query: exp.Select, analysis: ProjectionAnalysis, snapshot: KnowledgeSnapshot
) -> WindowedSql | None:
    """A calendar aggregate's latest rows, with authored selections left intact."""
    if analysis.time_axis is not None and not proven_temporal_output(
        query, analysis.time_axis, snapshot
    ):
        raise TimeAxisUnproved("unproved_native_time")
    order = analysis.time_order
    if order is None:
        return None
    # A native ORDER was already lifted by the head projection. Inner slices can
    # be an authored population, so none is moved, stripped, or called our cap.
    if query.args.get("order") is not None or any(
        node.args.get("limit") is not None or node.args.get("offset") is not None
        for node in query.find_all(exp.Query)
    ):
        return None
    return apply_window(query, order)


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
