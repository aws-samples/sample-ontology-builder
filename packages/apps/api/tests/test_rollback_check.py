"""scripts/rollback_check.py: the question it stores is answered by the plan compiler on the
answer path (the only compiler since 2026-10-07), with its columns and notes, for the
release read back to read as stored."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[4] / "scripts"))
try:
    import rollback_check
finally:
    sys.path.pop(0)


def test_the_question_it_stores_is_answered_by_the_plan_with_its_columns():
    planned = rollback_check._plan_answered()
    assert planned.status == "answered" and planned.engine == "queryspec"
    assert planned.columns[0] == "국가" and planned.columns[-1] == "매출"


def test_the_other_tree_s_sources_are_found_in_either_layout(tmp_path):
    """A release from before the apps moved (packages/api/src) is read as one after it
    (packages/apps/api/src) is: both put knoria_api and knoria_core on the path."""
    before, after = tmp_path / "before", tmp_path / "after"
    for folder in ("packages/core/src", "packages/api/src", "packages/steward/src"):
        (before / folder).mkdir(parents=True)
    for folder in ("packages/core/src", "packages/apps/api/src", "packages/apps/steward/src"):
        (after / folder).mkdir(parents=True)
    (after / "packages/apps/web/src").mkdir(parents=True)  # no Python in it, harmless
    assert rollback_check.source_paths(before) == [
        str(before / f"packages/{name}/src") for name in ("api", "core", "steward")
    ]
    assert str(after / "packages/apps/api/src") in rollback_check.source_paths(after)
    assert str(after / "packages/core/src") in rollback_check.source_paths(after)
