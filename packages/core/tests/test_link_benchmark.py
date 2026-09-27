"""Join discovery measured on a TPC-H shaped schema (linkbench): a gate on its precision.

Dense surrogate keys hold each other's values; a join found by containment alone among
them is a guess. Every join the stage publishes is one of the schema's foreign keys (or
implied by one), with keys written as integers or as text.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from knoria_core.knowledge.assemble import assemble
from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.compiler import compile_spec
from knoria_core.query.spec import Dimension, Measure, QuerySpec
from knoria_core.sources.catalog import Catalog, Column, Table

sys.path.insert(0, str(Path(__file__).parent))
import linkbench


def _dbgen_available() -> bool:
    try:
        duckdb.connect().execute("LOAD tpch")
    except duckdb.Error:
        return False
    return True


SOURCES = [
    "shaped",
    pytest.param(
        "dbgen",
        marks=pytest.mark.skipif(not _dbgen_available(), reason="DuckDB's tpch extension"),
    ),
]


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_every_join_found_is_a_foreign_key_of_the_schema(source, text_keys):
    found, _, _ = linkbench.run(text_keys=text_keys, source=source)
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_keys_whose_names_say_nothing_are_not_joined_by_their_values_alone(text_keys):
    # Every small integer is some table's key: holding one another's values, they are
    # not taken for references (the names were the only other evidence).
    found, _, _ = linkbench.run(text_keys=text_keys, convention="opaque")
    assert found["precision"] >= 0.95, found["false"]


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("convention", ["id", "seq", "no", "role"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_every_join_found_is_a_foreign_key_however_keys_are_named(source, convention, text_keys):
    # Every table's own key of one name (id, seq) is no reference to another's: a
    # reference names its parent before it (customer_seq, buyer_customer_seq), or is
    # named as the parent's key is (customer_no).
    found, _, _ = linkbench.run(text_keys=text_keys, convention=convention, source=source)
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


@pytest.mark.parametrize("seeds", ["common", "per_table"])
@pytest.mark.parametrize("convention", ["tpch", "id", "seq", "no", "role"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_keys_numbered_from_a_seed_are_joined_as_keys_counted_from_one(
    convention, seeds, text_keys
):
    # Where the numbering begins says nothing: an identity seed of 100000, or one per table.
    found, _, _ = linkbench.run(text_keys=text_keys, convention=convention, seeds=seeds)
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


@pytest.mark.parametrize("seeds", ["none", "common", "per_table"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_a_line_number_named_as_the_tables_own_keys_refers_to_no_table(seeds, text_keys):
    # lineitem.seq numbers a line within its order (1 to 7): no customer's or part's seq.
    found, _, _ = linkbench.run(
        text_keys=text_keys, convention="seq", seeds=seeds, line_number="seq"
    )
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


@pytest.mark.parametrize("step", [1, 37], ids=["issued without gaps", "sparse"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_a_subjects_id_held_by_its_events_is_joined_to_its_issuer(text_keys, step):
    # A guid unique in its issuer and its 1:1 extension, repeated in the events about it.
    found, _ = linkbench.subjects(text_keys=text_keys, step=step)
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


def test_revenue_by_customer_reaches_the_customer_through_the_order():
    _, result, profiles = linkbench.run(text_keys=True)
    catalog = Catalog(
        captured_at=datetime.now(UTC),
        databases=["tpch"],
        tables=[
            Table(
                database="tpch",
                name=p.table,
                columns=[Column(name=c.name, type=c.type) for c in p.columns],
            )
            for p in profiles
        ],
    )
    snapshot = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=catalog,
        profiles={f"tpch.{p.table}": p for p in profiles},
        relationships=result.relationships,
        interpretations={},
    )
    revenue = MetricKnowledge(
        id="tpch.lineitem.revenue",
        name="revenue",
        label="매출",
        table="tpch.lineitem",
        aggregation="sum",
        target_column="l_extendedprice",
        time_column=None,
    )
    snapshot = snapshot.model_copy(update={"metrics": [revenue]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric="tpch.lineitem.revenue", label="매출")],
        dimensions=[Dimension(table="tpch.customer", column="c_name", label="고객")],
    )
    sql = compile_spec(snapshot, spec).sql
    assert '"l_orderkey" = ' in sql and '"o_custkey" = ' in sql
    assert '"l_partkey" = t1."c_custkey"' not in sql
