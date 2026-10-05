"""scripts/flip_evidence.py: the note-code table a plan-shape flip carries. A note phase 1
says and the plan does not blocks; one said in another code of the same meaning is listed;
one only the plan says is checked against its SQL where a check is known."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    from flip_evidence import Table, compare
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
