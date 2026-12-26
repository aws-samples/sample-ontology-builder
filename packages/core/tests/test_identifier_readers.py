from datetime import UTC, datetime

import pytest
from rdflib import Literal

from core.documents.lookup import lookups
from core.documents.model import DocumentEntity, Evidence
from core.documents.resolve import instance_names, link
from core.knowledge.concepts import derive_concepts, entity_iri
from core.knowledge.identifiers import binding_key, segment, unsegment, written_ids
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import mapping_format
from core.knowledge.rdf import (
    KN,
    RR,
    column_property,
    concept_class,
    mapping_graph,
    ontology_graph,
    table_class,
)
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible


def scoped_snapshot():
    tables = [
        TableKnowledge(
            id="table_" + char * 32,
            source_id=source,
            source_name=source.upper(),
            database="public",
            name="users",
            columns=[ColumnKnowledge(name="id", type="string", values=["42"])],
            key_columns=["id"],
            key_verified=True,
        )
        for char, source in [("a", "crm"), ("b", "erp")]
    ]
    return derive_concepts(
        KnowledgeSnapshot(
            project_id="p",
            version=2,
            created_at=datetime.now(UTC),
            analysis_runs=[],
            schema_version=3,
            identifier_format="scoped-v1",
            identifier_manifest="manifest",
            tables=tables,
            joins=[],
            code_domains=[],
            metrics=[],
            table_aliases={"public.users": tables[0].id},
            concepts=[
                Concept(
                    name="customer",
                    label="Customer",
                    identifiers=[f"{table.id}.id" for table in tables],
                )
            ],
        )
    )


def test_a_written_name_is_the_table_that_alone_has_it():
    """Of two that differ by their letters' size, the one written so."""
    crm, erp = scoped_snapshot().tables
    named = {"Users": crm, "users": erp, "Orders": crm, "LINES": erp}
    tables = [
        t.model_copy(update={"id": f"table_{n}" + "0" * 31, "name": name})
        for n, (name, t) in enumerate(named.items())
    ]
    ids = {t.name: t.id for t in tables}
    known = scoped_snapshot().model_copy(update={"tables": tables, "table_aliases": {}})
    found = written_ids(known)
    for before in ("", "public."):
        assert {n: found.get(before + n) for n in named} == ids
        assert found[f"{before}orders"] == ids["Orders"]
        assert found[f"{before}lines"] == ids["LINES"]
    assert "public.Lines" not in found and "crm.users" not in found
    # What a table was called before is that table, whatever else has the name now.
    known.table_aliases = {"public.old": ids["users"], "public.Orders": ids["LINES"]}
    found = written_ids(known)
    assert (found["public.old"], found["public.Orders"]) == (ids["users"], ids["LINES"])
    # Of two sources' tables of one name, neither.
    assert (
        not {"users", "public.users"}
        & written_ids(scoped_snapshot().model_copy(update={"table_aliases": {}})).keys()
    )


@pytest.mark.parametrize("name", ["a.b__c", "a__b.c", "/", "%2F", "한글", "", "00", "A B"])
def test_segment_is_canonical_and_reversible(name):
    assert unsegment(segment(name)) == name
    assert segment("a.b__c") != segment("a__b.c")
    assert segment("/") != segment("%2F")


def test_independent_equal_keys_never_resolve_to_the_same_instance_or_document_match():
    snapshot = scoped_snapshot()
    a, b = snapshot.concepts[0].bindings
    assert a.identity_scope != b.identity_scope
    entities = {
        entity_iri("p", "customer", ["42"], scope=binding.identity_scope) for binding in (a, b)
    }
    doc = DocumentEntity(
        id="e",
        name="42",
        concept="customer",
        mentions=[Evidence(segment=0, quote="42", start=0, end=2)],
    )
    result = link(doc, "p", instance_names(snapshot))
    assert result.by == "document" and set(result.candidates) == entities
    assert {lookup.identity_scope for lookup in lookups(snapshot, [doc])} == {
        a.identity_scope,
        b.identity_scope,
    }
    templates = set(mapping_graph(snapshot).objects(None, RR.template))
    for binding in (a, b):
        assert (
            Literal(
                entity_iri("p", "customer", ["{id}"], scope=binding.identity_scope).replace(
                    "%7Bid%7D",
                    "{id}",
                )
            )
            in templates
        )
    assert mapping_format(snapshot) == 5


def test_only_explicit_scope_correspondence_combines_independent_keys():
    snapshot = scoped_snapshot()
    scoped = snapshot.model_copy(
        update={
            "identity_scopes": {
                binding_key("customer", table.id, ["id"]): "approved-customer-key"
                for table in snapshot.tables
            }
        }
    )
    bindings = derive_concepts(scoped).concepts[0].bindings
    assert {binding.identity_scope for binding in bindings} == {"approved-customer-key"}
    assert entity_iri("p", "customer", ["0", "42"], scope="s") != entity_iri(
        "p",
        "customer",
        ["42", "0"],
        scope="s",
    )
    assert entity_iri("p", "customer", ["042"], scope="s") != entity_iri(
        "p",
        "customer",
        ["42"],
        scope="s",
    )


def test_rdf_names_are_versioned_without_reinterpreting_historical_iris():
    scoped = scoped_snapshot()
    legacy = scoped.model_copy(update={"identifier_format": "legacy"})
    assert str(table_class(legacy, "a.b__c")) == str(table_class(legacy, "a__b.c"))
    assert table_class(scoped, "a.b__c") != table_class(scoped, "a__b.c")
    assert column_property(scoped, "a.b__c", "x") != column_property(scoped, "a__b.c", "x")
    assert table_class(scoped, "a.b__c") != table_class(legacy, "a.b__c")
    assert entity_iri("p", "customer", ["42"]) == "urn:knoria:p:entity/customer/42"
    assert mapping_format(legacy) == 4


def test_scoped_rdf_distinguishes_internal_identity_physical_location_and_key_issuer():
    snapshot = scoped_snapshot()
    graph = ontology_graph(snapshot)
    for table in snapshot.tables:
        node = table_class(snapshot, table.id)
        assert (node, KN.tableId, Literal(table.id)) in graph
        assert (node, KN.physicalTable, Literal("public.users")) in graph
        assert (node, KN.sourceId, Literal(table.source_id)) in graph
    concept = concept_class(snapshot, "customer")
    assert graph.value(concept, KN.keySize) is None
    bindings = list(graph.objects(concept, KN.appearsIn))
    assert len({str(graph.value(binding, KN.identityScope)) for binding in bindings}) == 2


def test_sql_uses_physical_descriptors_but_permissions_and_reads_use_internal_ids():
    snapshot = scoped_snapshot()
    a, b = snapshot.tables
    sql = 'SELECT id FROM "public"."users"'
    old_permission = DataScope(tables=frozenset({"public.users"}))
    assert guard_sql(sql, source_columns(snapshot, "crm"), old_permission) == {a.id}
    with pytest.raises(Refused):
        guard_sql(sql, source_columns(snapshot, "erp"), old_permission)
    with pytest.raises(Refused):
        guard_sql(sql, source_columns(snapshot))  # no source to disambiguate physical names
    assert [table.id for table in visible(snapshot, old_permission).tables] == [a.id]
    with pytest.raises(Refused):
        guard_sql(
            sql,
            source_columns(snapshot, "crm"),
            DataScope(
                denied_columns=frozenset({"public.users.id"}),
            ),
        )
    assert guard_sql(sql, source_columns(snapshot, "erp")) == {b.id}


def test_compiled_query_runs_on_physical_table_when_another_source_has_the_same_name():
    import duckdb

    from core.query.plan import compile_plan
    from core.query.spec import Measure, QuerySpec

    snapshot = scoped_snapshot()
    a = snapshot.tables[0]
    compiled = compile_plan(
        snapshot,
        QuerySpec(
            answerable=True,
            measures=[
                Measure(table=a.id, aggregation="count_distinct", column="id", label="Customers"),
            ],
        ),
        today_is=snapshot.created_at.date(),
    )
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA public")
        db.execute("CREATE TABLE public.users (id VARCHAR)")
        db.execute("INSERT INTO public.users VALUES ('42'), ('43'), ('43')")
        rows = db.execute(compiled.sql).fetchall()
    assert rows[0][0] == 2


def test_scoped_read_never_falls_back_to_an_unscoped_binding():
    from core.knowledge.identifiers import validate_read

    snapshot = scoped_snapshot()
    snapshot.concepts[0].bindings[0].identity_scope = ""
    with pytest.raises(ValueError, match="identity scope"):
        validate_read(snapshot)


def test_internal_table_references_preserve_column_paths_and_old_references_still_parse():
    from core.knowledge.identifiers import column_parts
    from core.query.spec import ColumnRef

    table = "table_" + "a" * 32
    assert column_parts(f"{table}.payload.customer_id") == (table, "payload.customer_id")
    assert ColumnRef.model_validate(f"{table}.id") == ColumnRef(table=table, column="id")
    assert ColumnRef.model_validate(f"{table}.payload.id").column == "payload.id"
    assert ColumnRef.model_validate("db.users.id") == ColumnRef(table="db.users", column="id")


def test_answer_provenance_retains_internal_ids_and_the_chosen_source():
    from core.query.read import answer_read

    snapshot = scoped_snapshot()
    sql = "SELECT CAST(COUNT(DISTINCT id) AS DOUBLE) / COUNT(*) AS share FROM public.users"
    read = answer_read(snapshot, sql, [], source_id="crm")
    assert read is not None and {table.id for table in read.tables} == {snapshot.tables[0].id}
    assert read.ratios[0].numerator.column == f"{snapshot.tables[0].id}.id"
    assert read.ratios[0].denominator.tables[0].id == snapshot.tables[0].id


def test_old_source_context_is_located_without_rewriting_its_revision_or_crossing_sources():
    from core.source_context.model import BoundContext, Dataset
    from core.source_context.project import located_context

    snapshot = scoped_snapshot()
    old = BoundContext(
        source_id="crm",
        catalog_key="catalog",
        materials=[],
        collections=[],
        bindings=[],
        datasets=[
            Dataset(id="d", source_id="crm", root_table="public.users", tables=["public.users"])
        ],
    )
    original = old.digest()
    located = located_context(snapshot, old)
    assert located.datasets[0].root_table == snapshot.tables[0].id
    assert old.digest() == original and old.datasets[0].root_table == "public.users"
    other = old.model_copy(update={"source_id": "erp"})
    assert located_context(snapshot, other).datasets[0].root_table == "public.users"
    other = other.model_copy(
        update={
            "datasets": [
                other.datasets[0].model_copy(update={"source_id": "erp"}),
            ]
        }
    )
    assert located_context(snapshot, other).datasets[0].root_table == snapshot.tables[1].id


def test_saved_spec_resolves_only_declared_aliases_and_preserves_literal_values():
    from core.knowledge.identifiers import canonical_tables
    from core.query.plan import compile_plan
    from core.query.spec import Condition, Measure, QuerySpec

    snapshot = scoped_snapshot()
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="public.users", aggregation="count_distinct", column="id", label="Customers"
            ),
        ],
        filters=[Condition(table="public.users", column="id", op="=", value="public.users")],
    )
    canonical = canonical_tables(spec, snapshot.table_aliases)
    assert canonical.measures[0].table == snapshot.tables[0].id
    assert canonical.filters[0].value == "public.users"
    assert spec.measures[0].table == "public.users"
    compiled = compile_plan(snapshot, spec, today_is=snapshot.created_at.date())
    assert compiled.base_table == snapshot.tables[0].id


def test_dotted_column_denials_survive_migration_and_repeated_scope_translation():
    snapshot = scoped_snapshot()
    table = snapshot.tables[0]
    table.columns.append(ColumnKnowledge(name="payload.id", type="string"))
    scope = DataScope(denied_columns=frozenset({"public.users.payload.id"}))
    translated = scope.translated(snapshot.table_aliases)
    assert translated.denied_in(table.id) == {"payload.id"}
    assert translated.translated(snapshot.table_aliases) == translated
    with pytest.raises(Refused):
        guard_sql('SELECT "payload.id" FROM public.users', source_columns(snapshot, "crm"), scope)
    assert all(column.name != "payload.id" for column in visible(snapshot, scope).tables[0].columns)


def test_ambiguous_legacy_denial_prefixes_never_grant_either_column():
    scope = DataScope(denied_columns=frozenset({"db.a.b.id"}))
    translated = scope.translated({"db.a": "table_" + "a" * 32, "db.a.b": "table_" + "b" * 32})
    assert translated.denied_in("table_" + "a" * 32) == {"b.id"}
    assert translated.denied_in("table_" + "b" * 32) == {"id"}


def test_a_fresh_model_cannot_use_an_old_alias_to_choose_the_wrong_same_named_source():
    from core.query.intent import IntentError, system_for, to_spec, tool_spec

    snapshot = scoped_snapshot()
    legacy_tool = tool_spec()

    class Model:
        def converse(self, **kwargs):
            return {
                "usage": {},
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": True,
                                        "measures": [
                                            {
                                                "table": "public.users",
                                                "aggregation": "count_distinct",
                                                "column": "id",
                                                "label": "Customers",
                                            }
                                        ],
                                    }
                                }
                            }
                        ]
                    }
                },
            }

    with pytest.raises(IntentError, match="카탈로그"):
        to_spec("Customers", snapshot, Model(), "fake", snapshot.created_at.date())
    assert "TABLE IDENTIFIERS" in system_for(snapshot)
    schema = tool_spec(snapshot)["toolSpec"]["inputSchema"]["json"]
    assert "catalog table id" in schema["$defs"]["Measure"]["properties"]["table"]["description"]
    legacy = snapshot.model_copy(update={"identifier_format": "legacy"})
    assert "TABLE IDENTIFIERS" not in system_for(legacy)
    assert tool_spec(legacy) == tool_spec()
    assert tool_spec() == legacy_tool
