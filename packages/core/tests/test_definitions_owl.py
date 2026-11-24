"""The defined concepts as ontology (core.knowledge.definitions_owl): each an OWL 2 DL class
equivalent to its table and parts, its named things individuals, its rows a SHACL constraint
run here over rows as the mapping makes them (rdflib), apart from the ontology Ontop reads."""

from datetime import UTC, datetime, timedelta

from rdflib import Graph, Literal
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS, XSD

from core.knowledge.definitions_owl import (
    SH,
    definitions_graph,
    individual_iri,
    shapes_graph,
    term_class,
)
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    DefinitionStructure,
    Individual,
    JoinKnowledge,
    KnowledgeSnapshot,
    RelationParameter,
    RelationType,
    TableKnowledge,
    TermKnowledge,
)
from core.knowledge.rdf import (
    column_property,
    join_property,
    ontology_graph,
    relation_type_property,
    table_class,
)

AT = datetime(2026, 11, 24, tzinfo=UTC)
FILM = TableKnowledge(
    id="db.film", source_id="s", database="db", name="film",
    columns=[
        ColumnKnowledge(name="length", type="int"),
        ColumnKnowledge(name="rating", type="string"),
    ],
)  # fmt: skip
CUSTOMER = TableKnowledge(
    id="db.customer", source_id="s", database="db", name="customer",
    columns=[ColumnKnowledge(name="id", type="int")],
)  # fmt: skip
RENTAL = TableKnowledge(
    id="db.rental", source_id="s", database="db", name="rental",
    columns=[
        ColumnKnowledge(name="customer_id", type="int"),
        ColumnKnowledge(name="at", type="timestamp"),
    ],
)  # fmt: skip
JOIN = JoinKnowledge(
    id="rental_customer", child_table="db.rental", parent_table="db.customer",
    pairs=[("customer_id", "id")], cardinality="N:1", inner_safe=True,
)  # fmt: skip


def defined(name: str, **structure) -> TermKnowledge:
    return TermKnowledge(
        term=name, meaning=f"{name}의 정의", structure=DefinitionStructure(**structure),
        source="person", added_by="a", added_at=AT,
    )  # fmt: skip


LONG = defined(
    "장편 영화",
    table="db.film",
    conditions=[DefinitionCondition(table="db.film", column="length", op=">=", value="120")],
)
ADULT_LONG = defined(
    "성인 장편",
    table="db.film",
    conditions=[
        DefinitionCondition(table="db.film", column="rating", op="in", value=["R", "NC-17"])
    ],
    uses=["장편 영화"],
    broader=["장편 영화"],
)
NEAR = defined(
    "스벅 상권",
    relations=[
        DefinitionRelation(relation="근처", target_kind="individual", target="봄날카페", value=300)
    ],
    unmapped=["유동 인구가 많은"],
)
DORMANT = defined(
    "휴면 고객",
    table="db.customer",
    related_rows=[
        DefinitionRelated(table="db.rental", within_days=90, time_column="at", absent=True)
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p", version=1, created_at=AT, analysis_runs=[], tables=[FILM, CUSTOMER, RENTAL],
    joins=[JOIN], code_domains=[], concepts=[], metrics=[],
    terms=[LONG, ADULT_LONG, NEAR, DORMANT],
    individuals=[Individual(name="봄날카페", synonyms=["CafeNorth"])],
    relation_types=[
        RelationType(
            name="근처", label="근처", domain="", range="",
            parameter=RelationParameter(name="value", unit="m", default=500),
        )
    ],
)  # fmt: skip


def _intersection(g: Graph, node) -> list:
    [expression] = list(g.objects(node, OWL.equivalentClass))
    [members] = list(g.objects(expression, OWL.intersectionOf))
    return list(Collection(g, members))


def test_a_defined_concept_is_a_class_equivalent_to_its_table_and_parts():
    g = definitions_graph(SNAPSHOT)
    long = term_class(SNAPSHOT, "장편 영화")
    assert (long, RDF.type, OWL.Class) in g
    [table, bound] = _intersection(g, long)
    assert table == table_class(SNAPSHOT, "db.film")
    assert (bound, OWL.onProperty, column_property(SNAPSHOT, "db.film", "length")) in g
    [rng] = list(g.objects(bound, OWL.someValuesFrom))
    assert (rng, OWL.onDatatype, XSD.integer) in g
    [facets] = list(g.objects(rng, OWL.withRestrictions))
    [facet] = list(Collection(g, facets))
    assert (facet, XSD.minInclusive, Literal("120", datatype=XSD.integer)) in g
    # Made of another: its class among the parts; a kind confirmed: a subclass of it.
    adult = term_class(SNAPSHOT, "성인 장편")
    assert long in _intersection(g, adult)
    assert (adult, RDFS.subClassOf, long) in g


def test_a_relation_to_a_named_thing_holds_its_value_and_words_no_column_says_are_kept():
    g = definitions_graph(SNAPSHOT)
    near = term_class(SNAPSHOT, "스벅 상권")
    # Words no column says: its parts a necessary condition of it, never its definition (F14).
    assert not list(g.objects(near, OWL.equivalentClass))
    [restriction] = list(g.objects(near, RDFS.subClassOf))
    assert (restriction, OWL.onProperty, relation_type_property("p", "근처")) in g
    assert (restriction, OWL.hasValue, individual_iri(SNAPSHOT, "봄날카페")) in g
    assert (restriction, URI("threshold"), Literal(300.0)) in g
    assert (individual_iri(SNAPSHOT, "봄날카페"), RDF.type, OWL.NamedIndividual) in g
    assert any("유동 인구" in str(o) for o in g.objects(near, URI("unsaid")))


def test_the_ontology_ontop_reads_is_as_it_was():
    # No axiom of a definition in the OWL 2 QL ontology: an intersection is no QL axiom.
    g = ontology_graph(SNAPSHOT)
    assert not list(g.triples((None, OWL.equivalentClass, None)))
    assert not list(g.triples((None, OWL.intersectionOf, None)))


def test_rows_barred_are_a_shacl_constraint_that_finds_the_customer_who_rented_lately():
    shapes = shapes_graph(SNAPSHOT)
    [shape] = list(shapes.subjects(SH.targetClass, term_class(SNAPSHOT, "휴면 고객")))
    [constraint] = list(shapes.objects(shape, SH.sparql))
    select = str(next(shapes.objects(constraint, SH.select)))
    # Rows as the mapping makes them: each rental row joined to its customer, with its time.
    data = Graph()
    now = datetime.now(UTC)
    for i, (customer, days) in enumerate([("c1", 10), ("c2", 200)]):
        row, who = URI(f"rental/{i}"), URI(f"customer/{customer}")
        data.add((row, join_property(SNAPSHOT, "rental_customer"), who))
        data.add(
            (row, column_property(SNAPSHOT, "db.rental", "at"),
             Literal(now - timedelta(days=days), datatype=XSD.dateTime))
        )  # fmt: skip
    violating = {str(r[0]) for r in data.query(select.replace("$this", "?this"))}
    # c1 rented 10 days ago: no 휴면 고객 (a violation); c2 is.
    assert violating == {str(URI("customer/c1"))}


def URI(local: str):
    from core.knowledge.rdf import KN, _ns

    return (
        KN[local] if local in {"threshold", "unsaid", "unit", "unchecked"} else _ns(SNAPSHOT)[local]
    )


def test_a_definition_said_in_part_is_no_equivalence_and_rows_are_checked_by_every_operator():
    popular = defined("인기 영화", table="db.film", unmapped=["관객 평점이 높음"])
    big = defined(
        "큰 고객 없는",
        table="db.customer",
        related_rows=[
            DefinitionRelated(
                table="db.rental",
                absent=True,
                conditions=[
                    DefinitionCondition(
                        table="db.rental", column="customer_id", op=">", value="100"
                    )
                ],
            )
        ],
    )
    known = SNAPSHOT.model_copy(update={"terms": [popular, big]})
    g = definitions_graph(known)
    # Review F14: "인기 영화 ≡ film" would say every film is one.
    node = term_class(known, "인기 영화")
    assert not list(g.objects(node, OWL.equivalentClass))
    assert (node, RDFS.subClassOf, table_class(known, "db.film")) in g
    # Review F15: the "> 100" kept in the check; a rental of customer 1 is no violation.
    shapes = shapes_graph(known)
    [shape] = list(shapes.subjects(SH.targetClass, term_class(known, "큰 고객 없는")))
    [constraint] = list(shapes.objects(shape, SH.sparql))
    select = str(next(shapes.objects(constraint, SH.select)))
    data = Graph()
    for i, value in enumerate([1, 200]):
        row, who = URI(f"rental/{i}"), URI(f"customer/c{i}")
        data.add((row, join_property(known, "rental_customer"), who))
        data.add((row, column_property(known, "db.rental", "customer_id"), Literal(value)))
    violating = {str(r[0]) for r in data.query(select.replace("$this", "?this"))}
    assert violating == {str(URI("customer/c1"))}


def test_a_relation_s_value_is_no_equivalence_and_rows_compare_by_the_column_s_type():
    from core.knowledge.model import ColumnKnowledge as Column

    near = [
        defined(
            name,
            relations=[
                DefinitionRelation(
                    relation="근처", target_kind="individual", target="봄날카페", value=v, op="<="
                )
            ],
        )
        for name, v in (("스벅 300", 300), ("스벅 500", 500))
    ]
    coded = RENTAL.model_copy(
        update={"columns": [*RENTAL.columns, Column(name="code", type="string")]}
    )

    def rows_where(name: str, op: str, value: str):
        return defined(
            name,
            table="db.customer",
            related_rows=[
                DefinitionRelated(
                    table="db.rental",
                    absent=True,
                    conditions=[
                        DefinitionCondition(table="db.rental", column="code", op=op, value=value)
                    ],
                )
            ],
        )

    known = SNAPSHOT.model_copy(
        update={
            "tables": [FILM, CUSTOMER, coded],
            "terms": [
                *near,
                rows_where("큰 코드 없는", ">", "100"),
                rows_where("인사 없는", "=", 'Say "Hi"'),
            ],
        }
    )
    g = definitions_graph(known)
    # Review R07: ≤300m and ≤500m differ only in an annotation: neither is an equivalence.
    for name in ("스벅 300", "스벅 500"):
        assert not list(g.objects(term_class(known, name), OWL.equivalentClass))
    shapes = shapes_graph(known)

    def violating(name: str, values: list[str]) -> set[str]:
        [shape] = list(shapes.subjects(SH.targetClass, term_class(known, name)))
        [constraint] = list(shapes.objects(shape, SH.sparql))
        select = str(next(shapes.objects(constraint, SH.select)))
        data = Graph()
        for i, value in enumerate(values):
            row, who = URI(f"rental/{i}"), URI(f"customer/c{i}")
            data.add((row, join_property(known, "rental_customer"), who))
            data.add((row, column_property(known, "db.rental", "code"), Literal(value)))
        return {str(r[0]) for r in data.query(select.replace("$this", "?this"))}

    # Review R08: a text column compares as text: "001" is no more than "100"; "2" is.
    assert violating("큰 코드 없는", ["001", "100", "2"]) == {str(URI("customer/c2"))}
    # Review R09: a value with quotes is written as one, the query read.
    assert violating("인사 없는", ['Say "Hi"', "Hi"]) == {str(URI("customer/c0"))}


def test_rows_within_days_are_checked_on_the_query_s_time_column_by_day_whatever_its_type():
    from datetime import date

    def barred(column, time_column):
        rental = RENTAL.model_copy(update={"columns": [RENTAL.columns[0], column]})
        idle = defined(
            "휴면",
            table="db.customer",
            related_rows=[
                DefinitionRelated(
                    table="db.rental", within_days=90, time_column=time_column, absent=True
                )
            ],
        )
        return SNAPSHOT.model_copy(update={"tables": [FILM, CUSTOMER, rental], "terms": [idle]})

    def violating(known, values):
        shapes = shapes_graph(known)
        [shape] = list(shapes.subjects(SH.targetClass, term_class(known, "휴면")))
        [constraint] = list(shapes.objects(shape, SH.sparql))
        select = str(next(shapes.objects(constraint, SH.select)))
        data = Graph()
        for i, value in enumerate(values):
            row, who = URI(f"rental/{i}"), URI(f"customer/c{i}")
            data.add((row, join_property(known, "rental_customer"), who))
            data.add((row, column_property(known, "db.rental", "at"), Literal(value)))
        return {str(r[0]) for r in data.query(select.replace("$this", "?this"))}

    today = date.today()
    recent, old = today - timedelta(days=10), today - timedelta(days=200)
    # Review E07: no time column said, the query's clock column (a time-role one) is read; a
    # date-typed one compares by day with NOW(): the one who rented lately violates.
    clock = ColumnKnowledge(name="at", type="date", role="time")
    assert violating(barred(clock, None), [recent, old]) == {str(URI("customer/c0"))}
    # No column to read days on: said, not checked as rows of any day.
    plain = ColumnKnowledge(name="at", type="string")
    shapes = shapes_graph(barred(plain, None))
    assert not list(shapes.objects(None, SH.sparql))
    assert list(shapes.objects(None, URI("unchecked")))


def test_every_entity_the_ontology_uses_is_declared_in_it():
    # Review E13: a reasoner reads no untyped entity.
    g = definitions_graph(SNAPSHOT)
    assert (column_property(SNAPSHOT, "db.film", "length"), RDF.type, OWL.DatatypeProperty) in g
    assert (table_class(SNAPSHOT, "db.film"), RDF.type, OWL.Class) in g
    assert (relation_type_property("p", "근처"), RDF.type, OWL.ObjectProperty) in g
    assert (term_class(SNAPSHOT, "장편 영화"), RDF.type, OWL.Class) in g
