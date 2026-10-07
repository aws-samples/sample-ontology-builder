"""scripts/rollback_check.py: the question it stores is answered by the plan compiler on the
answer path (the only compiler since 2026-10-07), with its columns and notes, for the
release read back to read as stored."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
try:
    import rollback_check
finally:
    sys.path.pop(0)


def test_the_question_it_stores_is_answered_by_the_plan_with_its_columns():
    planned = rollback_check._plan_answered()
    assert planned.status == "answered" and planned.engine == "queryspec"
    assert planned.columns[0] == "국가" and planned.columns[-1] == "매출"
