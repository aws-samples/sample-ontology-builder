"""Publish a snapshot as RDF: SKOS concepts and metrics, and a standard R2RML mapping.

Two graphs, both Turtle:
- ontology: concepts as classes with the relations between them (OWL object
  properties, each with its domain, range and the columns it runs through), table
  classes, column properties, metrics (SKOS + a small `kn:` vocabulary for what SKOS
  cannot say: aggregation, filters, time column, where a concept appears);
- mapping: R2RML only, so an OBDA engine (Ontop) can read it unchanged. Joins are
  reference object maps; a join into one code group uses an R2RML view of that group.
  A concept instance has one IRI from every table holding its key: each row links to
  the instances it names, and a concept's identity table maps its instances and their
  relations. Every map reads its table's rows view (knowledge/ontop_rows.py): the rows
  its rules keep, each named by its counted key; a table with no counted key is not
  mapped.
"""

from urllib.parse import quote

from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, SKOS, XSD

from core.knowledge.concepts import entity_template
from core.knowledge.identifiers import column_parts, segment
from core.knowledge.integrity_errors import KnowledgeIntegrityError
from core.knowledge.model import ConceptBinding, KnowledgeSnapshot, TableKnowledge, TextForm
from core.knowledge.ontop_rows import (
    day_column,
    key_columns,
    mapped_joins,
    mapped_tables,
    met_on_newest,
    newest_relation_name,
    read_as,
    relation_name,
    relation_schema,
    via_day,
    via_joins,
    via_relation_name,
)

# The language the code's own words are written in (a concept's problems).
CODE_LANGUAGE = "ko"
RR = Namespace("http://www.w3.org/ns/r2rml#")
KN = Namespace("urn:knoria:vocab#")


def _ns(snapshot: KnowledgeSnapshot) -> Namespace:
    return Namespace(f"urn:knoria:{snapshot.project_id}:")


def _local(text: str, snapshot: KnowledgeSnapshot | None = None) -> str:
    """A safe IRI segment: dots become "__", anything else outside [A-Za-z0-9_-] is
    percent-encoded (ids hold '>', '=', ','; codes may hold anything)."""
    if snapshot and snapshot.identifier_format == "scoped-v1":
        return segment(text)
    return quote(text.replace(".", "__"), safe="-_")


def _segment(text: str) -> str:
    """A name from the data (a code, a column) as one IRI segment, whatever it holds: a
    space, a reserved character (/ # ? …) or % is percent-encoded; letters, digits, _ - .
    ~ and anything beyond ASCII (Korean) stay, as IRIs hold them, so a code's IRI is
    the one it had before any of it needed encoding."""
    return "".join(c if _iri_char(c) else quote(c, safe="-_.~") for c in text)


# RFC 3987 ucschar: the characters beyond ASCII an IRI holds as they are (controls,
# private use and noncharacters are encoded like any reserved character).
_UCSCHAR = (
    (0xA0, 0xD7FF),
    (0xF900, 0xFDCF),
    (0xFDF0, 0xFFEF),
    *((plane << 16, (plane << 16) + 0xFFFD) for plane in range(1, 14)),
    (0xE1000, 0xEFFFD),
)


def _iri_char(c: str) -> bool:
    code = ord(c)
    return any(low <= code <= high for low, high in _UCSCHAR)


def table_class(snapshot: KnowledgeSnapshot, table_id: str) -> URIRef:
    return _ns(snapshot)[f"table/{_local(table_id, snapshot)}"]


def column_property(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> URIRef:
    return _ns(snapshot)[f"column/{_local(table_id, snapshot)}/{_segment(column)}"]


def join_property(snapshot: KnowledgeSnapshot, join_id: str) -> URIRef:
    return _ns(snapshot)[f"join/{_local(join_id, snapshot)}"]


def concept_iri(project_id: str, name: str) -> URIRef:
    return URIRef(f"urn:knoria:{project_id}:concept/{name}")


def concept_class(snapshot: KnowledgeSnapshot, name: str) -> URIRef:
    return concept_iri(snapshot.project_id, name)


def relation_type_property(project_id: str, name: str) -> URIRef:
    """A relation documents state; one IRI for every document that states it."""
    return URIRef(f"urn:knoria:{project_id}:relation-type/{quote(name, safe='-_')}")


def item_iri(snapshot: KnowledgeSnapshot, kind: str, item: str) -> URIRef | None:
    """The IRI the ontology graph gives a knowledge item of `kind` (the knowledge index's
    kinds: concept, term, table, column `table.column`, metric); None for one it holds no
    node of (an individual)."""
    ns = _ns(snapshot)
    if kind == "concept":
        return concept_class(snapshot, item)
    if kind == "table":
        return table_class(snapshot, item)
    if kind == "column":
        tables = {t.id for t in snapshot.tables}
        table, _, column = item.rpartition(".")
        return column_property(snapshot, table, column) if table in tables else None
    if kind == "term":
        return ns[f"term/{_local(item, snapshot)}"]
    if kind == "metric":
        return ns[f"metric/{_local(item, snapshot)}"]
    return None  # an individual is no node of the ontology graph


def relation_property(snapshot: KnowledgeSnapshot, relation_id: str) -> URIRef:
    return _ns(snapshot)[f"relation/{_local(relation_id, snapshot)}"]


def validate_iri_names(snapshot: KnowledgeSnapshot) -> None:
    """Refuse legacy encoding collisions until an explicit identifier migration.

    Existing non-colliding IRIs remain byte-for-byte stable for historical readers.
    """
    for kind, names in (
        ("table", [t.id for t in snapshot.tables]),
        ("join", [j.id for j in snapshot.joins]),
        ("metric", [m.id for m in snapshot.metrics]),
        ("term", [t.term for t in snapshot.terms]),
        ("relation", [r.id for r in snapshot.concept_relations]),
        ("code_domain", [d.id for d in snapshot.code_domains]),
    ):
        encoded: dict[str, str] = {}
        for name in names:
            local = _local(name, snapshot)
            previous = encoded.setdefault(local, name)
            if previous != name:
                raise KnowledgeIntegrityError(
                    "knowledge.rdf_identifier_collision",
                    f"{kind}:{name}",
                    f"RDF {kind} identifier collision: {previous!r}, {name!r}",
                    [f"{kind}:{previous}"],
                )


def mention_property(snapshot: KnowledgeSnapshot, binding: ConceptBinding) -> URIRef:
    """A row of the table names an instance through these columns."""
    columns = "+".join(_segment(c) for c in binding.columns)
    return _ns(snapshot)[f"mentions/{_local(binding.table, snapshot)}/{columns}"]


def _columns(g: Graph, snapshot: KnowledgeSnapshot, table_id: str, columns: list[str]) -> BNode:
    head = BNode()
    Collection(g, head, [column_property(snapshot, table_id, c) for c in columns])
    return head


def _forms(
    g: Graph,
    node: URIRef,
    forms: dict[str, TextForm],
    labels: tuple[URIRef, ...],
    description: URIRef | None = None,
    synonyms: URIRef | None = None,
) -> None:
    """An item's words in the knowledge's other languages (knowledge/forms.py), each tagged
    with its language beside the base words: one prefLabel a language, as SKOS has it."""
    for lang, form in sorted(forms.items()):
        for predicate in labels if form.label else ():
            g.add((node, predicate, Literal(form.label, lang=lang)))
        if description is not None and form.description:
            g.add((node, description, Literal(form.description, lang=lang)))
        for synonym in form.synonyms if synonyms is not None else ():
            g.add((node, synonyms, Literal(synonym, lang=lang)))


def _concepts(g: Graph, snapshot: KnowledgeSnapshot) -> None:
    base = snapshot.base_language
    labels = {c.name: c.label for c in snapshot.concepts}
    for concept in snapshot.concepts:
        node = concept_class(snapshot, concept.name)
        g.add((node, RDF.type, OWL.Class))
        g.add((node, RDF.type, SKOS.Concept))
        g.add((node, SKOS.prefLabel, Literal(concept.label, lang=base)))
        g.add((node, RDFS.label, Literal(concept.label, lang=base)))
        for synonym in concept.synonyms:
            g.add((node, SKOS.altLabel, Literal(synonym, lang=base)))
        if concept.description:
            g.add((node, SKOS.definition, Literal(concept.description, lang=base)))
        _forms(g, node, concept.i18n, (SKOS.prefLabel, RDFS.label), SKOS.definition, SKOS.altLabel)
        for parent in concept.broader:
            # A kind of a broader concept: every instance of it is one of that (OWL), and
            # its meaning narrower (SKOS).
            g.add((node, RDFS.subClassOf, concept_class(snapshot, parent)))
            g.add((node, SKOS.broader, concept_class(snapshot, parent)))
        if concept.source:
            g.add((node, KN.definedIn, Literal(concept.source)))
        if snapshot.identifier_format == "legacy":
            g.add((node, KN.keySize, Literal(concept.key_size, datatype=XSD.integer)))
        scopes = (
            sorted({b.identity_scope for b in concept.bindings if b.aligned})
            if snapshot.identifier_format == "scoped-v1"
            else [""]
        )
        for scope in scopes:
            g.add(
                (
                    node,
                    KN.instancesAt,
                    Literal(entity_template(snapshot.project_id, concept.name, [], scope=scope)),
                )
            )
        for identifier in concept.identifiers:
            table_id, column = column_parts(identifier)
            g.add((node, KN.identifiedBy, column_property(snapshot, table_id, column)))
        for binding in concept.bindings:
            at = BNode()
            g.add((node, KN.appearsIn, at))
            g.add((at, KN.onTable, table_class(snapshot, binding.table)))
            g.add((at, KN.columns, _columns(g, snapshot, binding.table, binding.columns)))
            g.add((at, KN.identity, Literal(binding.identity)))
            g.add((at, KN.aligned, Literal(binding.aligned)))
            if snapshot.identifier_format == "scoped-v1":
                g.add((at, KN.identityScope, Literal(binding.identity_scope)))
                g.add((at, KN.keySize, Literal(len(binding.columns), datatype=XSD.integer)))
            if binding.join:
                g.add((at, KN.viaJoin, join_property(snapshot, binding.join)))
            if not binding.aligned:
                continue
            mention = mention_property(snapshot, binding)
            g.add((mention, RDF.type, OWL.ObjectProperty))
            g.add((mention, RDFS.domain, table_class(snapshot, binding.table)))
            g.add((mention, RDFS.range, node))
            g.add((mention, RDFS.label, Literal(concept.label, lang=base)))
        for problem in concept.problems:
            g.add((node, KN.problem, Literal(problem, lang=CODE_LANGUAGE)))
    for kind in snapshot.relation_types:
        prop = relation_type_property(snapshot.project_id, kind.name)
        g.add((prop, RDF.type, OWL.ObjectProperty))
        g.add((prop, RDFS.label, Literal(kind.label, lang=base)))
        _forms(g, prop, kind.i18n, (RDFS.label,), SKOS.definition)
        # An end not said ("") is any concept: no domain or range axiom, not one of no name.
        if kind.domain:
            g.add((prop, RDFS.domain, concept_class(snapshot, kind.domain)))
        if kind.range:
            g.add((prop, RDFS.range, concept_class(snapshot, kind.range)))
        if kind.description:
            g.add((prop, SKOS.definition, Literal(kind.description, lang=base)))
        if kind.source:
            g.add((prop, KN.definedIn, Literal(kind.source)))
    for relation in snapshot.concept_relations:
        prop = relation_property(snapshot, relation.id)
        g.add((prop, RDF.type, OWL.ObjectProperty))
        g.add((prop, RDFS.domain, concept_class(snapshot, relation.subject)))
        g.add((prop, RDFS.range, concept_class(snapshot, relation.object)))
        name = relation.label or labels.get(relation.object, relation.object)
        g.add((prop, RDFS.label, Literal(name, lang=base)))
        _forms(g, prop, relation.i18n, (RDFS.label,))
        g.add((prop, KN.onTable, table_class(snapshot, relation.table)))
        g.add((prop, KN.columns, _columns(g, snapshot, relation.table, relation.columns)))
        g.add((prop, KN.cardinality, Literal("N:1")))
        if relation.join:
            g.add((prop, KN.viaJoin, join_property(snapshot, relation.join)))
        if relation.coverage is not None:
            g.add((prop, KN.coverage, Literal(relation.coverage, datatype=XSD.decimal)))


def ontology_graph(snapshot: KnowledgeSnapshot) -> Graph:
    """Every text tagged with the language it is written in: the base words with the
    knowledge's base language, each form with its own."""
    validate_iri_names(snapshot)
    ns = _ns(snapshot)
    base = snapshot.base_language
    g = Graph()
    g.bind("skos", SKOS)
    g.bind("owl", OWL)
    g.bind("kn", KN)
    g.bind("p", ns)
    _concepts(g, snapshot)
    for table in snapshot.tables:
        cls = table_class(snapshot, table.id)
        g.add((cls, RDF.type, RDFS.Class))
        g.add((cls, RDFS.label, Literal(table.label or table.name, lang=base)))
        g.add((cls, RDFS.comment, Literal(table.description, lang=base)))
        _forms(g, cls, table.i18n, (RDFS.label,), RDFS.comment)
        g.add((cls, KN.tableRole, Literal(table.role)))
        g.add((cls, KN.grain, Literal(table.grain, lang=base)))
        if snapshot.identifier_format == "scoped-v1":
            g.add((cls, KN.tableId, Literal(table.id)))
            g.add((cls, KN.sourceId, Literal(table.source_id)))
            g.add((cls, KN.sourceName, Literal(table.source_name)))
            g.add((cls, KN.physicalDatabase, Literal(table.database)))
            g.add((cls, KN.physicalTable, Literal(f"{table.database}.{table.name}")))
        else:
            g.add((cls, KN.physicalTable, Literal(table.id)))
        for column in table.columns:
            prop = column_property(snapshot, table.id, column.name)
            g.add((prop, RDF.type, RDF.Property))
            g.add((prop, RDFS.domain, cls))
            g.add((prop, RDFS.label, Literal(column.label or column.name, lang=base)))
            if column.description:
                g.add((prop, RDFS.comment, Literal(column.description, lang=base)))
            g.add((prop, KN.columnRole, Literal(column.role)))
            g.add((prop, KN.physicalColumn, Literal(column.name)))
            for synonym in column.synonyms:
                g.add((prop, SKOS.altLabel, Literal(synonym, lang=base)))
            _forms(g, prop, column.i18n, (RDFS.label,), RDFS.comment, SKOS.altLabel)
            if column.code_domain:
                g.add((prop, KN.codeDomain, ns[f"codes/{_local(column.code_domain, snapshot)}"]))
    for domain in snapshot.code_domains:
        node = ns[f"codes/{_local(domain.id, snapshot)}"]
        g.add((node, RDF.type, SKOS.ConceptScheme))
        for code, name in domain.values.items():
            value = ns[f"codes/{_local(domain.id, snapshot)}/{_segment(code)}"]
            g.add((value, RDF.type, SKOS.Concept))
            g.add((value, SKOS.inScheme, node))
            g.add((value, SKOS.notation, Literal(code)))
            g.add((value, SKOS.prefLabel, Literal(name, lang=base)))
    # The users' own words: a concept each, pointing at the tables and columns it means.
    for term in snapshot.terms:
        node = ns[f"term/{_local(term.term, snapshot)}"]
        g.add((node, RDF.type, SKOS.Concept))
        g.add((node, RDF.type, KN.Term))
        g.add((node, SKOS.prefLabel, Literal(term.term, lang=base)))
        g.add((node, SKOS.definition, Literal(term.meaning, lang=base)))
        g.add((node, KN.definedIn, Literal(term.source)))
        for synonym in term.synonyms:
            g.add((node, SKOS.altLabel, Literal(synonym, lang=base)))
        _forms(g, node, term.i18n, (SKOS.prefLabel,), SKOS.definition, SKOS.altLabel)
        for ref in term.refers:
            if ref.table and ref.column:
                g.add((node, KN.refersTo, column_property(snapshot, ref.table, ref.column)))
                for value in ref.values:
                    g.add((node, KN.meansValue, Literal(value)))
            elif ref.table:
                g.add((node, KN.refersTo, table_class(snapshot, ref.table)))
    for metric in snapshot.metrics:
        node = ns[f"metric/{_local(metric.id, snapshot)}"]
        g.add((node, RDF.type, KN.Metric))
        g.add((node, RDF.type, SKOS.Concept))
        g.add((node, SKOS.prefLabel, Literal(metric.label, lang=base)))
        for synonym in metric.synonyms:
            g.add((node, SKOS.altLabel, Literal(synonym, lang=base)))
        g.add((node, SKOS.definition, Literal(metric.description, lang=base)))
        _forms(g, node, metric.i18n, (SKOS.prefLabel,), SKOS.definition, SKOS.altLabel)
        g.add((node, KN.onTable, table_class(snapshot, metric.table)))
        g.add((node, KN.aggregation, Literal(metric.aggregation)))
        if metric.divide_by is not None:
            g.add((node, KN.divideBy, ns[f"metric/{_local(metric.divide_by, snapshot)}"]))
        if metric.target_column:
            g.add((node, KN.target, column_property(snapshot, metric.table, metric.target_column)))
        if metric.time_column:
            g.add(
                (node, KN.timeColumn, column_property(snapshot, metric.table, metric.time_column))
            )
        for condition in metric.filters:
            f = BNode()
            g.add((node, KN.filter, f))
            g.add((f, KN.column, column_property(snapshot, metric.table, condition.column)))
            g.add((f, KN.operator, Literal(condition.op)))
            values = condition.value if isinstance(condition.value, list) else [condition.value]
            for value in values:
                g.add((f, KN.value, Literal(value)))
        g.add((node, KN.status, Literal(metric.status)))
        g.add((node, KN.version, Literal(snapshot.version, datatype=XSD.integer)))
    _meanings(g, snapshot, ns)
    return g


def _meanings(g: Graph, snapshot: KnowledgeSnapshot, ns: Namespace) -> None:
    """Each business meaning a person linked (knowledge/meanings.py): a SKOS concept of
    the project's meaning scheme, a preferred label a language, its other names, its
    definition and scope, the meaning it narrows, who decided it on what; and each item
    linked to it (kn:meaning), which keeps its own definition."""
    if not snapshot.meanings:
        return
    scheme = ns["meanings"]
    g.add((scheme, RDF.type, SKOS.ConceptScheme))
    base = snapshot.base_language
    for meaning in snapshot.meanings:
        node = ns[f"meaning/{meaning.id}"]
        g.add((node, RDF.type, SKOS.Concept))
        g.add((node, RDF.type, KN.Meaning))
        g.add((node, SKOS.inScheme, scheme))
        for language, label in meaning.labels.items():
            g.add((node, SKOS.prefLabel, Literal(label, lang=language)))
        for language, names in meaning.alt_labels.items():
            for name in names:
                g.add((node, SKOS.altLabel, Literal(name, lang=language)))
        if meaning.definition:
            g.add((node, SKOS.definition, Literal(meaning.definition, lang=base)))
        if meaning.scope_note:
            g.add((node, SKOS.scopeNote, Literal(meaning.scope_note, lang=base)))
        if meaning.broader:
            g.add((node, SKOS.broader, ns[f"meaning/{meaning.broader}"]))
        decision = meaning.decision
        g.add((node, KN.decidedBy, Literal(decision.decided_by)))
        g.add((node, KN.decidedAt, Literal(decision.decided_at, datatype=XSD.dateTime)))
        for evidence in decision.evidence:
            g.add((node, KN.evidence, Literal(evidence)))
    for metric in snapshot.metrics:
        if metric.meaning_id:
            member = ns[f"metric/{_local(metric.id, snapshot)}"]
            g.add((member, KN.meaning, ns[f"meaning/{metric.meaning_id}"]))
    for term in snapshot.terms:
        if term.meaning_id:
            member = ns[f"term/{_local(term.term, snapshot)}"]
            g.add((member, KN.meaning, ns[f"meaning/{term.meaning_id}"]))
    for concept in snapshot.concepts:
        if concept.meaning_id:
            member = concept_class(snapshot, concept.name)
            g.add((member, KN.meaning, ns[f"meaning/{concept.meaning_id}"]))


def _quoted(column: str) -> str:
    """A column as SQL names it, a quote in its name doubled."""
    return '"' + column.replace('"', '""') + '"'


def _relation(snapshot: KnowledgeSnapshot, table: TableKnowledge, newest: bool = False) -> str:
    """The relation Ontop reads for the table: its rows view (knowledge/ontop_rows.py),
    `newest`: on its newest partition alone."""
    name = newest_relation_name(table) if newest else relation_name(table)
    return f"{_quoted(relation_schema(snapshot))}.{_quoted(name)}"


def _template(snapshot: KnowledgeSnapshot, table: TableKnowledge) -> str:
    """A row's IRI: its counted key, each part as the count read it."""
    parts = "/".join(f"{{{name}}}" for name, _ in key_columns(table))
    return f"urn:knoria:{snapshot.project_id}:row/{_local(table.id, snapshot)}/{parts}"


def _logical(
    g: Graph, triples_map: URIRef, snapshot: KnowledgeSnapshot, table: TableKnowledge
) -> None:
    logical = BNode()
    g.add((triples_map, RR.logicalTable, logical))
    g.add((logical, RR.tableName, Literal(_relation(snapshot, table))))


def _template_map(g: Graph, triples_map: URIRef, predicate: URIRef, template: str) -> None:
    pom, obj = BNode(), BNode()
    g.add((triples_map, RR.predicateObjectMap, pom))
    g.add((pom, RR.predicate, predicate))
    g.add((pom, RR.objectMap, obj))
    g.add((obj, RR.template, Literal(template)))


def _entity_maps(g: Graph, snapshot: KnowledgeSnapshot, maps: dict[str, URIRef]) -> None:
    """Rows name the instances they hold; identity tables map instances and relations."""
    ns = _ns(snapshot)
    project = snapshot.project_id
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            row_map = maps.get(binding.table)
            if not binding.aligned or row_map is None:
                continue
            table = snapshot.table(binding.table)
            # The instance a row names is who the row is (ontop_rows.who_columns).
            reads = [read_as(table, c) for c in binding.columns]
            template = entity_template(project, concept.name, reads, scope=binding.identity_scope)
            _template_map(g, row_map, mention_property(snapshot, binding), template)
            if not binding.identity:
                continue
            entity_map = ns[f"map/entity/{_segment(concept.name)}/{_local(table.id, snapshot)}"]
            g.add((entity_map, RDF.type, RR.TriplesMap))
            _logical(g, entity_map, snapshot, table)
            subject = BNode()
            g.add((entity_map, RR.subjectMap, subject))
            g.add((subject, RR.template, Literal(template)))
            g.add((subject, RR["class"], concept_class(snapshot, concept.name)))
            for relation in snapshot.concept_relations:
                if relation.subject == concept.name and relation.table == table.id:
                    _template_map(
                        g,
                        entity_map,
                        relation_property(snapshot, relation.id),
                        entity_template(
                            project,
                            relation.object,
                            [read_as(table, c) for c in relation.columns],
                            scope=relation.object_scope,
                        ),
                    )


def mapping_graph(snapshot: KnowledgeSnapshot) -> Graph:
    validate_iri_names(snapshot)
    ns = _ns(snapshot)
    g = Graph()
    g.bind("rr", RR)
    g.bind("p", ns)
    maps: dict[str, URIRef] = {}
    # A table whose rows no counted key names is not mapped, nor any join of it.
    for table in mapped_tables(snapshot):
        triples_map = ns[f"map/{_local(table.id, snapshot)}"]
        maps[table.id] = triples_map
        g.add((triples_map, RDF.type, RR.TriplesMap))
        _logical(g, triples_map, snapshot, table)
        subject = BNode()
        g.add((triples_map, RR.subjectMap, subject))
        g.add((subject, RR.template, Literal(_template(snapshot, table))))
        g.add((subject, RR["class"], table_class(snapshot, table.id)))
        for column in table.columns:
            pom, obj = BNode(), BNode()
            g.add((triples_map, RR.predicateObjectMap, pom))
            g.add((pom, RR.predicate, column_property(snapshot, table.id, column.name)))
            g.add((pom, RR.objectMap, obj))
            g.add((obj, RR.column, Literal(_quoted(read_as(table, column.name)))))
    _entity_maps(g, snapshot, maps)
    for join in mapped_joins(snapshot):
        parent_map = maps.get(join.parent_table)
        child_map = maps.get(join.child_table)
        if parent_map is None or child_map is None:
            continue
        parent = snapshot.table(join.parent_table)
        # A dated parent not aligned by date is met on its newest partition, as the
        # compiler joins it (knowledge/sql.py _joined); aligned, on the child row's day.
        newest = met_on_newest(snapshot, join)
        relation = _relation(snapshot, parent, newest=newest)
        if join.parent_conditions or newest:
            # A view of the parent: one code group, its newest partition, or both.
            view = ns[f"map/{_local(join.parent_table, snapshot)}/{_local(join.id, snapshot)}"]
            g.add((view, RDF.type, RR.TriplesMap))
            logical = BNode()
            g.add((view, RR.logicalTable, logical))
            if join.parent_conditions:
                where = " AND ".join(
                    f"""{_quoted(c)} = '{v.replace("'", "''")}'"""
                    for c, v in join.parent_conditions
                )
                g.add((logical, RR.sqlQuery, Literal(f"SELECT * FROM {relation} WHERE {where}")))
            else:
                g.add((logical, RR.tableName, Literal(relation)))
            subject = BNode()
            g.add((view, RR.subjectMap, subject))
            g.add((subject, RR.template, Literal(_template(snapshot, parent))))
            g.add((subject, RR["class"], table_class(snapshot, parent.id)))
            parent_map = view
        pom, ref = BNode(), BNode()
        g.add((child_map, RR.predicateObjectMap, pom))
        g.add((pom, RR.predicate, join_property(snapshot, join.id)))
        g.add((pom, RR.objectMap, ref))
        g.add((ref, RR.parentTriplesMap, parent_map))
        pairs = list(join.pairs)
        if join.aligned_on:
            # The child row's day and the parent's, both as text (the compiler's).
            child_day, parent_day = join.aligned_on
            pairs.append(
                (
                    day_column(snapshot, snapshot.table(join.child_table), child_day),
                    day_column(snapshot, parent, parent_day),
                )
            )
        child_table = snapshot.table(join.child_table)
        for child, parent_column in pairs:
            # A tie of rows meets on who each row is, on both sides (D22 id.per_group).
            condition = BNode()
            g.add((ref, RR.joinCondition, condition))
            g.add((condition, RR.child, Literal(_quoted(read_as(child_table, child)))))
            g.add((condition, RR.parent, Literal(_quoted(read_as(parent, parent_column)))))
    # A parent the mapping cannot hold (no counted key), reached through each join that
    # measured its key unique where it reads it: a subject of that join alone, never a
    # row of the parent's class (knowledge/ontop_rows.py via_joins).
    for join in via_joins(snapshot):
        child_map = maps.get(join.child_table)
        if child_map is None:
            continue
        parent = snapshot.table(join.parent_table)
        view = ns[f"map/{_local(join.parent_table, snapshot)}/via/{_local(join.id, snapshot)}"]
        g.add((view, RDF.type, RR.TriplesMap))
        logical = BNode()
        g.add((view, RR.logicalTable, logical))
        g.add(
            (
                logical,
                RR.tableName,
                Literal(f"{_quoted(relation_schema(snapshot))}.{_quoted(via_relation_name(join))}"),
            )
        )
        day = via_day(join)
        parts = "/".join(f"{{{p}}}" for _, p in join.pairs) + (f"/{{{day}}}" if day else "")
        subject = BNode()
        g.add((view, RR.subjectMap, subject))
        at = (
            f"urn:knoria:{snapshot.project_id}:row/{_local(parent.id, snapshot)}"
            f"/via/{_local(join.id, snapshot)}"
        )
        template = f"{at}/{parts}"
        g.add((subject, RR.template, Literal(template)))
        for column in parent.columns:
            pom, obj = BNode(), BNode()
            g.add((view, RR.predicateObjectMap, pom))
            g.add((pom, RR.predicate, column_property(snapshot, parent.id, column.name)))
            g.add((pom, RR.objectMap, obj))
            g.add((obj, RR.column, Literal(_quoted(column.name))))
        pom, ref = BNode(), BNode()
        g.add((child_map, RR.predicateObjectMap, pom))
        g.add((pom, RR.predicate, join_property(snapshot, join.id)))
        g.add((pom, RR.objectMap, ref))
        g.add((ref, RR.parentTriplesMap, view))
        pairs = list(join.pairs)
        if join.aligned_on and day:
            child_day = day_column(snapshot, snapshot.table(join.child_table), join.aligned_on[0])
            pairs.append((child_day, day))
        for child, parent_column in pairs:
            condition = BNode()
            g.add((ref, RR.joinCondition, condition))
            g.add((condition, RR.child, Literal(_quoted(child))))
            g.add((condition, RR.parent, Literal(_quoted(parent_column))))
    return g
