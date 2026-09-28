"""The mutation gate's reading of mutmut's results (scripts/mutation_gate.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
from mutation_gate import THRESHOLD, score, tally

RESULTS = """\
    knoria_core.query.plan.cost.x_estimate__mutmut_1: killed
    knoria_core.query.plan.cost.x_estimate__mutmut_2: survived
    knoria_core.query.plan.cost.x_estimate__mutmut_3: timeout
    knoria_core.query.plan.nodes.xǁTrimǁ__post_init____mutmut_1: no tests
    knoria_core.query.plan.x_compile_plan__mutmut_1: killed
    knoria_core.query.plan.x_compile_plan__mutmut_2: skipped
    knoria_core.query.plan.x_compile_plan__mutmut_3: not checked
something else mutmut printed
"""


def test_a_mutant_no_test_reaches_lives_and_one_that_hangs_the_tests_is_killed():
    by_module, survivors = tally(RESULTS.splitlines())
    assert set(by_module) == {"cost", "nodes", "__init__"}
    assert score(by_module["cost"]) == 100 * 2 / 3
    assert score(by_module["nodes"]) == 0
    # Skipped and unchecked mutants are neither.
    assert score(by_module["__init__"]) == 100
    assert survivors == [
        "knoria_core.query.plan.cost.x_estimate__mutmut_2: survived",
        "knoria_core.query.plan.nodes.xǁTrimǁ__post_init____mutmut_1: no tests",
    ]
    assert THRESHOLD == 90.0
