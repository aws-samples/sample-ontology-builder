"""Relationships to one parent key measured in one query, the parent read once: every
measurement as each relationship's own query gives it (the engine, DuckDB, runs both),
fewer queries, and a batch that fails measured again one by one."""

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import linkbench
from test_dense_keys import star, warehouse

from knoria_core.analysis import link
from knoria_core.analysis.athena import QueryFailed


def outcome(result: link.LinkResult) -> dict:
    return {
        (
            r.child_table,
            tuple((p.child, p.parent) for p in r.pairs),
            r.parent_table,
            tuple((c.column, c.value) for c in r.parent_conditions),
        ): (r.status, r.why, r.error, r.measurement)
        for r in result.relationships
    }


def discover(
    db, batch: int, monkeypatch, fail_batches: str = "", sent: list[str] | None = None
) -> tuple[dict, int]:
    monkeypatch.setattr(link, "FANOUT_BATCH", batch)
    answer = linkbench.querier(db)
    sent = [] if sent is None else sent

    def query(sql: str):
        if "c_all AS (" in sql:
            sent.append(sql)
            if fail_batches:
                raise QueryFailed(fail_batches)
        return answer(sql)

    result = link.discover(linkbench.profiles(db), {}, query)
    return outcome(result), len(sent)


def tpch(convention: str, seeds: str):
    db = duckdb.connect()
    linkbench.generate(db, text_keys=False)
    for (table, column), name in linkbench.names(convention).items():
        db.execute(f'ALTER TABLE tpch.{table} RENAME COLUMN {column} TO "{name}"')
    linkbench._seeded(db, linkbench.names(convention), seeds, False)
    return db


CASES = {
    **{
        f"tpch/{c}/{s}": (tpch, c, s)
        for c in ("tpch", "id", "no", "opaque")
        for s in ("none", "per_table")
    },
    **{f"star/{c}": (lambda c: star(12, c)[0], c) for c in ("id", "no", "opaque")},
    **{
        f"pairs/{k}/{c}": (warehouse, k, "bigint", c)
        for k in ("independent", "extension")
        for c in ("id", "no")
    },
}


@pytest.mark.parametrize("case", list(CASES))
def test_a_measurement_in_a_batch_is_the_measurement_of_its_own_query(case, monkeypatch):
    build, *args = CASES[case]

    alone, _ = discover(build(*args), 1, monkeypatch)
    together, batches = discover(build(*args), 16, monkeypatch)

    assert together == alone
    # Parents with more than one child's pair were measured together.
    assert batches > 0 or case.startswith("tpch")


def test_the_parents_repeated_reads_are_one_query_each_as_the_tables_grow(monkeypatch):
    # A star's facts numbering their rows `id` are each the parent of every other fact's:
    # their pairs grow as the square of the facts; the queries measuring them do not.
    def queries(batch: int) -> int:
        monkeypatch.setattr(link, "FANOUT_BATCH", batch)
        db, _, _ = star(16, "id")
        answer = linkbench.querier(db)
        counted = [0]

        def query(sql: str):
            if "FULL OUTER JOIN" in sql:
                counted[0] += 1
            return answer(sql)

        link.discover(linkbench.profiles(db), {}, query)
        return counted[0]

    alone, together = queries(1), queries(16)
    assert together * 4 < alone, (alone, together)


@pytest.mark.parametrize(
    "error",
    ["TOO_MANY_REQUESTS", "query timed out after 240s", "EXCEEDED_LOCAL_MEMORY_LIMIT"],
)
def test_a_batch_that_fails_is_measured_again_one_by_one(error, monkeypatch):
    alone, _ = discover(star(12, "id")[0], 1, monkeypatch)
    together, batches = discover(star(12, "id")[0], 16, monkeypatch, fail_batches=error)

    assert batches > 0 and together == alone


def test_a_batch_longer_than_athena_takes_is_measured_in_halves(monkeypatch):
    alone, _ = discover(star(12, "id")[0], 1, monkeypatch)
    limit = 12_000
    monkeypatch.setattr(link, "QUERY_BYTES", limit)
    sent: list[str] = []

    together, batches = discover(star(12, "id")[0], 16, monkeypatch, sent=sent)

    assert together == alone
    assert batches > 0 and max(len(sql.encode()) for sql in sent) <= limit
