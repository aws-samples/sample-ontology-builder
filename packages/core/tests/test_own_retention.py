"""Rows of the counted table itself, of its own subject (D8 rows_in.own; customer-41
advanced-009 and a live golden case, 2026-10-03): a daily snapshot with no parent, keyed
by its day and its member. Dated, both compilers count the members with rows of a later
period (a retention), as the interpreter defines it; undated, it asks nothing and both
refuse it, coded rows_in.tie."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from oracle.generator import RandomChooser, own_retention_example


def _draws(dated: bool) -> list:
    found = []
    for seed in range(200):
        ex = own_retention_example(RandomChooser(seed))
        kept = next(m for m in ex.spec.measures if m.rows_in)
        if bool(kept.rows_in[0].date) == dated:
            found.append(ex)
        if len(found) == 12:
            break
    return found


def test_a_member_s_rows_of_the_next_month_in_its_own_table_are_counted_by_both():
    for ex in _draws(dated=True):
        for compiler in ("phase1", "plan"):
            assert differ(ex.world.snapshot, ex.spec, ex.world.rows, compiler).kind == "match"


def test_its_own_rows_with_no_date_ask_nothing_and_both_refuse_them():
    for ex in _draws(dated=False):
        for compiler in ("phase1", "plan"):
            out = differ(ex.world.snapshot, ex.spec, ex.world.rows, compiler)
            assert out.kind == "refused_both" and "rows_in.tie" in out.detail
