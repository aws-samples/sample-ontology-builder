"""A publish joins a column to the table the one beside it is known to name, where a join of two
keys sets the two side by side (core.knowledge.paired_references). The source is a small
company's stores, their shelves and what was put on them, in DuckDB, its whole analysis run but
for the model."""

import sys
from pathlib import Path

import duckdb
import pytest

from application.knowledge.knowledge_store import load_snapshot
from core.analysis.interpret import ColumnMeaning, InterpretationResult, TableInterpretation

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
import linkbench
import test_references_read_at_publish as published
from test_references_read_at_publish import Company

ROLES = {
    "store": {"store_cd": "identifier", "store_nm": "attribute"},
    "shelf": {"shelf_no": "identifier", "store_cd": "code", "width": "attribute"},
    "put": {"put_id": "identifier", "shelf_no": "identifier", "loc": "code"},
}


@pytest.fixture(scope="module")
def stores():
    """Twelve stores of twenty shelves each, a number naming one within its store alone; one put
    in ten is on a shelf no longer listed."""
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.store AS SELECT printf('W%02d', i) store_cd, 'Store ' || i store_nm "
        "FROM range(1, 13) t(i)"
    )
    db.execute(
        "CREATE TABLE tpch.shelf AS SELECT CAST(100 + n * 7 AS BIGINT) shelf_no, "
        "printf('W%02d', i) store_cd, 'w' || (n + i) % 5 width "
        "FROM range(1, 13) t(i), range(1, 31) u(n) WHERE (n + i) % 3 > 0"
    )
    db.execute(
        "CREATE TABLE tpch.put AS SELECT CAST(7000 + i * 3 AS BIGINT) put_id, "
        "CASE WHEN i % 10 = 0 THEN 9999 "
        "ELSE CAST(100 + 7 * CASE WHEN (n + k) % 3 = 0 THEN n % 30 + 1 ELSE n END AS BIGINT) "
        "END shelf_no, printf('W%02d', k) loc "
        "FROM (SELECT i, CAST(1 + hash(i) % 30 AS BIGINT) n, CAST(1 + hash(i * 7) % 12 AS BIGINT) "
        "k FROM range(0, 1200) t(i))"
    )
    return db, linkbench.profiles(db)


def meant(table, profile, relationships, neighbours, *, language="ko", held=()):
    return InterpretationResult(
        database=table.database, table=table.name, status="interpreted",
        interpretation=TableInterpretation(
            label=table.name.title(), description=f"Each {table.name}, one a row.",
            role="event" if table.name == "put" else "dimension",
            grain=f"a {table.name}",
            grain_columns=["shelf_no", "store_cd"] if table.name == "shelf"
            else [table.columns[0].name],
            concepts=[],
            columns=[
                ColumnMeaning(column=c, role=role, label=c.replace("_", " "), description="")
                for c, role in ROLES[table.name].items()
            ],
        ),
    )  # fmt: skip


def test_a_publish_joins_the_column_beside_one_that_names_a_row(stores, monkeypatch):
    monkeypatch.setattr(published, "meant", meant)
    company = Company(stores)
    pipeline, run = company.analysed("first", None)
    pipeline.publish({"project_id": "p", "run_id": run.id})
    version = max(company.knowledge.list("p"), key=lambda v: v.version)
    snapshot = load_snapshot(company.artifacts, version)
    names = {t.id: t.name for t in snapshot.tables}
    joins = {
        (names[j.child_table], tuple(sorted(j.pairs)), names[j.parent_table]): j
        for j in snapshot.joins
    }
    by_shelf = ("put", (("loc", "store_cd"), ("shelf_no", "shelf_no")), "shelf")
    of_store = ("put", (("loc", "store_cd"),), "store")
    assert joins.keys() == {by_shelf, ("shelf", (("store_cd", "store_cd"),), "store"), of_store}
    # Through its shelf nine puts in ten have a store; by its own column every one.
    assert (joins[by_shelf].coverage, joins[of_store].coverage) == (0.9, 1.0)
    assert not joins[of_store].by_reading
    assert snapshot.unconfirmed_pairs == []
