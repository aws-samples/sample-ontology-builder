"""The metamorphic failures the oracle found, replayed on the world each one ran on
(recorded/: the knowledge, the rows and every spec it asked, as test_metamorphic.recorded
wrote them). A world does not depend on the strategy's draw, so each counterexample stays
pinned when the strategies change and a @reproduce_failure blob no longer applies.

The M6 worlds: phase 1 read a period's partitions on its own days and lost the rows
loaded into a later partition (partition_lag). Each failed on 34f445c.

The guided worlds (the plan's guided draws, test_coverage, seed 0): a breakdown on the date
a figure is bucketed by, beside the bucket (§2.3). Each failed on f3cba749.
"""

import json
from pathlib import Path

import pytest

from knoria_core.query.spec import QuerySpec
from oracle.engine import compare, execute
from oracle.interpreter import interpret
from oracle.replay import world

RECORDED = sorted((Path(__file__).parent / "recorded").glob("*.json"))


@pytest.mark.parametrize("path", RECORDED, ids=[p.stem for p in RECORDED])
@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_a_recorded_counterexample_answers_as_the_interpreter_counts(path, compiler):
    failure = json.loads(path.read_text(encoding="utf-8"))
    for asked in failure["asked"]:
        knowledge, rows = world(failure, asked.get("rows"))
        spec = QuerySpec.model_validate(asked["spec"])
        got, _, _ = execute(knowledge, spec, rows, compiler)
        assert compare(interpret(knowledge, spec, rows), got) is None, asked["spec"]


def test_a_breakdown_on_a_figure_s_own_date_walks_no_calendar_on_either_compiler():
    """§2.3 (d5, 2026-10-06; guided 4302): a raw breakdown on the date a figure is
    bucketed by (its own, not the bucket's asked column) decides its bucket, so the answer
    is the rows' groups on the interpreter and both compilers: no calendar row where no
    row is, every figure of it 0 or empty (a day of that date crossed with another)."""
    failure = json.loads((Path(__file__).parent / "recorded" / "guided-4302.json").read_text())
    knowledge, rows = world(failure)
    spec = QuerySpec.model_validate(failure["asked"][0]["spec"])
    expected = [tuple(r.values) for r in interpret(knowledge, spec, rows).rows]
    assert len(expected) == 2, expected
    assert all(any(v not in (0, None) for v in row[2:]) for row in expected), expected
    for compiler in ("phase1", "plan"):
        got, _, _ = execute(knowledge, spec, rows, compiler)
        assert len(got) == len(expected), (compiler, got)
