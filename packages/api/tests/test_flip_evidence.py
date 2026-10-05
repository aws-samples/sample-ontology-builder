"""scripts/flip_evidence.py: the note-code table a plan-shape flip carries. A note phase 1
says and the plan does not blocks; one said in another code of the same meaning is listed;
one only the plan says is checked against its SQL where a check is known."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    from flip_evidence import UNKNOWN, Table, compare, main
    from snapshot_file import load_snapshot_file
finally:
    sys.path.pop(0)

from knoria_core.query.notes import note

SQL = "SELECT 1 WHERE d BETWEEN DATE '2026-07-01' AND DATE '2026-07-31'"


def planned(*notes, sql: str = SQL) -> SimpleNamespace:
    return SimpleNamespace(head=list(notes[:1]), notes=list(notes[1:]), sql=sql)


def july(code: str):
    return note(code, start="2026-07-01", end="2026-07-31")


def test_a_note_the_plan_drops_blocks_the_flip():
    table = Table()
    compare([note("filter.null_kept", column="c", op="!=", value="x")], planned(), table)
    assert table.blocks and table.lost == {"filter.null_kept": 1}
    assert "BLOCKED" in table.lines("single")[-1]


def test_a_note_of_the_same_meaning_in_another_code_is_listed_not_lost():
    lag = note("period.partition_lag", table="t", before=0, after=1)
    scan = note(
        "scan.lag",
        table="t",
        column="c",
        key="dt",
        low="-1",
        high="+0",
        first="2026-07-01",
        last="2026-07-02",
        rows=5,
        start="2026-07-01",
        end="2026-07-31",
    )
    table = Table()
    compare([lag], planned(scan), table)
    assert not table.blocks
    assert table.same == {("period.partition_lag", "scan.lag"): 1} and not table.gained


def test_the_data_s_newest_day_said_in_either_code_or_in_both_is_one_meaning():
    """{covered_until, after_newest} is one fact (render._one_cover): phase 1's said by
    the other code is the same meaning; the plan's said twice is gained once and listed as
    doubled (same meaning is of the two compilers, not of the plan with itself)."""
    after = note("empty.after_newest", table="t", newest="2026-07-29")
    covered = note("period.covered_until", start="2026-07-01", newest="2026-07-29")
    table = Table()
    compare([after], planned(covered), table)
    assert not table.blocks and table.same == {("empty.after_newest", "period.covered_until"): 1}
    table = Table()
    compare([], planned(after, covered), table)
    # Phase 1 says neither: once gained, the second a doubled note, not a same-meaning pair.
    assert table.twice == {("empty.after_newest", "period.covered_until"): 1}
    assert not table.same and sum(table.gained.values()) == 1


def test_a_note_only_the_plan_says_is_checked_against_its_sql():
    table = Table()
    compare([], planned(july("period.range")), table)
    assert table.gained == {("period.range", "true in the SQL"): 1}
    table = Table()
    compare([], planned(july("period.range"), sql="SELECT 1"), table)
    assert table.gained == {("period.range", "NOT in the SQL"): 1}
    table = Table()
    compare([], planned(july("period.relative")), table)
    assert table.gained == {("period.relative", "unchecked: read it"): 1}


def test_a_note_the_plan_says_in_its_basis_is_moved_not_lost_and_its_basis_is_listed():
    lag = note("period.partition_lag", table="t", before=0, after=1)
    scan = note(
        "scan.lag",
        table="t",
        column="c",
        key="dt",
        low="-1",
        high="+0",
        first="2026-07-01",
        last="2026-07-02",
        rows=5,
        start="2026-07-01",
        end="2026-07-31",
    )
    table = Table()
    shown = SimpleNamespace(head=[], notes=[], basis=[scan, july("period.range")], sql=SQL)
    compare([lag], shown, table)
    assert not table.blocks and table.to_basis == {"period.partition_lag": 1}
    assert table.basis == {"scan.lag": 1, "period.range": 1} and not table.gained


def dumped(tmp_path: Path, project: str = "p-csv", version: int = 14) -> Path:
    from knoria_core.knowledge.model import KnowledgeSnapshot

    snapshot = KnowledgeSnapshot(
        project_id=project,
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    path = tmp_path / f"{project}-v{version}.json"
    path.write_text(snapshot.model_dump_json(), encoding="utf-8")
    return path


def test_a_dumped_snapshot_says_whose_it_is_and_is_refused_when_not_the_one_expected(
    tmp_path, capsys
):
    path = dumped(tmp_path)
    assert load_snapshot_file(path, expect_project="p-csv", expect_version=14).version == 14
    assert "p-csv v14, 0 tables, 0 metrics" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="p-csv's, not p-demo's"):
        load_snapshot_file(path, expect_project="p-demo")
    with pytest.raises(SystemExit, match="v14, not v34"):
        load_snapshot_file(path, expect_version=34)


def test_the_table_is_refused_over_a_snapshot_of_another_project(tmp_path):
    path = dumped(tmp_path, "p-demo", 34)
    reports = str(tmp_path / "none-*.json")
    common = ["--shape", "over", "--today", "2026-10-05", "--project", str(path), reports]
    with pytest.raises(SystemExit, match="p-demo's, not p-csv's"):
        main([*common, "--expect-project", "p-csv", "--expect-version", "14"])
    # One expectation for each snapshot, or none: never a pairing left to guess.
    with pytest.raises(SystemExit):
        main([*common, *common[4:], "--expect-project", "p-demo"])


def test_specs_the_snapshot_does_not_know_stop_the_run_rather_than_drop_out(tmp_path):
    # The csv reports read over a snapshot that knows none of their metrics.
    path = dumped(tmp_path, "p-demo", 34)
    spec = {"answerable": True, "measures": [{"metric": "db.orders.revenue", "label": "매출"}]}
    report = tmp_path / "report-1.json"
    report.write_text(json.dumps({"cases": [{"question": "매출", "spec": spec}]}))
    with pytest.raises(SystemExit, match=r"1 of 1 specs .*\(metric\.unknown 1\)"):
        main(["--shape", "single", "--today", "2026-10-05", "--project", str(path), str(report)])
    assert {"metric.unknown", "table.unknown", "column.unknown"} <= UNKNOWN


def test_a_pair_of_shapes_is_tabulated_as_one(tmp_path, monkeypatch, capsys):
    import flip_evidence

    path = dumped(tmp_path)
    report = tmp_path / "report-1.json"
    spec = {
        "answerable": True,
        "measures": [{"metric": None, "label": "n", "aggregation": "count"}],
    }
    report.write_text(json.dumps({"cases": [{"question": "n", "spec": spec}]}))
    planned = SimpleNamespace(head=[], notes=[], sql=SQL)
    monkeypatch.setattr(
        flip_evidence,
        "by_sense",
        lambda s, spec: SimpleNamespace(refused=None, spec=spec, read=None),
    )
    monkeypatch.setattr(flip_evidence, "compile_spec", lambda *a: SimpleNamespace(notes=[]))
    monkeypatch.setattr(flip_evidence, "compile_plan", lambda *a, **k: planned)
    monkeypatch.setattr(flip_evidence, "shapes_of", lambda p: {"over", "first_last"})
    common = ["--today", "2026-10-05", "--project", str(path), str(report)]
    assert main(["--shape", "first_last,over", *common]) == 0
    assert "1 specs the plan answers as first_last,over" in capsys.readouterr().out
    assert main(["--shape", "over", *common]) == 0
    assert "0 specs the plan answers as over" in capsys.readouterr().out


def test_a_planbug_is_said_apart_and_blocks_the_table(tmp_path, monkeypatch, capsys):
    import flip_evidence

    from knoria_core.query.plan.errors import PlanBug

    path = dumped(tmp_path)
    report = tmp_path / "report-1.json"
    spec = {
        "answerable": True,
        "measures": [{"metric": None, "label": "n", "aggregation": "count"}],
    }
    report.write_text(json.dumps({"cases": [{"question": "n", "spec": spec}]}))

    def crashing(*_a, **_k):
        raise PlanBug("bug.unconsumed", fields="parts")

    monkeypatch.setattr(
        flip_evidence,
        "by_sense",
        lambda s, spec: SimpleNamespace(refused=None, spec=spec, read=None),
    )
    monkeypatch.setattr(flip_evidence, "compile_spec", lambda *a: SimpleNamespace(notes=[]))
    monkeypatch.setattr(flip_evidence, "compile_plan", crashing)
    assert (
        main(["--shape", "over", "--today", "2026-10-05", "--project", str(path), str(report)]) == 1
    )
    out = capsys.readouterr().out
    assert "crashed (the plan's PlanBug, any shape): 1" in out and "bug.unconsumed: 1" in out
    assert out.strip().endswith("verdict: BLOCKED by a PlanBug")


def test_specs_differing_only_in_their_words_are_one(tmp_path):
    import flip_evidence

    spec = {"answerable": True, "measures": [{"metric": None, "label": "n"}]}
    report = tmp_path / "report-1.json"
    report.write_text(
        json.dumps(
            {
                "cases": [
                    {"question": "n", "spec": {**spec, "reason": "one way"}},
                    {"question": "n", "spec": {**spec, "reason": "another", "chat": ""}},
                    {
                        "question": "n",
                        "spec": {**spec, "measures": [{"metric": None, "label": "m"}]},
                    },
                ]
            }
        )
    )
    assert len(list(flip_evidence.specs(str(report)))) == 2
