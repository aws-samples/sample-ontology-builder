from datetime import date

from core.analysis.athena import QueryResult
from core.knowledge import small_partitions
from core.knowledge.edit import FamilyPartitioned, recorded, replay
from core.knowledge.identifier_references import remap_references
from core.knowledge.model import FamilyPartition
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


def measured_whole(known, family) -> FamilyPartition:
    """The family measured whole on two rows per member, its proof from the source contract."""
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
    return measured


def test_small_population_is_fully_measured_and_requires_source_contract_and_no_null_or_duplicate():
    known, family = small()
    measured = measured_whole(known, family)
    assert disjoint(measured)
    assert partition_problems(known, [KR, JP], measured) == []
    measured.whole["nulls"][KR] = 1
    assert not disjoint(measured)
    measured.whole["nulls"][KR] = 0
    measured.whole["rows"][KR] = 3
    assert not disjoint(measured)
    known._source_context = None
    assert small_partitions.contract(known, family) is None


IDS = {KR: f"table_{1:032x}", JP: f"table_{2:032x}"}


def test_a_whole_proof_is_the_same_proof_under_its_tables_new_ids():
    # Review of 862a25feb P2: the proof's hash held the members' ids, so the registry's
    # renaming (schema and rows the same) read as a schema change, and the confirmation
    # edit was skipped on replay and could not confirm the family again.
    known, family = small()
    measured = measured_whole(known, family)
    accepted = recorded(known, [FamilyPartitioned(members=[KR, JP], measured=measured)])
    moved = remap_references(accepted, IDS)
    [family_moved] = moved.partitioned_families
    assert partition_problems(moved, sorted(IDS.values()), family_moved) == []
    assert replay(moved)[1] == []
    again, skipped = replay(moved.model_copy(update={"partitioned_families": []}))
    assert skipped == []
    assert [sorted(p.members) for p in again.partitioned_families] == [sorted(IDS.values())]


def test_an_id_form_proof_is_read_once_and_stored_in_the_current_form():
    known, family = small()
    measured = measured_whole(known, family)
    old_form = small_partitions._id_schema(known, family, {t.id: t.id for t in family})
    measured.whole["schema"] = old_form
    accepted = recorded(known, [FamilyPartitioned(members=[KR, JP], measured=measured)])
    [stored] = accepted.partitioned_families
    assert stored.whole["schema"] == small_partitions.schema(known, family) != old_form
    # Stored before the registry renamed its tables: read under their physical tables.
    moved = remap_references(known.model_copy(update={"partitioned_families": [measured]}), IDS)
    [family_moved] = moved.partitioned_families
    assert family_moved.whole["schema"] == old_form
    assert partition_problems(moved, sorted(IDS.values()), family_moved) == []
    again, skipped = replay(
        recorded(
            moved, [FamilyPartitioned(members=sorted(IDS.values()), measured=family_moved)]
        ).model_copy(update={"partitioned_families": []})
    )
    assert skipped == []
    [restored] = again.partitioned_families
    members = [t for t in moved.tables if t.id in IDS.values()]
    assert restored.whole["schema"] == small_partitions.schema(moved, members) != old_form


def unmeasured(snapshot, measured) -> bool:
    return any(
        "partition_unmeasured" in p for p in partition_problems(snapshot, [KR, JP], measured)
    )


def test_a_whole_proof_still_fails_on_a_changed_schema_or_source_under_either_form():
    known, family = small()
    measured = measured_whole(known, family)
    for form in (
        small_partitions.schema(known, family),
        small_partitions._id_schema(known, family, {t.id: t.id for t in family}),
    ):
        measured.whole["schema"] = form
        widened = known.model_copy(deep=True)
        kr = next(t for t in widened.tables if t.id == KR)
        kr.columns = [*kr.columns, kr.columns[-1].model_copy(update={"name": "added"})]
        jp = next(t for t in widened.tables if t.id == JP)
        jp.columns = [*jp.columns, jp.columns[-1].model_copy(update={"name": "added"})]
        assert unmeasured(widened, measured)
        revised = known.model_copy(update={"source_context": {"s": "next-revision"}})
        assert unmeasured(revised, measured)
    # The current form holds the physical tables (the id form held only the ids).
    measured.whole["schema"] = small_partitions.schema(known, family)
    renamed = known.model_copy(deep=True)
    next(t for t in renamed.tables if t.id == KR).name = "orders_other"
    assert unmeasured(renamed, measured)
