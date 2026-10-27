"""A column a re-analysis counts and finds repeating is not held unique from the version
before (review f8e882776 No 1): a hash list once holding three hashes, now one of them
twice, its columns and row count unchanged. Held, its distinct count folded into the
count of the rows and answered 3 for 2. Synthetic DuckDB tables only."""

import sys
import threading
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import _ran, column, loaded, snapshot, table, to_duckdb

from core.analysis.athena import QueryResult
from core.knowledge.concepts import derive_concepts
from core.knowledge.counted import counts_rows, one_per_row
from core.knowledge.edit import replay
from core.knowledge.merge import replace_source
from core.knowledge.model import Concept, MetricKnowledge
from core.knowledge.namesakes import fold_published
from core.knowledge.verify import verify_changed, verify_identities, verify_keys, verify_metrics
from core.query.answer import answer
from core.query.spec import Measure, QuerySpec

TABLE = "d.hashes"
RECORDS = MetricKnowledge(
    id=f"{TABLE}.records",
    name="records",
    label="해시 기록 수",
    table=TABLE,
    aggregation="count",
    target_column=None,
    time_column=None,
)
HASHES = MetricKnowledge(
    id=f"{TABLE}.distinct_hashes",
    name="distinct_hashes",
    label="서로 다른 해시 수",
    table=TABLE,
    aggregation="count_distinct",
    target_column="value",
    time_column=None,
)


def hashes(rows):
    return table(
        TABLE,
        [
            column("_record_id", "string", "identifier"),
            column("_parent_id", "string", "identifier"),
            column("value", "string", "identifier"),
        ],
        role="dimension",
        rows=rows,
        key_columns=["_record_id"],
        grain_columns=["_record_id"],
        key_verified=True,
    )


def measured(values, metrics):
    known = snapshot([hashes(len(values))], metrics=metrics).model_copy(
        update={"concepts": [Concept(name="hash", label="해시", identifiers=[f"{TABLE}.value"])]}
    )
    db = loaded(known, {TABLE: [(f"r{i}", f"p{i}", v) for i, v in enumerate(values)]})
    lock = threading.Lock()

    def query(sql):
        with lock:
            if sql.startswith("EXPLAIN "):
                db.execute("EXPLAIN " + to_duckdb(sql[8:])).fetchall()
                return QueryResult([], [], 0)
            rows = [[None if v is None else str(v) for v in r] for r in _ran(db, sql)]
        return QueryResult([], rows, 0)

    known = verify_metrics(verify_identities(verify_keys(known, query), query), query)
    return derive_concepts(known), db, query


def published_over(values):
    """The knowledge a re-analysis of `values` publishes over one of three unique hashes,
    as the publish makes it (merge, fold, replay, verify_changed), and its database."""
    active, old, _ = measured(["h1", "h2", "h3"], [RECORDS])
    old.close()
    assert active.table(TABLE).unique_sets == [["value"]]
    fresh, db, query = measured(values, [RECORDS, HASHES])
    fresh = fresh.model_copy(update={"version": 2})
    merged = fold_published(replace_source(active, fresh, "s"), [TABLE])
    published, skipped = replay(merged)
    assert skipped == []
    published = verify_changed(published, fresh, query, lambda *_: True)
    return fresh, derive_concepts(published), db


def asked(known, db):
    chosen = next((m for m in known.metrics if m.id == HASHES.id), None) or next(
        m for m in known.metrics if HASHES.label in m.synonyms
    )
    spec = QuerySpec(answerable=True, measures=[Measure(metric=chosen.id, label=HASHES.label)])

    def run_sql(_, sql, *rest):
        rows = [[None if v is None else str(v) for v in r] for r in _ran(db, sql)]
        return QueryResult(["hash_count"], rows, 0)

    got = answer(
        "서로 다른 해시는 몇 개야?",
        known,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="fake",
        run_sql=run_sql,
        today=date(2026, 10, 27),
    )
    assert got.status == "answered"
    return got.rows


def test_the_reanalysis_counts_the_repeating_value():
    fresh, db, _ = measured(["h1", "h1", "h2"], [RECORDS, HASHES])
    db.close()
    hashes_now = fresh.table(TABLE)
    assert hashes_now.unique_sets == []
    assert hashes_now.counted_not_unique == [["value"]]


def test_a_value_counted_repeating_is_not_held_unique_nor_its_count_one_of_rows():
    fresh, published, db = published_over(["h1", "h1", "h2"])
    try:
        now = published.table(TABLE)
        assert now.unique_sets == []
        assert {m.id for m in published.metrics} == {RECORDS.id, HASHES.id}
        [records] = [m for m in published.metrics if m.id == RECORDS.id]
        assert HASHES.label not in records.synonyms
        assert asked(fresh, db) == asked(published, db) == [["2"]]
    finally:
        db.close()


def test_a_value_still_unique_is_one_figure_with_the_rows():
    _, published, db = published_over(["h1", "h2", "h3"])
    try:
        assert published.table(TABLE).unique_sets == [["value"]]
        [records] = [m for m in published.metrics if m.id == RECORDS.id]
        assert HASHES.label in records.synonyms
        assert asked(published, db) == [["3"]]
    finally:
        db.close()


@pytest.mark.parametrize("values", [[], ["h1", None, "h2"]])
def test_no_row_is_no_verdict_and_a_missing_value_is_not_one_a_row(values):
    fresh, db, _ = measured(values, [RECORDS, HASHES])
    db.close()
    counted = fresh.table(TABLE)
    assert counted.unique_sets == []
    assert counted.counted_not_unique == ([] if not values else [["value"]])


def test_a_count_of_a_column_counted_repeating_is_no_count_of_rows_whatever_is_held():
    """However a unique set came to be held (a person's edit, an older merge), the
    newest count of the column says it is not one a row."""
    held = hashes(3).model_copy(
        update={"unique_sets": [["value"]], "counted_not_unique": [["value"]]}
    )
    assert "value" not in one_per_row(held)
    assert not counts_rows(held, HASHES)
    assert counts_rows(held.model_copy(update={"counted_not_unique": []}), HASHES)
