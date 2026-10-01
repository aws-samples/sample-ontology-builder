"""scripts/rollback_check.py: the question it stores as answered by the plan compiler
(every shape switched) has phase 1's columns, so a switch turned off changes none."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import rollback_check
finally:
    sys.path.pop(0)


def test_a_question_the_plan_answered_is_stored_as_phase_1_stores_it():
    planned, phase1 = rollback_check._plan_answered()
    assert planned.status == phase1.status == "answered"
    assert planned.columns == phase1.columns
