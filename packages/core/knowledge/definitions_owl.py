"""The concepts people defined, published as ontology (docs/CONCEPT-DEFINITIONS-ONTOLOGY.md §8): an
OWL 2 DL graph of their class expressions and the named things they speak of, and a SHACL graph
of what OWL's open world cannot say (rows that must, or must not, exist).

Apart from `rdf.ontology_graph` on purpose: Ontop reads that one, an OWL 2 QL ontology, and an
intersection or a datatype restriction is no QL axiom; these graphs are read by people and
other tools (a reasoner, a validator), served on request for what the asker may read.

The same IRIs as the ontology's: a defined concept is its `term/…` node (there a SKOS concept,
here an `owl:Class` too: OWL 2 punning), a table its class, a column its property, a relation
its relation type's property, a named thing `individual/…`.

- `C ≡ table ∩ parts` (`owl:equivalentClass` to an `owl:intersectionOf`): its table's class;
  each condition a restriction on the column's property (`=`: `owl:hasValue`; `in`:
  `owl:someValuesFrom` a data range of the values; a bound: a datatype restriction with an
  `xsd` facet); each concept it is made of, its class; each relation a restriction on the
  relation's property to the named thing (`owl:hasValue`) or the concept's class
  (`owl:someValuesFrom`), the value its use holds annotated on it (`kn:threshold`, `kn:unit`).
- What it is a kind of by a person's word (`broader`): `rdfs:subClassOf`.
- A condition OWL does not say (`like`, a comparison of columns), words no column says, and rows
  required or barred: annotated (`kn:condition`, `kn:unsaid`), rows as SHACL below.
- A named thing: `owl:NamedIndividual`, of the class it is one of, with its words.
- SHACL: a node shape per defined concept with rows required or barred, targeting its class, a
  SPARQL constraint over the join from the other table's rows to its own (`$this`), within the
  days said of their time column (from the day the shape is validated, `NOW()`).
"""

from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    KnowledgeSnapshot,
    TermKnowledge,
)
from core.knowledge.rdf import (
    KN,
    _local,
    _ns,
    column_property,
    concept_class,
    join_property,
    relation_type_property,
    table_class,
)

SH = Namespace("http://www.w3.org/ns/shacl#")
_FACETS = {
    ">": XSD.minExclusive,
    ">=": XSD.minInclusive,
    "<": XSD.maxExclusive,
    "<=": XSD.maxInclusive,
}


def term_class(snapshot: KnowledgeSnapshot, term: str) -> URIRef:
    return _ns(snapshot)[f"term/{_local(term, snapshot)}"]


def individual_iri(snapshot: KnowledgeSnapshot, name: str) -> URIRef:
    return _ns(snapshot)[f"individual/{_local(name, snapshot)}"]


def _datatype(snapshot: KnowledgeSnapshot, condition: DefinitionCondition) -> URIRef:
    table = next((t for t in snapshot.tables if t.id == condition.table), None)
    column = next((c for c in table.columns if c.name == condition.column), None) if table else None
    kind = (column.type if column else "").lower()
    if kind.startswith(("int", "bigint", "smallint", "tinyint")):
        return XSD.integer
    if kind.startswith(("double", "float", "real", "decimal")):
        return XSD.decimal
    if kind.startswith("date"):
        return XSD.date
    if kind.startswith("timestamp"):
        return XSD.dateTime
    if kind.startswith("bool"):
        return XSD.boolean
    return XSD.string


def _literal(value: str, datatype: URIRef) -> Literal:
    return Literal(value) if datatype == XSD.string else Literal(value, datatype=datatype)


def _list(g: Graph, items: list) -> BNode:
    head = BNode()
    Collection(g, head, items)
    return head


def _restriction(g: Graph, prop: URIRef, how: URIRef, what) -> BNode:
    node = BNode()
    g.add((node, RDF.type, OWL.Restriction))
    g.add((node, OWL.onProperty, prop))
    g.add((node, how, what))
    return node


def _condition(
    g: Graph, snapshot: KnowledgeSnapshot, condition: DefinitionCondition
) -> BNode | None:
    from core.knowledge.model import condition_problem, normalized

    if condition_problem(condition):
        return None  # read by no query: said as words (kn:condition), never a wrong axiom
    condition = normalized(condition)
    prop = column_property(snapshot, condition.table, condition.column)
    # Every entity it uses declared in this graph (review E13): standalone OWL 2 DL.
    g.add((prop, RDF.type, OWL.DatatypeProperty))
    datatype = _datatype(snapshot, condition)
    op = condition.op.lower()
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    if op == "=":
        return _restriction(g, prop, OWL.hasValue, _literal(values[0], datatype))
    if op == "in":
        rng = BNode()
        g.add((rng, RDF.type, RDFS.Datatype))
        g.add((rng, OWL.oneOf, _list(g, [_literal(v, datatype) for v in values])))
        return _restriction(g, prop, OWL.someValuesFrom, rng)
    facets: list[tuple[URIRef, str]] = []
    if op in _FACETS:
        facets = [(_FACETS[op], values[0])]
    elif op == "between" and len(values) == 2:
        facets = [(XSD.minInclusive, values[0]), (XSD.maxInclusive, values[1])]
    if not facets:
        return None
    rng = BNode()
    g.add((rng, RDF.type, RDFS.Datatype))
    g.add((rng, OWL.onDatatype, datatype))
    restrictions = []
    for facet, value in facets:
        f = BNode()
        g.add((f, facet, _literal(value, datatype)))
        restrictions.append(f)
    g.add((rng, OWL.withRestrictions, _list(g, restrictions)))
    return _restriction(g, prop, OWL.someValuesFrom, rng)


def _said(condition: DefinitionCondition) -> str:
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    return f"{condition.table}.{condition.column} {condition.op} {', '.join(values)}"


def _rows(related: DefinitionRelated) -> str:
    where = "; ".join(_said(c) for c in related.conditions)
    within = f" within {related.within_days} days" if related.within_days else ""
    return f"{'no ' if related.absent else ''}rows of {related.table}{within}" + (
        f" ({where})" if where else ""
    )


def definitions_graph(snapshot: KnowledgeSnapshot) -> Graph:
    """The OWL 2 DL graph of the defined concepts and the named things (module doc)."""
    g = Graph()
    for prefix, ns in (("owl", OWL), ("skos", SKOS), ("kn", KN), ("p", _ns(snapshot))):
        g.bind(prefix, ns)
    base = snapshot.base_language
    units = {r.name: r.parameter for r in snapshot.relation_types if r.parameter}
    for individual in snapshot.individuals:
        node = individual_iri(snapshot, individual.name)
        g.add((node, RDF.type, OWL.NamedIndividual))
        g.add((node, SKOS.prefLabel, Literal(individual.name, lang=base)))
        g.add((node, RDFS.label, Literal(individual.name, lang=base)))
        for synonym in individual.synonyms:
            g.add((node, SKOS.altLabel, Literal(synonym, lang=base)))
        if individual.description:
            g.add((node, SKOS.definition, Literal(individual.description, lang=base)))
        if individual.kind_of:
            kind = (
                concept_class(snapshot, individual.kind_of)
                if any(c.name == individual.kind_of for c in snapshot.concepts)
                else term_class(snapshot, individual.kind_of)
            )
            g.add((node, RDF.type, kind))
    for relation in snapshot.relation_types:
        if relation.parameter is None:
            continue
        prop = relation_type_property(snapshot.project_id, relation.name)
        g.add((prop, RDF.type, OWL.ObjectProperty))
        g.add((prop, RDFS.label, Literal(relation.label, lang=base)))
        g.add((prop, KN.parameterUnit, Literal(relation.parameter.unit)))
        if relation.parameter.default is not None:
            g.add((prop, KN.parameterDefault, Literal(relation.parameter.default)))
    for term in snapshot.terms:
        if term.structure is not None:
            _defined(g, snapshot, term, units)
    return g


def _defined(g: Graph, snapshot: KnowledgeSnapshot, term: TermKnowledge, units: dict) -> None:
    structure = term.structure
    assert structure is not None
    base = snapshot.base_language
    node = term_class(snapshot, term.term)
    g.add((node, RDF.type, OWL.Class))
    g.add((node, RDFS.label, Literal(term.term, lang=base)))
    g.add((node, SKOS.definition, Literal(term.meaning, lang=base)))
    parts: list = []
    # Every part said as a class expression: the class is its parts' intersection. One part
    # said only as an annotation (words no column says, rows, a condition OWL does not say)
    # leaves the expression a necessary condition of it, never its definition.
    whole = not structure.unmapped and not structure.related_rows
    if structure.table:
        parts.append(table_class(snapshot, structure.table))
        g.add((table_class(snapshot, structure.table), RDF.type, OWL.Class))
    for condition in structure.conditions:
        restriction = _condition(g, snapshot, condition)
        if restriction is None:
            g.add((node, KN.condition, Literal(_said(condition))))
            whole = False
        else:
            parts.append(restriction)
    for used in structure.uses:
        parts.append(term_class(snapshot, used))
        g.add((term_class(snapshot, used), RDF.type, OWL.Class))
    for related in structure.relations:
        prop = relation_type_property(snapshot.project_id, related.relation)
        g.add((prop, RDF.type, OWL.ObjectProperty))
        restriction = (
            _restriction(g, prop, OWL.hasValue, individual_iri(snapshot, related.target))
            if related.target_kind == "individual"
            else _restriction(
                g,
                prop,
                OWL.someValuesFrom,
                concept_class(snapshot, related.target)
                if related.target_kind == "concept"
                else term_class(snapshot, related.target),
            )
        )
        if related.value is not None:
            # A value OWL says only as an annotation: two definitions differing in it alone
            # would be one class; the restriction is then a necessary condition of it.
            whole = False
            g.add((restriction, KN.threshold, Literal(related.value)))
            if related.op is not None:
                g.add((restriction, KN.comparison, Literal(related.op)))
            parameter = units.get(related.relation)
            if parameter is not None:
                g.add((restriction, KN.unit, Literal(parameter.unit)))
        parts.append(restriction)
    for words in structure.unmapped:
        g.add((node, KN.unsaid, Literal(words, lang=base)))
    for related in structure.related_rows:
        g.add((node, KN.rows, Literal(_rows(related))))
    for broader in structure.broader:
        g.add((node, RDFS.subClassOf, term_class(snapshot, broader)))
        g.add((term_class(snapshot, broader), RDF.type, OWL.Class))
    # Each class a relation is to, declared (an individual is, where it is a NamedIndividual).
    for related in structure.relations:
        if related.target_kind == "concept":
            g.add((concept_class(snapshot, related.target), RDF.type, OWL.Class))
        elif related.target_kind == "term":
            g.add((term_class(snapshot, related.target), RDF.type, OWL.Class))
    said = OWL.equivalentClass if whole else RDFS.subClassOf
    if len(parts) == 1:
        g.add((node, said, parts[0]))
    elif parts:
        expression = BNode()
        g.add((expression, RDF.type, OWL.Class))
        g.add((expression, OWL.intersectionOf, _list(g, parts)))
        g.add((node, said, expression))


def _sparql(
    snapshot: KnowledgeSnapshot, condition: DefinitionCondition, var: str
) -> list[str] | None:
    """The lines finding a row (`?r`) meeting `condition` as the plan reads it (a row of no
    value meets "≠" and "not in", plan/lower_values), its values literals of the column's own
    type, written by rdflib (quotes and backslashes kept); None when no line here says it."""
    prop = f"<{column_property(snapshot, condition.table, condition.column)}>"
    datatype = _datatype(snapshot, condition)
    op = condition.op.lower()
    values = condition.value if isinstance(condition.value, list) else [condition.value]
    # Equality on the value as written (the mapping's text of it), as the plan's "=" reads it.
    text = ", ".join(Literal(str(v)).n3() for v in values)
    if op in ("=", "in"):
        return [f"?r {prop} {var} .", f"FILTER (STR({var}) IN ({text}))"]
    if op in ("!=", "not in"):
        return [
            f"OPTIONAL {{ ?r {prop} {var} }}",
            f"FILTER (!BOUND({var}) || STR({var}) NOT IN ({text}))",
        ]
    # An order compares values of the column's type: text by text ("001" < "100"), a number
    # by number.
    held = f"STR({var})" if datatype == XSD.string else var

    def typed(value: str) -> str:
        return _literal(str(value), datatype).n3()

    if op in (">", ">=", "<", "<=") and values:
        return [f"?r {prop} {var} .", f"FILTER ({held} {op} {typed(values[0])})"]
    if op == "between" and len(values) == 2:
        low, high = (typed(v) for v in values)
        return [f"?r {prop} {var} .", f"FILTER ({held} >= {low} && {held} <= {high})"]
    if op == "is null":
        return [f"FILTER NOT EXISTS {{ ?r {prop} ?any{var[1:]} }}"]
    if op == "is not null":
        return [f"?r {prop} {var} ."]
    return None


def _day_of(snapshot: KnowledgeSnapshot, related: DefinitionRelated) -> tuple[URIRef, str] | None:
    """The time column of the rows a definition counts within days, as the query reads it (its
    own, else the table's clock column), and its value as the day it falls on (the start of
    that day, UTC: a date, a time and a text date compare alike with NOW()); None when no
    column, or a form no day is read of."""
    from core.knowledge.days import clock_column
    from core.knowledge.sql import date_form

    table = next((t for t in snapshot.tables if t.id == related.table), None)
    if table is None:
        return None
    name = related.time_column or clock_column(snapshot.metrics, table)
    column = next((c for c in table.columns if c.name == name), None) if name else None
    if column is None:
        return None
    kind = column.type.lower()
    form = date_form(table, column)
    if kind.startswith(("date", "timestamp")) or form in ("iso_date", "iso_time"):
        day = "SUBSTR(STR(?t), 1, 10)"
    elif form in ("compact_date", "compact_time"):
        day = (
            'CONCAT(SUBSTR(STR(?t), 1, 4), "-", SUBSTR(STR(?t), 5, 2), "-", SUBSTR(STR(?t), 7, 2))'
        )
    else:
        return None
    read = f'<{XSD.dateTime}>(CONCAT({day}, "T00:00:00Z"))'
    return column_property(snapshot, related.table, column.name), read


def shapes_graph(snapshot: KnowledgeSnapshot) -> Graph:
    """The SHACL graph of the rows the defined concepts require or bar (module doc)."""
    g = Graph()
    for prefix, ns in (("sh", SH), ("kn", KN), ("p", _ns(snapshot))):
        g.bind(prefix, ns)
    for term in snapshot.terms:
        structure = term.structure
        if structure is None or not structure.related_rows or not structure.table:
            continue
        shape = _ns(snapshot)[f"shape/{_local(term.term, snapshot)}"]
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, term_class(snapshot, term.term)))
        g.add((shape, RDFS.label, Literal(term.term, lang=snapshot.base_language)))
        for related in structure.related_rows:
            join = next(
                (
                    j
                    for j in snapshot.joins
                    if j.child_table == related.table and j.parent_table == structure.table
                ),
                None,
            )
            if join is None:
                # No join from those rows to its own: said, not checked.
                g.add((shape, KN.rows, Literal(_rows(related))))
                continue
            found = [f"?r <{join_property(snapshot, join.id)}> $this ."]
            if related.within_days:
                day = _day_of(snapshot, related)
                if day is None:
                    # Days no column here tells (no time column, a form not read): said, not
                    # checked, never checked as rows of any day (review E07).
                    g.add((shape, KN.rows, Literal(_rows(related))))
                    g.add((shape, KN.unchecked, Literal(_rows(related))))
                    continue
                prop, read = day
                found += [
                    f"?r <{prop}> ?t .",
                    f"FILTER ({read} >= NOW() - "
                    f'"P{related.within_days}D"^^<{XSD.dayTimeDuration}>)',
                ]
            checks = [_sparql(snapshot, c, f"?v{i}") for i, c in enumerate(related.conditions)]
            if any(check is None for check in checks):
                # A condition no SPARQL here says (like): said, not checked, never checked as
                # another (a constraint without it would find other rows).
                g.add((shape, KN.rows, Literal(_rows(related))))
                g.add((shape, KN.unchecked, Literal(_rows(related))))
                continue
            found += [line for check in checks if check for line in check]
            body = "\n  ".join(found)
            # A violation is a row barred that exists, or rows required that do not.
            select = (
                f"SELECT $this WHERE {{\n  {body}\n}}"
                if related.absent
                else f"SELECT $this WHERE {{\n  FILTER NOT EXISTS {{\n  {body}\n  }}\n}}"
            )
            constraint = BNode()
            g.add((shape, SH.sparql, constraint))
            g.add((constraint, RDF.type, SH.SPARQLConstraint))
            g.add((constraint, SH.message, Literal(_rows(related))))
            g.add((constraint, SH.select, Literal(select)))
    return g
