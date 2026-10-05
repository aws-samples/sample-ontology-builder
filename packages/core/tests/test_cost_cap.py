"""A query the workgroup's scan cap stops (athena.ScanStopped) is not a run failure: the
answer ends coded (cost.cap), says the period it read and the bytes spent, and goes to no
later path, which would scan as much again (e5 2026-10-03; customer-017: 20 GB spent, then
"쿼리 실행 실패")."""

import sys
from datetime import date
from pathlib import Path

from knoria_core.analysis.athena import ScanStopped
from knoria_core.knowledge.model import PartitionLag
from knoria_core.query.path import Path as LaterPath
from knoria_core.query.spec import Period

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel, answer, by_country

JUNE_10_21 = "2026년 6월 10일부터 21일까지"


def test_a_query_the_scan_cap_stops_ends_coded_with_the_period_and_bytes_spent():
    spec = by_country(
        period=Period(start=date(2026, 6, 10), end=date(2026, 6, 21), quote=JUNE_10_21)
    )
    model = FakeModel(spec.model_dump(mode="json"))
    ran: list[str] = []
    asked: list[str] = []

    def stopped(base_table, sql, *checked):
        ran.append(sql)
        raise ScanStopped("쿼리가 스캔 상한(20GB)을 넘어 멈췄습니다.", 21 * 1024**3)

    def later(question, snapshot, periods):
        asked.append(question)
        raise AssertionError("a later path read a question the cap stopped")

    found = answer(
        f"{JUNE_10_21} 국가별 매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=stopped,
        today=date(2026, 9, 24),
        later=[LaterPath("direct", later)],
    )
    assert found.status == "not_answerable"
    assert len(ran) == 1 and asked == []  # not read again, not passed on
    [cap] = [n for n in found.notes if n.code == "cost.cap"]
    assert cap.params["start"] == "2026-06-10" and cap.params["end"] == "2026-06-21"
    assert cap.params["spent"] == "21.0GB"
    assert [f.kind for f in found.fallthrough] == ["cost.cap"]
    assert "실행 실패" not in found.message


def _sized(column_bytes: dict[str, int] | None, partition_bytes: int, floor: float | None = None):
    """SNAPSHOT with dw.sales sized: by its columns (measured, `floor` its validated
    least ratio of scanned to estimated) or as a whole partition."""
    sales = SNAPSHOT.table("dw.sales").model_copy(
        update={
            "partition_bytes": partition_bytes,
            "column_bytes": column_bytes or {},
            "scan_floor": floor,
            "earliest_partition": {"base_dt": "2026-01-01"},
            # Its payment time measured on its partition: a period reads its own days.
            "partition_lag": {
                "payment_time": PartitionLag(min_days=0, max_days=0, first="a", last="b", rows=1)
            },
        }
    )
    return SNAPSHOT.model_copy(
        update={"tables": [sales if t.id == "dw.sales" else t for t in SNAPSHOT.tables]}
    )


def _asked(snapshot, plan=None):
    from knoria_core.query.plan.shadow import OFF, SHAPES, PlanUse

    spec = by_country(
        period=Period(start=date(2026, 6, 10), end=date(2026, 6, 21), quote=JUNE_10_21)
    )
    ran: list[str] = []

    def run_sql(base_table, sql, *checked):
        ran.append(sql)
        from test_query import result_rows

        return result_rows()

    found = answer(
        f"{JUNE_10_21} 국가별 매출",
        snapshot,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 9, 24),
        plan=PlanUse(shadow=True, shapes=SHAPES) if plan else OFF,
    )
    return found, ran


def test_a_question_measured_past_its_budget_is_refused_before_it_runs_by_both():
    # 1 GB a day in each column read (five), 12 days: 60 GB; validated to scan at least
    # 0.9 of that, 54 GB, over 20 GB; fewer days fit.
    columns = {c.name: 1024**3 for c in SNAPSHOT.table("dw.sales").columns}
    measured = _sized(columns, 1, floor=0.9)
    for plan in (False, True):
        found, ran = _asked(measured, plan)
        assert ran == [] and found.status == "not_answerable", plan
        [said] = [n for n in found.notes if n.code.startswith("cost.estimate")]
        assert said.code == "cost.estimate_fits" and said.params["n"] < 12
        assert [f.kind for f in found.fallthrough] == ["cost.estimate"]


def test_a_measured_estimate_refuses_nothing_unvalidated_or_under_its_floor():
    columns = {c.name: 1024**3 for c in SNAPSHOT.table("dw.sales").columns}
    # Unvalidated: pushed-down conditions may skip what it counts.
    found, ran = _asked(_sized(columns, 1, floor=None))
    assert found.status == "answered" and len(ran) == 1
    # Validated, but its floor puts it under the budget (60 GB x 0.2 = 12 GB).
    found, ran = _asked(_sized(columns, 1, floor=0.2))
    assert found.status == "answered" and len(ran) == 1


def test_an_upper_bound_alone_never_refuses_the_question_runs():
    # Whole partitions of 10 GB, the columns read not measured: an upper bound, so it runs.
    found, ran = _asked(_sized(None, 10 * 1024**3))
    assert found.status == "answered" and len(ran) == 1


def test_an_answer_keeps_its_estimate_beside_what_it_scanned_a_sample_of_the_floor():
    """The QuerySpec path's estimate of its SQL is kept on the answer, beside what the SQL
    scanned: a sample of the table's scan floor (knowledge/scan_floor.py)."""
    import hashlib

    from knoria_core.query.scan_estimate import read_estimate

    sized = _sized({"country_cd": 2 * 1024**2, "amt": 1024**2}, 10 * 1024**3)
    found, ran = _asked(sized)
    assert found.status == "answered" and found.estimate is not None
    assert found.estimate.sql_digest == hashlib.sha256(ran[0].encode()).hexdigest()[:16]
    assert found.estimate == read_estimate(sized, ran[0])
    # It reads the sales and the country dictionary, of no size: no one table's sample.
    assert (found.estimate.table, found.estimate.bytes) == (None, None)
    # Refused before it runs, or not answered by this path: none is kept.
    refused, _ = _asked(_sized({"country_cd": 2 * 1024**4, "amt": 1024**4}, 10 * 1024**5, 1.0))
    assert refused.estimate is None
