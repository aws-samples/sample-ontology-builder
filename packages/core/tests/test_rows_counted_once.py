"""A count of a table's rows is one figure whichever key it counts (2026-10-23 review O,
No 3): the identifiers its metrics count are counted unique in the key's own read, kept
beside the key, and a published count of the rows by one key takes a new one by another
as a name of its own. Synthetic tables only."""

import sys
from pathlib import Path

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.merge import replace_source
from core.knowledge.model import MetricKnowledge
from core.knowledge.verify import verify_identities, verify_keys

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

READY = Filter(column="state", op="=", value="ready")


def gadgets(**extra):
    return table(
        "d.gadgets",
        [
            column("id", "string", "identifier"),
            column("ref", "string", "identifier"),
            column("owner", "string", "identifier"),
            column("state", "string", "code"),
        ],
        role="dimension",
        grain_columns=["id"],
        **extra,
    )


def count(name, label, target, *filters):
    return MetricKnowledge(
        id=f"d.gadgets.{name}",
        name=name,
        label=label,
        table="d.gadgets",
        aggregation="count_distinct",
        target_column=target,
        filters=list(filters),
        time_column=None,
    )


def counting(distinct: dict[str, int], rows: int = 100):
    """A source answering a key's read: `rows` rows, each counted column's distinct values."""
    asked: list[str] = []

    def query(sql: str) -> QueryResult:
        asked.append(sql)
        counted = [rows, distinct["id"]]
        counted += [distinct[c] for c in ("owner", "ref") if f'CAST("{c}" AS VARCHAR)' in sql]
        return QueryResult([f"c{i}" for i in range(len(counted))], [[str(n) for n in counted]], 0)

    return query, asked


def test_the_identifiers_metrics_count_are_counted_in_the_keys_read_and_kept():
    metrics = [
        count("ready", "준비 단말 수", "id", READY),
        count("ready_by_ref", "준비 시작 단말 수", "ref", READY),
        count("owners", "보유자 수", "owner"),
    ]
    query, asked = counting({"id": 100, "ref": 100, "owner": 7})
    fresh = verify_keys(snapshot([gadgets()], metrics=metrics), query)
    [table_] = fresh.tables
    assert table_.key_verified and table_.key_columns == ["id"]
    # One read: the key and both counted identifiers; only `ref` is one a row.
    assert len(asked) == 1
    assert table_.unique_sets == [["ref"]]
    # Counting a concept's claims keeps them.
    assert verify_identities(fresh, query).tables[0].unique_sets == [["ref"]]
    # A published metric of the table counts its identifier too.
    query, asked = counting({"id": 100, "ref": 100, "owner": 7})
    published = snapshot([gadgets()], metrics=[metrics[2]])
    fresh = verify_keys(snapshot([gadgets()], metrics=metrics[:1]), query, published)
    assert 'CAST("owner" AS VARCHAR)' in asked[0]
    # A dated table's rows are an entity's days: nothing more is counted there.
    query, asked = counting({"id": 100})
    dated = gadgets(temporal_partition_keys=["day"], latest_partition={"day": "2026-10-01"})
    verify_keys(snapshot([dated], metrics=metrics), query)
    assert 'CAST("ref" AS VARCHAR)' not in asked[0]


def test_a_published_count_of_the_rows_takes_a_new_one_by_another_key_as_a_name():
    published = count("ready", "준비 완료 단말 수", "id", READY)
    new = count("ready_by_ref", "준비 시작 단말 수", "ref", READY)
    counted = gadgets(key_columns=["id"], key_verified=True, unique_sets=[["ref"]])
    active = snapshot([counted], metrics=[published])
    merged = replace_source(active, snapshot([counted], metrics=[new]), "s")
    [kept] = merged.metrics
    assert kept.id == published.id and "준비 시작 단말 수" in kept.synonyms
    # Not counted unique: two figures, each kept.
    apart = gadgets(key_columns=["id"], key_verified=True)
    merged = replace_source(
        snapshot([apart], metrics=[published]), snapshot([apart], metrics=[new]), "s"
    )
    assert {m.id for m in merged.metrics} == {published.id, new.id}


def test_a_ratio_over_a_count_of_the_rows_by_another_key_is_the_published_ratio():
    every = count("all", "전체 단말 수", "id")
    rate = count("rate", "준비율", "id", READY).model_copy(update={"divide_by": every.id})
    every_by_ref = count("all_by_ref", "전체 단말", "ref")
    rate_by_ref = count("rate_by_ref", "준비 비율", "ref", READY).model_copy(
        update={"divide_by": every_by_ref.id}
    )
    counted = gadgets(key_columns=["id"], key_verified=True, unique_sets=[["ref"]])
    merged = replace_source(
        snapshot([counted], metrics=[every, rate]),
        snapshot([counted], metrics=[every_by_ref, rate_by_ref]),
        "s",
    )
    found = {m.id: m for m in merged.metrics}
    assert set(found) == {every.id, rate.id}
    assert "준비 비율" in found[rate.id].synonyms


def test_a_column_unique_in_a_sample_but_not_in_the_table_is_another_count():
    """2026-10-23 review D1: two rows sampled of three, the second identifier unique there,
    and the third row without one. Counted over the table, it is no key: the average over
    its count keeps that denominator (30, not 20). With the third row holding one, the
    counts are one figure and the average divides by the kept one alike."""
    import duckdb

    from core.knowledge.namesakes import one_per_definition

    def made(third):
        db = duckdb.connect(":memory:")
        db.execute("CREATE SCHEMA d")
        db.execute("CREATE TABLE d.gadgets (id VARCHAR, ref VARCHAR, amount INTEGER)")
        db.execute(f"INSERT INTO d.gadgets VALUES ('i1','a1',10),('i2','a2',20),('i3',{third},30)")

        def query(sql: str) -> QueryResult:
            found = db.execute(sql)
            columns = [c[0] for c in found.description]
            return QueryResult(columns, [[str(v) for v in row] for row in found.fetchall()], 0)

        return db, query

    rows = count("rows_count", "단말 수", "id")
    by_ref = count("ref_count", "단말 수 (참조)", "ref")
    average = MetricKnowledge(
        id="d.gadgets.average",
        name="average",
        label="평균 금액",
        table="d.gadgets",
        aggregation="sum",
        target_column="amount",
        time_column=None,
        divide_by=by_ref.id,
    )
    sql = "SELECT SUM(amount) / COUNT(DISTINCT {}) FROM d.gadgets"
    for third, merged in (("NULL", False), ("'a3'", True)):
        db, query = made(third)
        known = verify_keys(snapshot([gadgets()], metrics=[rows, by_ref, average]), query)
        out = {m.id: m for m in one_per_definition(known.metrics, known.tables)}
        over = out[out[average.id].divide_by]
        assert (by_ref.id not in out) is merged
        # The average as published reads what its own denominator read.
        assert (
            db.execute(sql.format(over.target_column)).fetchone()
            == db.execute(sql.format("ref")).fetchone()
        )
