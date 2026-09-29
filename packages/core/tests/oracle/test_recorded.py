"""The metamorphic failures the oracle found, replayed on the world each one ran on
(recorded/: the knowledge, the rows and every spec it asked, as test_metamorphic.recorded
wrote them). A world does not depend on the strategy's draw, so each counterexample stays
pinned when the strategies change and a @reproduce_failure blob no longer applies.

The M6 worlds: phase 1 read a period's partitions on its own days and lost the rows
loaded into a later partition (partition_lag). Each failed on 34f445c.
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
