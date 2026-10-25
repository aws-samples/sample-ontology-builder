from datetime import UTC, datetime

from rdflib import RDF, RDFS, Namespace
from rdflib.namespace import OWL

from core.analysis.athena import QueryResult
from core.knowledge.concepts import derive_concepts, uniqueness_candidates
from core.knowledge.edit import (
    ConceptBind,
    ConceptMerge,
    ConceptUnbind,
    ConceptUpdate,
    recorded,
    replay,
)
from core.knowledge.merge import replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.knowledge.rdf import mapping_graph, ontology_graph
from core.knowledge.verify import verify_identities

RR = Namespace("http://www.w3.org/ns/r2rml#")


def table(name: str, columns: list[str], key: list[str], **fields) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{name}",
        source_id="s1",
        database="dw",
        name=name,
        columns=[ColumnKnowledge(name=c, type="string", label=c.upper()) for c in columns],
        key_columns=key,
        key_verified=bool(key),
        **fields,
    )


USERS = table(
    "users",
    ["dt", "guid", "country_cd", "main_client_ref"],
    ["dt", "guid"],
    temporal_partition_keys=["dt"],
)
CHARACTERS = table("characters", ["client_ref", "guid"], ["client_ref"])
COUNTRIES = table("countries", ["cd2", "cd3", "continent"], ["cd2"])
SALES = table(
    "sales", ["line_id", "txn_id", "guid", "game_id", "product_id"], ["line_id", "txn_id"]
)
PRODUCTS = table("products", ["game_id", "product_id", "name"], ["game_id", "product_id"])
ACCOUNTS = table("accounts", ["game_id", "key_type", "key_val"], ["game_id", "key_type", "key_val"])
CODES = table("codes", ["kind", "code"], [])


def join(child: str, parent: str, pairs, **fields) -> JoinKnowledge:
    return JoinKnowledge(
        id=f"dw.{child}->dw.{parent}:" + "+".join(c for c, _ in pairs),
        child_table=f"dw.{child}",
        parent_table=f"dw.{parent}",
        pairs=pairs,
        cardinality="N:1",
        inner_safe=True,
        coverage=0.99,
        **fields,
    )


def concept(name: str, *identifiers: str) -> Concept:
    return Concept(name=name, label=name, identifiers=[f"dw.{i}" for i in identifiers])


def snapshot(**changes) -> KnowledgeSnapshot:
    base = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=["run1"],
        tables=[USERS, CHARACTERS, COUNTRIES, SALES, PRODUCTS, ACCOUNTS, CODES],
        joins=[
            join("users", "countries", [("country_cd", "cd2")]),
            join("sales", "products", [("product_id", "product_id"), ("game_id", "game_id")]),
            join("characters", "users", [("guid", "guid")]),
            join("users", "codes", [("country_cd", "code")], parent_conditions=[("kind", "C")]),
        ],
        code_domains=[],
        concepts=[
            concept("user", "users.guid", "characters.guid", "sales.guid", "accounts.key_val"),
            concept("character", "characters.client_ref", "users.main_client_ref"),
            concept("country", "countries.cd2", "countries.cd3"),
            concept("continent", "countries.continent"),
            concept("product", "products.game_id", "products.product_id", "sales.product_id"),
            concept("game", "products.game_id"),
            concept("payment_line", "sales.line_id"),
            concept("code", "codes.code"),
        ],
        metrics=[],
    )
    return base.model_copy(update=changes)


def of(snap: KnowledgeSnapshot, name: str) -> Concept:
    return next(c for c in snap.concepts if c.name == name)


def bindings(snap: KnowledgeSnapshot, name: str) -> set[tuple]:
    return {
        (b.table.removeprefix("dw."), tuple(b.columns), b.identity, b.join is not None, b.aligned)
        for b in of(snap, name).bindings
    }


def relations(snap: KnowledgeSnapshot) -> set[tuple]:
    return {
        (r.subject, r.object, r.table.removeprefix("dw."), tuple(r.columns))
        for r in snap.concept_relations
    }


def test_a_table_whose_key_a_concept_claims_holds_its_instances():
    derived = derive_concepts(snapshot())
    # The time partition is not part of who a user is.
    assert ("users", ("guid",), True, False, True) in bindings(derived, "user")
    assert ("characters", ("client_ref",), True, False, True) in bindings(derived, "character")
    # A second identifier in the concept's own table is not a relation to itself.
    assert bindings(derived, "country") >= {("countries", ("cd2",), True, False, True)}
    assert not any(r[0] == r[1] for r in relations(derived))


def test_measured_joins_carry_a_concept_to_the_tables_that_name_it():
    derived = derive_concepts(snapshot())
    # Nobody said users.country_cd is a country; the join into the countries says so.
    assert ("users", ("country_cd",), False, True, True) in bindings(derived, "country")
    # A composite reference, in the order of the concept's key, replaces the lone claim.
    product = bindings(derived, "product")
    assert ("sales", ("game_id", "product_id"), False, True, True) in product
    assert ("sales", ("product_id",), False, False, False) not in product
    # The product's game_id still names the game on its own.
    assert ("sales", ("game_id",), False, False, True) in bindings(
        derive_concepts(
            snapshot(
                concepts=[
                    *snapshot().concepts[:5],
                    concept("game", "products.game_id", "sales.game_id"),
                ]
            )
        ),
        "game",
    )
    # A join into one group of a code table is a code, not a concept.
    assert all(b[0] != "users" for b in bindings(derived, "code"))


def test_relations_run_from_a_concepts_own_table_to_what_it_names():
    assert relations(derive_concepts(snapshot())) == {
        ("user", "country", "users", ("country_cd",)),
        ("user", "character", "users", ("main_client_ref",)),
        ("character", "user", "characters", ("guid",)),
        ("country", "continent", "countries", ("continent",)),
        ("product", "game", "products", ("game_id",)),
    }


def test_a_key_of_another_shape_is_a_problem_not_the_same_instance():
    derived = derive_concepts(snapshot())
    user = of(derived, "user")
    assert user.key_size == 1
    assert ("accounts", ("key_val",), False, False, True) in bindings(derived, "user")
    product = of(derived, "product")
    assert product.key_size == 2 and product.problems == []
    shaped = derive_concepts(
        snapshot(
            concepts=[
                concept(
                    "user",
                    "users.guid",
                    "accounts.game_id",
                    "accounts.key_type",
                    "accounts.key_val",
                )
            ]
        )
    )
    assert ("accounts", ("game_id", "key_type", "key_val"), True, False, False) in bindings(
        shaped, "user"
    )
    assert "accounts" in of(shaped, "user").problems[0]


def test_a_claim_counted_unique_makes_the_table_its_identity():
    snap = snapshot()
    candidates = uniqueness_candidates(snap)
    # users is a user's identity by its key already: nothing there to count.
    assert ("dw.sales", ["line_id"]) in candidates
    assert all(table != "dw.users" for table, _ in candidates)

    def query(sql):
        unique = "line_id" in sql and "txn_id" not in sql
        return QueryResult(["n", "d"], [["10", "10" if unique else "3"]], 0)

    measured = verify_identities(snap, query)
    assert measured.table("dw.sales").unique_sets == [["line_id"]]
    derived = derive_concepts(measured)
    assert ("sales", ("line_id",), True, False, True) in bindings(derived, "payment_line")
    assert ("payment_line", "user", "sales", ("guid",)) in relations(derived)
    assert ("payment_line", "product", "sales", ("game_id", "product_id")) in relations(derived)


def test_a_reanalysis_that_names_a_concept_differently_keeps_the_published_name():
    published = derive_concepts(snapshot())
    fresh = snapshot(
        version=2,
        analysis_runs=["run2"],
        concepts=[
            Concept(name="gamer", label="게이머", identifiers=["dw.users.guid", "dw.sales.guid"])
        ],
    )
    merged = replace_source(published, fresh, "s1")
    # The published name, never the new one; the other tables' own concepts, unchanged
    # and not read again, are held (merge._held_identities).
    names = [c.name for c in merged.concepts]
    assert "user" in names and "gamer" not in names
    assert "게이머" in of(merged, "user").synonyms


def test_a_person_corrects_concepts_and_the_correction_outlives_a_reanalysis():
    edited = recorded(
        snapshot(),
        [
            ConceptUpdate(concept="user", label="회원", synonyms=["유저"]),
            ConceptUnbind(concept="user", table="dw.accounts", columns=["key_val"]),
            ConceptBind(concept="game", table="dw.sales", columns=["game_id"]),
            ConceptMerge(concept="continent", into="country"),
        ],
    )
    merged, skipped = replay(replace_source(derive_concepts(edited), snapshot(version=2), "s1"))
    derived = derive_concepts(merged)
    user = of(derived, "user")
    assert (user.label, user.synonyms) == ("회원", ["유저"])
    assert all(b[0] != "accounts" for b in bindings(derived, "user"))
    assert "continent" not in {c.name for c in derived.concepts}
    assert skipped == []


def test_the_ontology_and_the_mapping_name_one_instance_once():
    derived = derive_concepts(snapshot())
    ns = Namespace("urn:knoria:p:")
    onto = ontology_graph(derived)
    assert (ns["concept/user"], RDF.type, OWL.Class) in onto
    [relation] = [
        p for p in onto.subjects(RDF.type, OWL.ObjectProperty) if "relation/character" in p
    ]
    assert (relation, RDFS.domain, ns["concept/character"]) in onto
    assert (relation, RDFS.range, ns["concept/user"]) in onto

    mapping = mapping_graph(derived)
    templates = {str(t) for t in mapping.objects(None, RR.template)}
    # The same user from the users table and from a character's row.
    assert "urn:knoria:p:entity/user/{guid}" in templates
    assert "urn:knoria:p:entity/product/{game_id}/{product_id}" in templates
    entity_maps = [s for s in mapping.subjects(RDF.type, RR.TriplesMap) if "map/entity/" in s]
    assert len(entity_maps) == 4  # user, character, country, product: one per identity table
