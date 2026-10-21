from datetime import date

from core.analysis.athena import QueryResult
from core.knowledge import small_partitions
from core.knowledge.partitions import disjoint, partition_problems, read_overlap
from packages.core.tests.test_family_partitions import JP, KR, knowing, orders
from packages.core.tests.test_query_semantics import loaded
from packages.core.tests.trino_duckdb import to_duckdb


def small():
    family = [
        orders(
            name, temporal_partition_keys=[], latest_partition={}, key_columns=["user_id"], rows=2
        ).model_copy(
            update={
                "columns": [
                    c.model_copy(update={"partition_key": False}) for c in orders(name).columns
                ],
            }
        )
        for name in ("orders_kr", "orders_jp")
    ]
    known = knowing(kr=family[0], jp=family[1], partitioned=())
    known.source_context = {"s": "approved-revision"}
    known._source_context = {
        "tables": {
            t.id: {
                "service": "service",
                "collection": "records",
                "role": "records",
                "region": t.name,
            }
            for t in family
        }
    }
    return known, family


def test_small_population_is_fully_measured_and_requires_source_contract_and_no_null_or_duplicate():
    known, family = small()
    proof = small_partitions.contract(known, family)
    assert proof
    rows = {
        KR: [
            ("20260701", date(2026, 7, 1), "k1", "OK", 1, "web"),
            ("20260701", date(2026, 7, 1), "k2", "OK", 2, "web"),
        ],
        JP: [
            ("20260701", date(2026, 7, 1), "j1", "OK", 1, "web"),
            ("20260701", date(2026, 7, 1), "j2", "OK", 2, "web"),
        ],
    }
    with loaded(known, rows) as database:
        result = database.sql(to_duckdb(small_partitions.query(family, "user_id")))
        columns, values = result.columns, list(result.fetchall()[0])
    measured = read_overlap(QueryResult(columns, [values], 0), family, "run")
    at = dict(zip(columns, values, strict=True))
    measured.whole = small_partitions.complete(
        proof,
        {t.id: at[f"rows_{i}"] for i, t in enumerate(family)},
        {t.id: at[f"nulls_{i}"] for i, t in enumerate(family)},
    )
    assert disjoint(measured)
    assert partition_problems(known, [KR, JP], measured) == []
    measured.whole["nulls"][KR] = 1
    assert not disjoint(measured)
    measured.whole["nulls"][KR] = 0
    measured.whole["rows"][KR] = 3
    assert not disjoint(measured)
    known._source_context = None
    assert small_partitions.contract(known, family) is None
