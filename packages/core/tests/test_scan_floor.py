"""A table's scan floor proposed from the analysis's own reads (knowledge/scan_floor.py):
the least scanned / estimated ratio over reads of the table alone, estimated by its
columns, once per distinct SQL; proposed only where MIN_SQL texts of MIN_SHAPES kinds say
it, and never set as the scan_floor a question is refused by."""

import sys
from dataclasses import dataclass
from pathlib import Path

from core.knowledge.scan_floor import MIN_SQL, answered, propose_floors
from core.query.scan_estimate import ReadEstimate

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table


@dataclass
class Read:
    scanned_bytes: int | None
    estimate: ReadEstimate | None
    outcome: str = "measured"


def read(table_id, digest, scanned, estimated=1000, measured=True, outcome="measured", layout=None):
    e = ReadEstimate(
        sql_digest=digest, bytes=estimated, measured=measured, table=table_id, layout=layout
    )
    return Read(scanned, e, outcome)


def at(run, reads):
    """(kind, read) pairs as read in `run`."""
    return [(kind, run, r) for kind, r in reads]


def known(*more):
    tables = [
        table("dw.sales", [column("dt", "string", "time", partition_key=True)]),
        table("dw.users", [column("dt", "string", "time", partition_key=True)]),
        *more,
    ]
    return snapshot(tables)


def test_the_least_ratio_of_five_distinct_reads_of_two_kinds_is_proposed_with_its_spread():
    reads = [("movement", read("dw.sales", f"m{i}", 500 + 100 * i)) for i in range(3)]
    reads += [("row_identity", read("dw.sales", f"r{i}", 300 + 100 * i)) for i in range(2)]
    after = propose_floors(known(), at("run-1", reads), "run-1", "s")
    sales = next(t for t in after.tables if t.id == "dw.sales")
    p = sales.scan_floor_proposal
    assert p is not None
    assert (p.floor, p.samples, p.shapes, p.low, p.high) == (
        0.3, MIN_SQL, ["movement", "row_identity"], 0.3, 0.7,
    )  # fmt: skip
    assert sales.scan_floor is None  # nothing refuses by a proposal
    assert next(t for t in after.tables if t.id == "dw.users").scan_floor_proposal is None


def test_the_same_sql_on_other_days_one_kind_or_a_read_not_of_one_measured_table_is_no_floor():
    # Five reads, four texts: the same SQL again counts once, its least ratio kept.
    again = [("movement", read("dw.sales", "m0", 800)), ("movement", read("dw.sales", "m0", 400))]
    reads = [*again, ("dynamics", read("dw.sales", "d0", 600))]
    reads += [("movement", read("dw.sales", "m1", 700)), ("movement", read("dw.sales", "m2", 900))]
    p = propose_floors(known(), at("run-1", reads), "run-1", "s").tables[0].scan_floor_proposal
    assert p is not None and (p.floor, p.samples, p.low) == (None, 4, 0.4)
    # Five texts of one kind: no floor either.
    one = [("movement", read("dw.sales", f"m{i}", 500)) for i in range(5)]
    assert (
        propose_floors(known(), at("run-1", one), "run-1", "s").tables[0].scan_floor_proposal.floor
        is None
    )
    # Whole-partition estimates, reads of several tables, reads that failed: no samples.
    none = [
        ("movement", read("dw.sales", "a", 500, measured=False)),
        ("scope", read(None, "b", 500)),
        ("pair", read("dw.sales", "c", 500, outcome="pair.failed")),
        ("movement", read("dw.sales", "d", None)),
    ]
    assert (
        propose_floors(known(), at("run-1", none), "run-1", "s").tables[0].scan_floor_proposal
        is None
    )


def test_a_proposal_is_of_the_latest_run_and_another_source_s_table_keeps_its_own():
    from core.knowledge.model import ScanFloorProposal

    theirs = ScanFloorProposal(floor=0.5, samples=6, shapes=["a", "b"], low=0.5, high=0.9, run="r0")
    other = table("dw.elsewhere", [column("dt", "string", "time", partition_key=True)])
    other = other.model_copy(update={"source_id": "t", "scan_floor_proposal": theirs})
    before = known(other)
    stale = before.tables[0].model_copy(update={"scan_floor_proposal": theirs})
    before = before.model_copy(update={"tables": [stale, *before.tables[1:]]})
    after = propose_floors(before, at("run-2", []), "run-2", "s")
    assert after.tables[0].scan_floor_proposal is None  # no sample, none held before it
    assert next(t for t in after.tables if t.id == "dw.elsewhere").scan_floor_proposal == theirs


def test_a_floor_is_never_above_the_least_ratio_it_was_read_from():
    # 2/3 rounds to 0.666667, above the ratio; floored, 0.666666.
    reads = [("movement", read("dw.sales", f"m{i}", 2000, estimated=3000)) for i in range(3)]
    reads += [("dynamics", read("dw.sales", f"d{i}", 3000, estimated=3000)) for i in range(2)]
    p = propose_floors(known(), at("run-1", reads), "run-1", "s").tables[0].scan_floor_proposal
    assert p is not None and p.floor == p.low == 0.666666 and p.floor <= 2 / 3
    assert p.high == 1.0


def test_samples_pool_over_the_versions_until_the_rule_is_met_and_a_re_layout_drops_them():
    """One analysis reads a table once a kind: three runs' distinct texts, carried from the
    version before at each publish, reach five of two kinds; the least ratio of them all is
    the floor. A table laid out again (another stripe size) starts its samples anew."""
    laid = known().model_copy(
        update={
            "tables": [t.model_copy(update={"file_layout": "orc:2^23"}) for t in known().tables]
        }
    )
    first = propose_floors(
        laid,
        at(
            "run-1",
            [
                ("movement", read("dw.sales", "m1", 600, layout="orc:2^23")),
                ("row_identity", read("dw.sales", "r1", 900, layout="orc:2^23")),
            ],
        ),
        "run-1",
        "s",
    )
    p = first.tables[0].scan_floor_proposal
    assert p is not None and (p.floor, p.samples) == (None, 2)
    second = propose_floors(
        laid,
        at(
            "run-2",
            [
                ("movement", read("dw.sales", "m2", 500, layout="orc:2^23")),
                ("dynamics", read("dw.sales", "d2", 700, layout="orc:2^23")),
            ],
        ),
        "run-2",
        "s",
        previous=first,
    )
    assert second.tables[0].scan_floor_proposal.samples == 4
    third = propose_floors(
        laid,
        at("run-3", [("movement", read("dw.sales", "m3", 450, layout="orc:2^23"))]),
        "run-3",
        "s",
        previous=second,
    )
    p = third.tables[0].scan_floor_proposal
    assert p is not None and (p.floor, p.samples, p.low) == (0.45, 5, 0.45)
    assert {s.seen for s in third.tables[0].scan_floor_samples} == {"run-1", "run-2", "run-3"}
    # Laid out again: the pool held under the old layout says nothing of the new one.
    relaid = laid.model_copy(
        update={"tables": [t.model_copy(update={"file_layout": "orc:2^27"}) for t in laid.tables]}
    )
    after = propose_floors(
        relaid,
        at("run-4", [("movement", read("dw.sales", "m4", 800, layout="orc:2^27"))]),
        "run-4",
        "s",
        third,
    )
    p = after.tables[0].scan_floor_proposal
    assert p is not None and (p.floor, p.samples, p.low) == (None, 1, 0.8)


def test_a_stored_answer_s_scan_is_a_sample_beside_the_analysis_s_own_reads():
    """The QuerySpec path keeps its estimate beside what its SQL scanned: an answer of one
    table, by its columns, is a sample of the table's pool at publish; one not answered,
    or of no estimate, is none."""
    from types import SimpleNamespace

    def answer(digest, scanned, status="answered"):
        e = ReadEstimate(sql_digest=digest, bytes=1000, measured=True, table="dw.sales")
        return SimpleNamespace(estimate=e, scanned_bytes=scanned, status=status)

    stored = [
        ("q1", answer("a1", 300)),
        ("q2", answer("a2", 200, status="failed")),
        ("q3", SimpleNamespace(estimate=None, scanned_bytes=100, status="answered")),
    ]
    reads = [*at("run-1", [("movement", read("dw.sales", "m1", 600))]), *answered(stored)]
    after = propose_floors(known(), reads, "run-1", "s")
    pool = after.tables[0].scan_floor_samples
    assert {(s.kind, s.seen, s.ratio) for s in pool} == {
        ("movement", "run-1", 0.6), ("answer", "answer:q1", 0.3),
    }  # fmt: skip


def test_samples_of_a_version_discarded_for_wrong_measurements_leave_every_pool():
    """Each sample keeps the version it was measured under (this run's, or the version an
    answer was given on); a version discarded for a defect of its measurements takes its
    samples out of the pool, whatever version carries it on. Others stay."""
    from types import SimpleNamespace

    first = propose_floors(
        known(), at("run-1", [("movement", read("dw.sales", "m1", 600))]), "run-1", "s",
        version=5,
    )  # fmt: skip
    assert [s.version for s in first.tables[0].scan_floor_samples] == [5]
    e = ReadEstimate(sql_digest="a1", bytes=1000, measured=True, table="dw.sales")
    stored = [("q1", SimpleNamespace(estimate=e, scanned_bytes=300, status="answered",
                                     knowledge_version=4))]  # fmt: skip
    second = propose_floors(
        known(), [*at("run-2", [("dynamics", read("dw.sales", "d2", 700))]), *answered(stored)],
        "run-2", "s", previous=first, version=6,
    )  # fmt: skip
    assert {(s.seen, s.version) for s in second.tables[0].scan_floor_samples} == {
        ("run-1", 5), ("run-2", 6), ("answer:q1", 4),
    }  # fmt: skip
    # v5 discarded for wrong sizes: its sample goes; the answer's and v6's stay.
    third = propose_floors(
        known(), [], "run-3", "s", previous=second, version=7, dropped=frozenset({5})
    )
    assert {s.version for s in third.tables[0].scan_floor_samples} == {4, 6}


def test_reads_measured_under_physical_names_pool_on_the_tables_registry_ids():
    """An analysis measures its movements and scope values before its tables get their
    registry ids: those reads, and the newest version's samples under an id it no longer
    has, are the table's as the knowledge now names it."""
    sales_id = "table_" + "a" * 32
    scoped = snapshot(
        [
            table("dw.sales", [column("dt", "string", "time", partition_key=True)]).model_copy(
                update={"id": sales_id}
            )
        ]
    )
    measured = [("movement", read("dw.sales", f"m{i}", 500 + 100 * i)) for i in range(3)]
    earlier = propose_floors(
        known(), at("run-0", [("row_identity", read("dw.sales", "r0", 300))]), "run-0", "s"
    )
    dropped = propose_floors(scoped, at("run-1", measured), "run-1", "s", earlier)
    assert dropped.tables[0].scan_floor_samples == []
    after = propose_floors(
        scoped, at("run-1", measured), "run-1", "s", earlier, renamed={"dw.sales": sales_id}
    )
    [sales] = after.tables
    assert {s.sql_digest for s in sales.scan_floor_samples} == {"m0", "m1", "m2", "r0"}
    proposal = sales.scan_floor_proposal
    assert proposal is not None and (proposal.samples, proposal.low) == (4, 0.3)
