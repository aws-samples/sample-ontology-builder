from datetime import UTC, date, datetime

import duckdb

from core.knowledge.identifiers import canonical_tables
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.alike_tables import _read
from core.query.clock_tables import clock_tables
from core.query.default_filter import with_default_filters
from core.query.plan import compile_plan
from core.query.requested_service import RequestedService, candidate_catalog
from core.query.spec import Dimension, QuerySpec, RecordSource

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def fixture():
    orders = TableKnowledge(
        id="dw.orders",
        source_id="s",
        database="dw",
        name="orders",
        label="Order records",
        role="event",
        columns=[
            ColumnKnowledge(name="order_id", type="string", role="identifier"),
            ColumnKnowledge(name="customer_id", type="string", role="identifier"),
            ColumnKnowledge(name="company_id", type="string", role="code", label="Company"),
        ],
    )
    customers = TableKnowledge(
        id="dw.customers",
        source_id="s",
        database="dw",
        name="customers",
        role="dimension",
        key_columns=["customer_id"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="customer_id", type="string", role="identifier"),
            ColumnKnowledge(name="display_name", type="string", role="attribute"),
        ],
    )
    other = orders.model_copy(
        deep=True, update={"id": "dw.invoices", "name": "invoices", "label": "Invoice records"}
    )
    own = TermKnowledge(
        term="Our company",
        meaning="The selected company",
        source="person",
        added_by="tester",
        added_at=NOW,
        default_filter=True,
        refers=[TermRef(table=orders.id, column="company_id", values=["ours"])],
    )
    services = [
        TermKnowledge(
            term=name,
            meaning=name,
            source="source",
            added_by="tester",
            added_at=NOW,
            refers=[TermRef(table=table)],
        )
        for name, table in [("Orders", orders.id), ("Invoices", other.id)]
    ]
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[orders, customers, other],
        joins=[
            JoinKnowledge(
                id="customer",
                child_table=orders.id,
                parent_table=customers.id,
                pairs=[("customer_id", "customer_id")],
                cardinality="N:1",
                parent_unique=True,
                inner_safe=False,
            )
        ],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=[own, *services],
    )
    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=orders.id),
        dimensions=[Dimension(table=customers.id, column="display_name", label="Customer name")],
    )
    return known, spec


def test_unprojected_orders_population_still_receives_its_own_company_default():
    known, spec = fixture()
    scoped = with_default_filters(known, spec, "List customer names for Orders records")
    assert [(c.table, c.column, c.value) for c in scoped.filters] == [
        ("dw.orders", "company_id", "ours")
    ]
    assert scoped.defaulted == ["Our company"]
    compiled = compile_plan(known, scoped, today_is=date(2026, 11, 1))
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute(
            "CREATE TABLE dw.orders(order_id VARCHAR,customer_id VARCHAR,company_id VARCHAR)"
        )
        db.execute("CREATE TABLE dw.customers(customer_id VARCHAR,display_name VARCHAR)")
        db.execute("INSERT INTO dw.orders VALUES ('o1','c1','ours'),('o2','c2','other')")
        db.execute("INSERT INTO dw.customers VALUES ('c1','Alice'),('c2','Bob')")
        assert db.sql(compiled.sql).fetchall() == [("Alice",)]


def test_clock_and_read_collectors_include_unprojected_record_source_and_canonical_alias():
    known, spec = fixture()
    assert set(_read(known, spec)) == {"dw.orders", "dw.customers"}
    assert set(_read(known, spec, scope_refs=True)) == {"dw.orders", "dw.customers"}
    known = known.model_copy(update={"table_aliases": {"old.orders": "dw.orders"}})
    alias = spec.model_copy(update={"records_from": RecordSource(table="old.orders")})
    assert canonical_tables(alias, known.table_aliases).records_from.table == "dw.orders"
    assert clock_tables(
        known, alias, "List customer names for Orders records", date(2026, 11, 1)
    ) == {"dw.orders", "dw.customers"}


def test_explicit_record_population_cannot_bypass_the_requested_service_gate():
    known, spec = fixture()
    scope = RequestedService(("Orders",), frozenset({"dw.orders"}), frozenset({"dw.invoices"}))
    outside = spec.model_copy(update={"records_from": RecordSource(table="dw.invoices")})
    assert scope.mismatch(known, outside) is not None
    assert scope.mismatch(known, spec) is None
    candidates = candidate_catalog(known, "List customer names for Orders records")
    assert {table.id for table in candidates.tables} == {"dw.orders", "dw.customers"}


def test_confirmed_two_region_records_keep_both_regions_and_company_scope():
    import pytest

    from core.knowledge.labels import table_families
    from core.knowledge.model import FamilyPartition
    from core.query.alike_tables import family_choice
    from core.query.record_source import PopulationUnverified, population_for, verify_population

    columns = [
        ColumnKnowledge(name="id", type="string", role="identifier"),
        ColumnKnowledge(name="company_id", type="string", role="code", label="Company"),
        ColumnKnowledge(name="status", type="string", role="code"),
        ColumnKnowledge(name="model", type="string", role="attribute"),
        ColumnKnowledge(name="category", type="string", role="attribute"),
    ]
    eu = TableKnowledge(
        id="dw.devices_eu",
        source_id="s",
        database="dw",
        name="devices_eu",
        label="Device records",
        role="event",
        key_columns=["id"],
        key_verified=True,
        columns=columns,
    )
    us = eu.model_copy(deep=True, update={"id": "dw.devices_us", "name": "devices_us"})
    members = [table.id for table in table_families([eu, us])[0]]
    own = TermKnowledge(
        term="Our company",
        meaning="Selected company",
        source="person",
        added_by="tester",
        added_at=NOW,
        default_filter=True,
        refers=[
            TermRef(table=table.id, column="company_id", values=["ours"]) for table in [eu, us]
        ],
    )
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[eu, us],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=[own],
        partitioned_families=[
            FamilyPartition(
                members=members,
                key="id",
                held={member: 30 for member in members},
                shared=0,
                run="approved",
            )
        ],
    )
    fresh = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=eu.id),
        dimensions=[
            Dimension(table=eu.id, column="id", label="ID"),
            Dimension(table=eu.id, column="status", label="Status"),
        ],
    )
    selected, asking = family_choice(known, fresh, "List device records")
    assert asking is None and selected.combined == [eu.id]
    scoped = with_default_filters(known, selected, "List device records")
    assert scoped.defaulted == ["Our company"]
    compiled = compile_plan(known, scoped, today_is=date(2026, 11, 1))
    population = population_for(known, scoped)
    assert set(population.tables) == {eu.id, us.id}
    assert clock_tables(known, scoped, "List device records", date(2026, 11, 1)) == {eu.id, us.id}
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        for region in ["eu", "us"]:
            db.execute(
                f"CREATE TABLE dw.devices_{region}(id VARCHAR,company_id VARCHAR,"
                "status VARCHAR,model VARCHAR,category VARCHAR)"
            )
            db.execute(
                f"INSERT INTO dw.devices_{region} VALUES ('{region}-own','ours','ACTIVE','m','c'),"
                f"('{region}-other','other','ACTIVE','m','c')"
            )
        assert {row[0] for row in db.sql(compiled.sql).fetchall()} == {"eu-own", "us-own"}
    all_regions = (
        "SELECT id,status FROM dw.devices_eu WHERE company_id='ours' UNION ALL "
        "SELECT id,status FROM dw.devices_us WHERE company_id='ours'"
    )
    verify_population(known, all_regions, population.anchor, population.tables)
    with pytest.raises(PopulationUnverified):
        verify_population(
            known,
            "SELECT id,status FROM dw.devices_eu WHERE company_id='ours'",
            population.anchor,
            population.tables,
        )
    with pytest.raises(PopulationUnverified):
        verify_population(
            known, all_regions.replace("UNION ALL", "UNION"), population.anchor, population.tables
        )


def test_only_the_record_family_is_combined_when_regional_parents_have_their_own_family():
    from core.knowledge.model import FamilyPartition
    from core.query.alike_tables import family_choice
    from core.query.partitioned_scope import primary_tables

    roots = ["dw.ledger_eu", "dw.ledger_us"]
    parents = ["dw.company_eu", "dw.company_us"]
    tables = []
    for key in roots:
        tables.append(
            TableKnowledge(
                id=key,
                source_id="s",
                database="dw",
                name=key.split(".")[1],
                role="event",
                key_columns=["record_id"],
                key_verified=True,
                columns=[
                    ColumnKnowledge(
                        name=name,
                        type="string",
                        role="identifier" if name in {"record_id", "company_id"} else "attribute",
                    )
                    for name in ["record_id", "company_id", "device_state", "hardware", "owner"]
                ],
            )
        )
    for key in parents:
        tables.append(
            TableKnowledge(
                id=key,
                source_id="s",
                database="dw",
                name=key.split(".")[1],
                role="dimension",
                key_columns=["company_id"],
                key_verified=True,
                columns=[
                    ColumnKnowledge(
                        name=name,
                        type="string",
                        role="identifier" if name == "company_id" else "attribute",
                    )
                    for name in ["company_id", "company_name", "sector", "country", "tier"]
                ],
            )
        )
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=tables,
        metrics=[],
        concepts=[],
        code_domains=[],
        joins=[
            JoinKnowledge(
                id=str(index),
                child_table=root,
                parent_table=parent,
                pairs=[("company_id", "company_id")],
                cardinality="N:1",
                parent_unique=True,
                inner_safe=False,
            )
            for index, (root, parent) in enumerate(zip(roots, parents, strict=True))
        ],
        partitioned_families=[
            FamilyPartition(
                members=keys,
                key="record_id" if keys == roots else "company_id",
                held={key: 30 for key in keys},
                shared=0,
                run="approved",
            )
            for keys in [roots, parents]
        ],
    )
    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=roots[0]),
        dimensions=[Dimension(table=parents[0], column="company_name", label="Company")],
    )
    assert primary_tables(known, spec) == {roots[0]}
    selected, asking = family_choice(known, spec, "List ledger records with company names")
    assert asking is None and selected.combined == [roots[0]]
    compiled = compile_plan(known, selected, today_is=date(2026, 11, 1))
    assert set(compiled.reads) == set([*roots, *parents])
