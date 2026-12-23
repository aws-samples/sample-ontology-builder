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

from core.knowledge.assemble import assemble
from core.knowledge.model import MetricKnowledge
from core.query.spec import Dimension, Measure, QuerySpec
from core.sources.catalog import Catalog, Column, Table

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_query_semantics import compiled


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


@pytest.mark.parametrize(
    "extension, rows",
    [("user_ext", 4000), ("biz_flags", 4000), ("biz_flags", 1_200_000)],
    ids=["named as an extension", "named for nothing", "larger than a measured sample"],
)
@pytest.mark.parametrize("step", [1, 37], ids=["issued without gaps", "sparse"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_a_subjects_id_held_by_its_events_is_joined_to_its_issuer(text_keys, step, extension, rows):
    # A guid unique in its issuer and its 1:1 extension, repeated in the events about it:
    # the events join both, and the two are one subject's rows whatever their names.
    found, _ = linkbench.subjects(text_keys=text_keys, step=step, extension=extension, rows=rows)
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
    sql = compiled(snapshot, spec).sql
    assert '"l_orderkey" = ' in sql and '"o_custkey" = ' in sql
    assert '"l_partkey" = t1."c_custkey"' not in sql


@pytest.mark.parametrize("extension", [False, True], ids=["code tables", "with an extension"])
@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_code_tables_numbered_alike_are_not_one_another_and_an_extension_is(text_keys, extension):
    # status and grade both number 1 to 5: two lists, not one; customer_detail extends
    # customer by its name, and holds its every key.
    found, _ = linkbench.code_tables(text_keys=text_keys, extension=extension)
    assert found["precision"] >= 0.95, found["false"]
    assert found["recall"] >= 0.95, found["missed"]


@pytest.mark.parametrize("text_keys", [True, False], ids=["text keys", "integer keys"])
def test_a_day_of_events_naming_a_huge_issuers_id_is_joined_to_it(text_keys):
    # 300 logins name 1.2M users' guids: the users' hash sketch (about 150 of them) holds
    # none of the day's, too thin to tell, so the day's own guids are looked up in the
    # users' column (their names point at it) and the measurement decides. It was the
    # known limit recorded here at recall 0.
    found, _ = linkbench.one_day_of_events(text_keys=text_keys)
    assert found["recall"] == 1.0, found["missed"]
    assert found["joins"] == [("logins", "users")]
    assert found["precision"] == 1.0, found["false"]


@pytest.mark.parametrize(
    "written",
    [
        [("orders", "o_custkey", "_", 20), ("lineitem", "l_suppkey", "-", 50)],
        [("orders", "o_custkey", "N/A", 20), ("lineitem", "l_suppkey", "null", 50)],
        [("orders", "o_custkey", "N/A", 8), ("customer", "c_nationkey", "none", 8)],
        [("customer", "c_nationkey", "none", 30), ("lineitem", "l_suppkey", "*", 50)],
    ],
    ids=["symbols", "words", "words on an eighth of the rows", "a word and another symbol"],
)
@pytest.mark.parametrize("letters", [False, True], ids=["numbers", "letters and numbers"])
def test_unknown_markers_remain_raw_values_in_final_measurement(written, letters):
    # Discovery may down-rank unusual symbols or words. Final measurement must
    # retain their raw equality behavior, separately from their unknown meaning.
    from core.analysis.link import discover

    def joins(placeholders):
        db = duckdb.connect()
        db.execute("SET threads=1")
        linkbench.generate(db, text_keys=True)
        if letters:
            keyed = db.execute(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'tpch' AND column_name LIKE '%key'"
            ).fetchall()
            for table, column in keyed:
                db.execute(f"UPDATE tpch.{table} SET {column} = 'K-' || {column}")
        for i, (table, column, value, every) in enumerate(placeholders):
            written_as = "NULL" if value is None else f"'{value}'"
            db.execute(
                f"UPDATE tpch.{table} SET {column} = {written_as} "
                f"WHERE hash(rowid, {i}) % {every} = 0"
            )
        result = discover(linkbench.profiles(db), {}, linkbench.querier(db))
        return sorted(
            (
                r.child_table,
                r.parent_table,
                str(r.pairs),
                r.status,
                r.cardinality,
                r.inner_safe,
                r.measurement.child_null_key_rows if r.measurement else None,
                r.measurement.parent_duplicate_keys if r.measurement else None,
            )
            for r in result.relationships
        )

    found = joins(written)
    # Discovery may ignore these shapes, but final measurement distinguishes them
    # from SQL NULL. Meaning never silently changes the executed comparison.
    nulls = {row[:3]: row for row in joins([(t, c, None, every) for t, c, _, every in written])}
    compared = [(row, nulls[row[:3]]) for row in found if row[:3] in nulls and row[6] is not None]
    assert compared
    assert all(raw[6] <= empty[6] for raw, empty in compared)
    assert any(raw[6] < empty[6] for raw, empty in compared)


def test_the_link_stage_logs_what_it_worked_on_and_how_long_each_stage_took(caplog):
    import json

    from core.analysis import link

    db = duckdb.connect()
    linkbench.generate(db, text_keys=False)
    caplog.set_level("INFO", logger="core.analysis.link")

    result = link.discover(linkbench.profiles(db), {}, linkbench.querier(db))

    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("link.")]
    *stages, line = said
    found = json.loads(line.removeprefix("link.candidates "))
    assert found["tables"] == 8 and found["columns"] > 0
    assert found["measured"] + found["regrouped"] + found["again"] >= len(result.relationships)
    order = [
        *("sketch", "lookup", "roles", "candidates", "dictionary"),
        *("suggested", "fanout", "align"),
    ]
    assert set(found["ms"]) == set(order)
    # Each stage said as it ends, in order, with its time and what it worked on: a link cut
    # off says how far it came.
    laps = [json.loads(s.removeprefix("link.stage ")) for s in stages]
    assert [s["stage"] for s in laps] == order
    assert all(s["ms"] == found["ms"][s["stage"]] for s in laps)
    assert laps[0]["columns"] == found["columns"]
    assert laps[-1]["relationships"] >= len(result.relationships)
