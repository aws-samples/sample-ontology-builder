"""A foreign key must name its actual parent entity without merging independent issuers."""

from datetime import UTC, datetime

import pytest
from r2rml import materialize
from test_query_semantics import loaded

from core.knowledge.concepts import derive_concepts, entity_iri
from core.knowledge.identifiers import binding_key
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.knowledge.rdf import (
    column_property,
    concept_class,
    mapping_graph,
    mention_property,
    relation_property,
)

PARENT = "table_" + "a" * 32
CHILD = "table_" + "b" * 32
OTHER_PARENT = "table_" + "c" * 32


def reference_snapshot(*, composite=False):
    parent_columns = ["tenant", "id", "name"] if composite else ["id", "name"]
    child_columns = (
        ["order_id", "customer_id", "customer_tenant"] if composite else ["order_id", "customer_id"]
    )
    parent_key = ["tenant", "id"] if composite else ["id"]
    pairs = [("customer_id", "id")]
    if composite:
        # Deliberately opposite to the parent's key order.
        pairs.append(("customer_tenant", "tenant"))
    return KnowledgeSnapshot(
        project_id="p",
        version=2,
        created_at=datetime(2026, 10, 15, tzinfo=UTC),
        schema_version=3,
        identifier_format="scoped-v1",
        identifier_manifest="reviewed-manifest",
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id=PARENT,
                source_id="warehouse",
                database="dw",
                name="customers",
                columns=[ColumnKnowledge(name=name, type="string") for name in parent_columns],
                key_columns=parent_key,
                key_verified=True,
            ),
            TableKnowledge(
                id=CHILD,
                source_id="warehouse",
                database="dw",
                name="orders",
                columns=[ColumnKnowledge(name=name, type="string") for name in child_columns],
                key_columns=["order_id"],
                key_verified=True,
            ),
        ],
        joins=[
            JoinKnowledge(
                id="orders-customer",
                child_table=CHILD,
                parent_table=PARENT,
                pairs=pairs,
                cardinality="N:1",
                parent_unique=True,
                coverage=0.99,
                inner_safe=False,
            )
        ],
        concepts=[
            Concept(
                name="customer",
                label="Customer",
                identifiers=[
                    *(f"{PARENT}.{column}" for column in parent_key),
                    *(f"{CHILD}.{column}" for column, _ in pairs),
                ],
            ),
            Concept(name="order", label="Order", identifiers=[f"{CHILD}.order_id"]),
        ],
        metrics=[],
        code_domains=[],
    )


def customer_bindings(snapshot):
    return next(concept for concept in snapshot.concepts if concept.name == "customer").bindings


@pytest.mark.parametrize("composite", [False, True])
def test_generated_mapping_joins_relation_objects_to_actual_parent_entities(composite):
    snapshot = derive_concepts(reference_snapshot(composite=composite))
    bindings = customer_bindings(snapshot)
    parent = next(binding for binding in bindings if binding.table == PARENT)
    order = next(concept for concept in snapshot.concepts if concept.name == "order").bindings[0]
    relation = next(
        relation
        for relation in snapshot.concept_relations
        if relation.subject == "order" and relation.object == "customer"
    )
    rows = (
        {
            PARENT: [("east", "42", "Alice"), ("west", "42", "Bob")],
            CHILD: [("o1", "42", "east"), ("o2", "42", "west")],
        }
        if composite
        else {
            PARENT: [("42", "Alice"), ("43", "Bob")],
            CHILD: [("o1", "42"), ("o2", "43")],
        }
    )
    with loaded(snapshot, rows) as db:
        expected = db.execute(
            "SELECT o.order_id, c.name FROM dw.orders o JOIN dw.customers c "
            "ON o.customer_id = c.id"
            + (" AND o.customer_tenant = c.tenant" if composite else "")
            + " ORDER BY o.order_id"
        ).fetchall()
        graph = materialize(db, snapshot, mapping_graph(snapshot))
    query = f"""
        SELECT ?id ?name WHERE {{
            ?order a <{concept_class(snapshot, "order")}> ;
                <{relation_property(snapshot, relation.id)}> ?customer .
            ?customer a <{concept_class(snapshot, "customer")}> .
            ?orderRow <{column_property(snapshot, CHILD, "order_id")}> ?id ;
                <{mention_property(snapshot, order)}> ?order .
            ?customerRow <{mention_property(snapshot, parent)}> ?customer ;
                <{column_property(snapshot, PARENT, "name")}> ?name .
        }} ORDER BY ?id
    """
    actual = [tuple(value.toPython() for value in row) for row in graph.query(query)]
    assert actual == expected == [("o1", "Alice"), ("o2", "Bob")]
    if composite:
        reference = next(binding for binding in bindings if binding.table == CHILD)
        assert reference.columns == ["customer_tenant", "customer_id"]
        assert reference.identity_scope == parent.identity_scope


def test_a_reference_inherits_its_parents_explicitly_approved_scope():
    snapshot = reference_snapshot()
    snapshot.identity_scopes = {binding_key("customer", PARENT, ["id"]): "approved-customer-issuer"}
    bindings = customer_bindings(derive_concepts(snapshot))
    assert {binding.identity_scope for binding in bindings} == {"approved-customer-issuer"}


def test_an_explicit_reference_scope_is_not_replaced_by_inferred_parent_scope():
    snapshot = reference_snapshot()
    snapshot.identity_scopes = {
        binding_key("customer", PARENT, ["id"]): "parent-issuer",
        binding_key("customer", CHILD, ["customer_id"]): "reviewed-separate-reference",
    }
    scopes = {
        binding.table: binding.identity_scope
        for binding in customer_bindings(derive_concepts(snapshot))
    }
    assert scopes == {PARENT: "parent-issuer", CHILD: "reviewed-separate-reference"}


@pytest.mark.parametrize(
    "unsafe",
    [
        "nonunique_parent",
        "unknown_parent_uniqueness",
        "unmeasured",
        "no_matches",
        "filtered_parent",
        "other_source",
        "type",
    ],
)
def test_unsafe_join_evidence_cannot_grant_a_parent_identity_scope(unsafe):
    snapshot = reference_snapshot()
    join = snapshot.joins[0]
    if unsafe == "nonunique_parent":
        join.parent_unique = False
    elif unsafe == "unknown_parent_uniqueness":
        join.parent_unique = None
    elif unsafe == "unmeasured":
        join.coverage = None
    elif unsafe == "no_matches":
        join.coverage = 0
    elif unsafe == "filtered_parent":
        join.parent_conditions = [("name", "Alice")]
    elif unsafe == "other_source":
        snapshot.tables[1].source_id = "another-warehouse"
    elif unsafe == "type":
        snapshot.tables[1].columns[1].type = "bigint"
    bindings = customer_bindings(derive_concepts(snapshot))
    parent = next(binding for binding in bindings if binding.table == PARENT)
    references = [binding for binding in bindings if binding.table == CHILD]
    assert all(binding.identity_scope != parent.identity_scope for binding in references)


@pytest.mark.parametrize("coverage", [float("nan"), float("inf"), float("-inf"), -0.1, 1.01])
def test_nonfinite_or_out_of_range_coverage_is_not_verified_reference_evidence(coverage):
    snapshot = reference_snapshot()
    snapshot.joins[0].coverage = coverage
    bindings = customer_bindings(derive_concepts(snapshot))
    parent = next(binding for binding in bindings if binding.table == PARENT)
    references = [binding for binding in bindings if binding.table == CHILD]
    assert references
    assert all(binding.identity_scope != parent.identity_scope for binding in references)


@pytest.mark.parametrize("parent_type,child_type", [("string", "varchar"), ("bigint", "integer")])
def test_compatible_lexical_key_types_can_inherit_the_verified_parent_scope(
    parent_type, child_type
):
    snapshot = reference_snapshot()
    snapshot.tables[0].columns[0].type = parent_type
    snapshot.tables[1].columns[1].type = child_type
    bindings = customer_bindings(derive_concepts(snapshot))
    assert len(bindings) == 2
    assert len({binding.identity_scope for binding in bindings}) == 1


@pytest.mark.parametrize(
    "pairs",
    [
        [("customer_id", "id")],
        [("customer_id", "id"), ("customer_tenant", "tenant"), ("order_id", "id")],
        [("customer_id", "id"), ("customer_id", "tenant")],
    ],
)
def test_incomplete_or_duplicate_composite_keys_cannot_share_a_parent_scope(pairs):
    snapshot = reference_snapshot(composite=True)
    snapshot.joins[0].pairs = pairs
    bindings = customer_bindings(derive_concepts(snapshot))
    parent = next(binding for binding in bindings if binding.table == PARENT)
    assert all(
        binding.identity_scope != parent.identity_scope
        for binding in bindings
        if binding.table == CHILD
    )


def test_competing_parent_issuers_are_not_selected_by_higher_join_coverage():
    snapshot = reference_snapshot()
    other = snapshot.tables[0].model_copy(
        update={"id": OTHER_PARENT, "name": "independent_customers"}
    )
    snapshot.tables.append(other)
    snapshot.concepts[0].identifiers.append(f"{OTHER_PARENT}.id")
    snapshot.joins.append(
        snapshot.joins[0].model_copy(
            update={
                "id": "orders-independent-customer",
                "parent_table": OTHER_PARENT,
                "coverage": 0.8,
            }
        )
    )
    bindings = customer_bindings(derive_concepts(snapshot))
    parent_scopes = {binding.identity_scope for binding in bindings if binding.identity}
    assert len(parent_scopes) == 2
    assert all(
        binding.identity_scope not in parent_scopes
        for binding in bindings
        if binding.table == CHILD
    )
    assert all(not binding.aligned for binding in bindings if binding.table == CHILD)


def test_reversed_target_key_order_is_ambiguous_even_when_parents_share_an_approved_scope():
    snapshot = reference_snapshot(composite=True)
    snapshot.tables.append(
        snapshot.tables[0].model_copy(
            update={
                "id": OTHER_PARENT,
                "name": "another_customers",
                "key_columns": ["id", "tenant"],
            }
        )
    )
    snapshot.concepts[0].identifiers.extend([f"{OTHER_PARENT}.tenant", f"{OTHER_PARENT}.id"])
    snapshot.joins.append(
        snapshot.joins[0].model_copy(
            update={"id": "orders-another-customer", "parent_table": OTHER_PARENT}
        )
    )
    snapshot.identity_scopes = {
        binding_key("customer", PARENT, ["tenant", "id"]): "reviewed-issuer",
        binding_key("customer", OTHER_PARENT, ["id", "tenant"]): "reviewed-issuer",
    }
    bindings = customer_bindings(derive_concepts(snapshot))
    references = [binding for binding in bindings if binding.table == CHILD]
    assert references and all(not binding.aligned for binding in references)


def test_equivalent_targets_with_reviewed_shared_scope_are_an_unambiguous_reference():
    snapshot = reference_snapshot()
    snapshot.tables.append(
        snapshot.tables[0].model_copy(update={"id": OTHER_PARENT, "name": "another_customers"})
    )
    snapshot.concepts[0].identifiers.append(f"{OTHER_PARENT}.id")
    snapshot.joins.append(
        snapshot.joins[0].model_copy(
            update={"id": "orders-another-customer", "parent_table": OTHER_PARENT}
        )
    )
    snapshot.identity_scopes = {
        binding_key("customer", table, ["id"]): "reviewed-issuer"
        for table in (PARENT, OTHER_PARENT)
    }
    references = [
        binding
        for binding in customer_bindings(derive_concepts(snapshot))
        if binding.table == CHILD
    ]
    assert len(references) == 1
    assert references[0].aligned and references[0].identity_scope == "reviewed-issuer"


def test_two_identity_tables_stay_independent_even_with_a_measured_join_and_equal_keys():
    snapshot = reference_snapshot()
    snapshot.tables[1].key_columns = ["customer_id"]
    snapshot.concepts = [snapshot.concepts[0]]
    derived = derive_concepts(snapshot)
    bindings = customer_bindings(derived)
    assert len(bindings) == 2 and all(binding.identity for binding in bindings)
    assert (
        len(
            {
                entity_iri("p", "customer", ["42"], scope=binding.identity_scope)
                for binding in bindings
            }
        )
        == 2
    )


def test_a_claim_without_a_measured_join_keeps_its_independent_reference_scope():
    snapshot = reference_snapshot()
    snapshot.joins = []
    bindings = customer_bindings(derive_concepts(snapshot))
    assert len({binding.identity_scope for binding in bindings}) == 2
